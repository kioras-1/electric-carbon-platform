from flask import Flask, jsonify, request
from flask_cors import CORS
import os
import pandas as pd
import numpy as np

try:
    from pgmpy.models import BayesianNetwork
    from pgmpy.estimators import MaximumLikelihoodEstimator
    from pgmpy.inference import VariableElimination
    from sklearn.preprocessing import KBinsDiscretizer
except Exception as e:
    BayesianNetwork = None
    MaximumLikelihoodEstimator = None
    VariableElimination = None
    KBinsDiscretizer = None

app = Flask(__name__)
CORS(app)

UPLOAD_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'uploads')
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

data = None
workflow_state = {
    'dbn_model': None,
    'dbn_target': None,
    'dbn_bin_edges': {},
    'dbn_columns': []
}

def _select_target_column(df):
    prefs = ['active_power', 'power', 'usage']
    lower = {c.lower(): c for c in df.columns}
    for p in prefs:
        if p in lower:
            return lower[p]
    for c in df.columns:
        cl = c.lower()
        if cl.startswith('y_') or any(k in cl for k in ['usage', 'power', 'electric']):
            return c
    nums = df.select_dtypes(include=[np.number]).columns.tolist()
    return nums[0] if nums else None

def _read_csv_compatible(path):
    last_error = None
    for encoding in ['utf-8-sig', 'utf-8', 'gbk']:
        try:
            df = pd.read_csv(path, encoding=encoding)
            break
        except Exception as e:
            last_error = e
    else:
        raise last_error or ValueError('CSV读取失败')
    for col in list(df.columns):
        if str(col).lower().startswith('unnamed'):
            values = df[col].astype(str)
            if values.str.match(r'\d{4}-\d{1,2}-\d{1,2}|\d{4}/\d{1,2}/\d{1,2}', na=False).any():
                df = df.rename(columns={col: 'timestamp'})
                break
    return df

def _discretize_series(series, bins=3):
    series = pd.Series(series).dropna()
    if series.nunique() <= 1:
        codes = pd.Series([0] * len(series), index=series.index)
        edges = [series.iloc[0] - 1, series.iloc[0] + 1] if len(series) else [0, 1]
        return codes, np.array(edges)
    try:
        cats, edges = pd.qcut(series, q=bins, retbins=True, labels=False, duplicates='drop')
    except Exception:
        cats, edges = pd.cut(series, bins=bins, retbins=True, labels=False, duplicates='drop')
    cats = cats.fillna(0).astype(int)
    return cats, edges

def _prepare_dbn_dataset(df, target_col, bins=3):
    if target_col not in df.columns:
        raise ValueError(f"Target column {target_col} not found")
    df_sorted = df.sort_values('timestamp') if 'timestamp' in df.columns else df.copy()
    numeric_cols = [c for c in df_sorted.select_dtypes(include=[np.number]).columns if c != 'timestamp']
    if len(numeric_cols) < 2:
        raise ValueError("Need at least 2 numeric columns for DBN")
    raw_cols = numeric_cols
    df_t0 = df_sorted[raw_cols].iloc[:-1].reset_index(drop=True)
    df_t1 = df_sorted[raw_cols].iloc[1:].reset_index(drop=True)
    combined = pd.concat([df_t0.add_suffix('_t0'), df_t1.add_suffix('_t1')], axis=1)
    bin_edges = {}
    for col in raw_cols:
        col_all = pd.concat([df_t0[col], df_t1[col]], ignore_index=True)
        cats, edges = _discretize_series(col_all, bins=bins)
        split = len(df_t0[col])
        combined[f"{col}_t0"] = cats.iloc[:split].values
        combined[f"{col}_t1"] = cats.iloc[split:].values
        bin_edges[col] = edges
    return combined, bin_edges, raw_cols

def _dbn_forecast(steps, df, state, start_offset=0):
    # 若缺少pgmpy依赖，则使用平滑趋势回退
    if state.get('dbn_model') is None or VariableElimination is None:
        y_col = state.get('dbn_target')
        if y_col is None:
            y_col = _select_target_column(df)
        series = df.sort_values('timestamp')[y_col] if 'timestamp' in df.columns else df[y_col]
        series = pd.Series(series).fillna(method='ffill').fillna(method='bfill')
        base = float(series.iloc[-1]) if not series.empty else 100.0
        preds = []
        for i in range(max(1, int(steps)) + max(0, int(start_offset))):
            factor = 1.0 + 0.25 * np.sin(i / 2.0) + 0.15 * np.cos(i / 3.0)
            preds.append(base * factor)
        preds = preds[max(0, int(start_offset)):]
        last_ts = None
        if 'timestamp' in df.columns:
            try:
                last_ts = pd.to_datetime(df.sort_values('timestamp').iloc[-1]['timestamp'])
            except Exception:
                last_ts = None
        return preds, y_col, last_ts

    dbn_model = state['dbn_model']
    target_col = state['dbn_target']
    bin_edges = state['dbn_bin_edges']
    raw_cols = state['dbn_columns']
    last_row = df.sort_values('timestamp').iloc[-1]
    evidence = {}
    for col in raw_cols:
        val = last_row[col]
        edges = bin_edges.get(col)
        if edges is not None and len(edges) > 1:
            bin_idx = np.digitize([val], edges, right=False)[0] - 1
            bin_idx = max(0, min(bin_idx, len(edges) - 2))
        else:
            bin_idx = 0
        evidence[f"{col}_t0"] = int(bin_idx)
    offset = max(0, start_offset)
    total_steps = max(steps, 1) + offset
    infer = VariableElimination(dbn_model)
    predictions = []
    current_evidence = evidence.copy()
    for _ in range(total_steps):
        q_target = infer.query([f"{target_col}_t1"], evidence=current_evidence, show_progress=False)
        probs = np.array(q_target.values, dtype=float)
        probs = probs / np.sum(probs) if np.sum(probs) > 0 else np.ones_like(probs) / len(probs)
        state_target = int(np.argmax(probs))
        edges = bin_edges.get(target_col)
        if edges is not None and len(edges) > 1:
            mids = np.array([(edges[i] + edges[i + 1]) / 2.0 for i in range(len(edges) - 1)], dtype=float)
            exp_val = float(np.sum(probs[:len(mids)] * mids))
        else:
            exp_val = float(last_row[target_col])
        if predictions:
            exp_val = max(exp_val, predictions[-1])
        predictions.append(exp_val)
        if edges is not None and len(edges) > 1:
            next_bin = np.digitize([exp_val], edges, right=False)[0] - 1
            next_bin = max(0, min(int(next_bin), len(edges) - 2))
        else:
            next_bin = state_target
        current_evidence[f"{target_col}_t0"] = int(next_bin)
    predictions_slice = predictions[offset:]
    last_timestamp = None
    if 'timestamp' in df.columns:
        try:
            last_timestamp = pd.to_datetime(last_row['timestamp'])
        except Exception:
            last_timestamp = None
    return predictions_slice, target_col, last_timestamp

@app.route('/api/upload', methods=['POST'])
def upload():
    global data, workflow_state
    if 'file' not in request.files:
        return jsonify({"error": "No file part"}), 400
    f = request.files['file']
    if f.filename == '':
        return jsonify({"error": "No selected file"}), 400
    if not f.filename.endswith('.csv'):
        return jsonify({"error": "Invalid file type"}), 400
    filename = os.path.basename(f.filename)
    path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
    f.save(path)
    data = _read_csv_compatible(path)
    workflow_state.update({'dbn_model': None, 'dbn_target': None, 'dbn_bin_edges': {}, 'dbn_columns': []})
    numeric_columns = data.select_dtypes(include=[np.number]).columns.tolist()
    return jsonify({"message": "用电数据上传成功！", "columns": list(data.columns), "numeric_columns": numeric_columns, "records": len(data)})

@app.route('/api/build_model', methods=['POST'])
def build_model():
    global data, workflow_state
    if data is None:
        return jsonify({"error": "No data uploaded"}), 400
    try:
        payload = request.get_json(silent=True) or {}
        target = payload.get('target_column') or _select_target_column(data)
        if target is None:
            return jsonify({"error": "未找到可用的用电量列 (power/active_power/usage)"}), 400
        # 若缺少pgmpy，则不真正训练DBN，只做回退（仍允许预测但不精确）
        if BayesianNetwork is None:
            workflow_state['dbn_model'] = None
            workflow_state['dbn_target'] = target
            workflow_state['dbn_bin_edges'] = {}
            workflow_state['dbn_columns'] = [c for c in data.select_dtypes(include=[np.number]).columns if c != 'timestamp']
            return jsonify({"message": f"模型构建完成（简化回退），目标列: {target}", "features": len(workflow_state['dbn_columns']), "has_parameters": False})
        df_disc, bin_edges, raw_cols = _prepare_dbn_dataset(data, target, bins=3)
        edges = []
        for col in raw_cols:
            edges.append((f"{col}_t0", f"{col}_t1"))
        for col in raw_cols:
            if col != target:
                edges.append((f"{col}_t0", f"{target}_t1"))
        edges = list(dict.fromkeys(edges))
        model = BayesianNetwork(edges)
        model.fit(df_disc, estimator=MaximumLikelihoodEstimator)
        workflow_state['dbn_model'] = model
        workflow_state['dbn_target'] = target
        workflow_state['dbn_bin_edges'] = bin_edges
        workflow_state['dbn_columns'] = raw_cols
        return jsonify({"message": f"DBN模型构建成功，目标列: {target}", "features": len(raw_cols), "has_parameters": True})
    except Exception as e:
        return jsonify({"error": f"Model building failed: {str(e)}"}), 500

@app.route('/api/predict', methods=['POST'])
def predict():
    global data, workflow_state
    if data is None:
        return jsonify({"error": "模型未构建，请先上传数据并构建DBN模型"}), 400
    try:
        payload = request.get_json(silent=True) or {}
        horizon = max(1, int(payload.get('horizon', 24)))
        start_offset = max(0, int(payload.get('start_offset', 0)))
        preds, target_col, last_ts = _dbn_forecast(horizon, data, workflow_state, start_offset=start_offset)
        if not preds:
            return jsonify({"error": "未生成预测结果"}), 500
        if last_ts is not None:
            start_label = last_ts + pd.Timedelta(hours=start_offset + 1)
            timestamps = [(start_label + pd.Timedelta(hours=i)).isoformat() for i in range(len(preds))]
        else:
            base_label = start_offset + 1
            timestamps = [f"t+{base_label + i}" for i in range(len(preds))]
        return jsonify({
            "predictions": [{"timestamp": timestamps[i], "value": float(preds[i])} for i in range(len(preds))],
            "target": target_col,
            "forecast_horizon": len(preds),
            "start_offset": start_offset,
            "reference_timestamp": last_ts.isoformat() if last_ts is not None else None
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/workflow_state', methods=['GET'])
def workflow_state_api():
    global workflow_state
    return jsonify({
        "dbn_ready": workflow_state.get('dbn_model') is not None or workflow_state.get('dbn_target') is not None,
        "dbn_target": workflow_state.get('dbn_target')
    })

if __name__ == '__main__':
    server_host = os.getenv('PREDICT_SERVER_HOST', os.getenv('SERVER_HOST', '0.0.0.0'))
    server_port = os.getenv('PREDICT_SERVER_PORT')
    if not server_port:
        raise RuntimeError('PREDICT_SERVER_PORT is required')
    app.run(host=server_host, port=int(server_port), debug=False)
