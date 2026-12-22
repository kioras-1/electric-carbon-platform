"""Selected electric-carbon platform: accounts, carbon calculation and prediction proxy."""
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from flask_jwt_extended import JWTManager, jwt_required, create_access_token, get_jwt_identity
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime, timedelta
import os
import copy
import tempfile
import math
import json
import uuid
import requests
import re
import sys
import signal

app = Flask(__name__)
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER_ROOT = os.path.dirname(os.path.abspath(__file__))
if SERVER_ROOT not in sys.path:
    sys.path.insert(0,SERVER_ROOT)
CLIENT_ROOT = os.path.join(PROJECT_ROOT, 'client')
CONFIG_DIR = os.getenv('EC_CONFIG_DIR', os.path.join(PROJECT_ROOT, 'config'))
CONFIG_FILE = os.getenv('EC_CONFIG_FILE', os.path.join(CONFIG_DIR, 'app-config.json'))
DEFAULT_APP_CONFIG = {
    'server': {'host': '0.0.0.0', 'port': 18082, 'client_port': 13729,
               'jwt_secret': 'please-change-this-secret'},
    'prediction': {'endpoint_base': 'http://127.0.0.1:7800', 'predict_path': '/predict'},
    'storage': {'data_dir': os.path.join(SERVER_ROOT, 'data'),
                'uploads_dir': os.path.join(SERVER_ROOT, 'uploads')},
    'neo4j': {'enabled': True, 'uri': 'bolt://127.0.0.1:7687', 'user': 'neo4j',
              'password': '', 'database': 'neo4j'},
    'ollama': {'base_url': 'http://127.0.0.1:11434', 'model': 'qwen2.5:7b',
               'vision_model': 'qwen2.5vl:7b', 'timeout': 90, 'vision_timeout': 120},
}
def _deep_merge(base, override):
    result = copy.deepcopy(base)
    if not isinstance(override, dict):
        return result
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def load_app_config():
    os.makedirs(CONFIG_DIR, exist_ok=True)
    config = copy.deepcopy(DEFAULT_APP_CONFIG)
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
                config = _deep_merge(config, json.load(f))
        except Exception as e:
            print(f"加载配置失败，使用默认配置: {e}")
    else:
        save_app_config(config)
    return config


def save_app_config(config):
    os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
    with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
        json.dump(config, f, ensure_ascii=False, indent=2)


def _env_or_config(env_name, section, key):
    return os.getenv(env_name) or APP_CONFIG.get(section, {}).get(key)


APP_CONFIG = load_app_config()
app.config['JWT_SECRET_KEY'] = _env_or_config('JWT_SECRET', 'server', 'jwt_secret')
app.config['JWT_ACCESS_TOKEN_EXPIRES'] = timedelta(hours=24)
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024
jwt = JWTManager(app)
CORS(app, origins='*', methods=['GET', 'POST', 'PUT', 'DELETE', 'OPTIONS'],
     allow_headers=['Content-Type', 'Authorization'], supports_credentials=False)
PREDICTION_ENDPOINT_BASE = _env_or_config('PREDICTION_ENDPOINT_BASE', 'prediction', 'endpoint_base') or ''
PREDICTION_PREDICT_PATH = _env_or_config('PREDICTION_PREDICT_PATH', 'prediction', 'predict_path') or '/predict'
DATA_DIR = _env_or_config('DATA_DIR', 'storage', 'data_dir')
USERS_DB_FILE = os.path.join(DATA_DIR, 'users.json')
os.makedirs(DATA_DIR, exist_ok=True)
users_db = {}
COAL_CONVERSION_FACTOR = 0.7143
CO2_EMISSION_FACTOR = 3.668
OXIDATION_RATE = 0.944
DUST_REMOVAL_EFFICIENCY = 0.987
COAL_TYPES = {'烟煤': 0.01, '褐煤': 0.01, '贫煤': 0.015, '无烟煤': 0.025, '劣质无烟煤': 0.04}

from knowledge_graph.graph_only_installation import install_dispatch_graph_only as install_dispatch,prepare_factor_task_store
DISPATCH_MANAGER = install_dispatch(app, DATA_DIR, lambda: users_db)
from factor.integration import install_factor
prepare_factor_task_store(DATA_DIR)
FACTOR_MANAGER = install_factor(app, DATA_DIR, lambda: users_db)
from knowledge_graph.integration import install_knowledge_graph
KNOWLEDGE_GRAPH = install_knowledge_graph(app, DATA_DIR, lambda: users_db)
from knowledge_graph.dispatch_bridge import install_dispatch_bridge
DISPATCH_MANAGER = install_dispatch_bridge(app, DATA_DIR, lambda: users_db, DISPATCH_MANAGER)
from knowledge_graph.factor_bridge import install_factor_bridge
FACTOR_MANAGER = install_factor_bridge(app, lambda: users_db, FACTOR_MANAGER)
from knowledge_graph.workflow_api import install_workflow
install_workflow(app, lambda: users_db)
from knowledge_graph.projection_api import install_projection
install_projection(app, lambda: users_db)
from knowledge_graph.automatic import install_automatic
install_automatic(app, lambda: users_db)
from knowledge_graph.unified_source_policy import install_source_policy
install_source_policy(app, lambda: users_db)
from knowledge_graph.document_guidance import install_guidance
install_guidance(app, lambda: users_db)
from system_runtime import install_runtime
DISPATCH_MANAGER = install_runtime(app, lambda: users_db, DISPATCH_MANAGER)
from generation_forecast import generation_api
app.register_blueprint(generation_api)

def load_data():
    """Load retained account data; document and QA data are no longer used."""
    global users_db
    try:
        with open(USERS_DB_FILE, encoding='utf-8') as handle:
            users_db = json.load(handle)
    except FileNotFoundError:
        users_db = {}

def save_users_data():
    """保存用户数据到文件"""
    try:
        with open(USERS_DB_FILE, 'w', encoding='utf-8') as f:
            json.dump(users_db, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"保存用户数据失败: {e}")


def is_admin_user():
    current_user_email = get_jwt_identity()
    current_user = users_db.get(current_user_email)
    return current_user_email, current_user, bool(current_user and current_user.get('role') == 'admin')


def is_super_admin_user():
    current_user_email, current_user, is_admin = is_admin_user()
    return current_user_email, current_user, bool(is_admin and current_user and current_user.get('is_super_admin', False))


def find_user_by_id(user_id):
    for email, user in users_db.items():
        if str(user.get('id')) == str(user_id):
            return email, user
    return None, None


def _json_error(message, status=400):
    return jsonify({'success': False, 'message': message}), status


@app.route('/api/predict', methods=['POST'])
def api_predict_proxy():
    """代理外部深度学习预测端点，端点协议由管理员配置"""
    if not PREDICTION_ENDPOINT_BASE:
        return jsonify({'success': False, 'error': '预测端点未配置，请联系管理员在系统配置中设置'}), 400
    if 'file' not in request.files:
        return jsonify({'success': False, 'error': '请上传CSV文件'}), 400
    upload = request.files['file']
    if not upload.filename:
        return jsonify({'success': False, 'error': '文件名为空'}), 400
    filename = secure_filename(upload.filename) or f'prediction_{uuid.uuid4().hex}.csv'
    temp_path = None
    try:
        suffix = os.path.splitext(filename)[1] or '.csv'
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            upload.save(tmp.name)
            temp_path = tmp.name
        target_columns = request.form.get('target_columns', '[]')
        horizon = request.form.get('horizon', '24')
        time_column = request.form.get('time_column', '')
        endpoint = PREDICTION_ENDPOINT_BASE.rstrip('/') + (PREDICTION_PREDICT_PATH if PREDICTION_PREDICT_PATH.startswith('/') else f'/{PREDICTION_PREDICT_PATH}')
        with open(temp_path, 'rb') as f:
            resp = requests.post(
                endpoint,
                files={'file': (upload.filename, f, upload.mimetype or 'text/csv')},
                data={'target_columns': target_columns, 'horizon': horizon, 'time_column': time_column},
                timeout=600
            )
        try:
            payload = resp.json()
        except ValueError:
            payload = {'success': False, 'error': f'预测端点返回非JSON内容: {resp.text[:200]}'}
        return jsonify(payload), resp.status_code
    except requests.exceptions.RequestException as e:
        return jsonify({'success': False, 'error': f'预测端点不可用: {str(e)}'}), 502
    finally:
        if temp_path and os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass


@app.route('/api/login', methods=['POST'])
def login():
    """用户登录接口（邮箱登录）"""
    try:
        data = request.get_json()
        email = data.get('email', '').strip().lower()
        password = data.get('password', '')
        
        if not email or not password:
            return jsonify({
                'success': False,
                'message': '邮箱和密码不能为空'
            }), 400
        
        # 验证邮箱格式
        import re
        email_pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
        if not re.match(email_pattern, email):
            return jsonify({
                'success': False,
                'message': '邮箱格式不正确'
            }), 400
        
        # 检查用户是否存在
        if email not in users_db:
            return jsonify({
                'success': False,
                'message': '邮箱或密码错误'
            }), 401
        
        user = users_db[email]
        
        # 验证密码（支持哈希和明文兼容）
        password_valid = False
        if user['password'].startswith('pbkdf2:sha256:'):
            # 哈希密码
            password_valid = check_password_hash(user['password'], password)
        else:
            # 明文密码（兼容旧数据，登录后将自动转换为哈希）
            password_valid = (user['password'] == password)
            if password_valid:
                # 自动升级为哈希密码
                user['password'] = generate_password_hash(password)
                save_users_data()
        
        if not password_valid:
            return jsonify({
                'success': False,
                'message': '邮箱或密码错误'
            }), 401
        
        # 检查账户状态
        if user['status'] == 'pending':
            return jsonify({
                'success': False,
                'message': '您的账户正在等待管理员审核，请稍后再试'
            }), 403
        elif user['status'] == 'rejected':
            return jsonify({
                'success': False,
                'message': '您的账户已被拒绝，请联系管理员'
            }), 403
        elif user['status'] != 'approved':
            return jsonify({
                'success': False,
                'message': '账户状态异常，请联系管理员'
            }), 403
        
        # 生成token，包含用户角色信息
        access_token = create_access_token(
            identity=email,
            additional_claims={'role': user['role'], 'is_super_admin': user.get('is_super_admin', False)}
        )
        
        return jsonify({
            'success': True,
            'token': access_token,
            'user': {
                'email': user['email'],
                'username': user.get('username', ''),
                'role': user['role'],
                'is_super_admin': user.get('is_super_admin', False)
            },
            'message': '登录成功'
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'登录失败: {str(e)}'
        }), 500


@app.route('/api/register', methods=['POST'])
def register():
    """用户注册接口（仅支持邮箱注册）"""
    try:
        data = request.get_json()
        email = data.get('email', '').strip().lower()
        password = data.get('password', '')
        username = data.get('username', '').strip()
        
        # 验证必填字段
        if not email or not password:
            return jsonify({
                'success': False,
                'message': '邮箱和密码不能为空'
            }), 400
        
        # 验证邮箱格式
        import re
        email_pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
        if not re.match(email_pattern, email):
            return jsonify({
                'success': False,
                'message': '邮箱格式不正确'
            }), 400
        
        # 验证密码强度（至少6位）
        if len(password) < 6:
            return jsonify({
                'success': False,
                'message': '密码至少需要6个字符'
            }), 400
        
        # 检查邮箱是否已存在
        if email in users_db:
            return jsonify({
                'success': False,
                'message': '该邮箱已被注册'
            }), 400
        
        # 生成用户ID
        user_id = str(len(users_db) + 1)
        
        # 创建新用户（待审核状态）
        new_user = {
            'id': user_id,
            'email': email,
            'password': generate_password_hash(password),  # 使用哈希存储密码
            'username': username or email.split('@')[0],
            'role': 'user',  # 默认为普通用户
            'is_super_admin': False,
            'status': 'pending',  # 待审核
            'created_at': datetime.now().isoformat(),
            'approved_at': None,
            'approved_by': None
        }
        
        # 保存用户
        users_db[email] = new_user
        save_users_data()
        
        return jsonify({
            'success': True,
            'message': '注册成功！请等待管理员审核后再登录',
            'user': {
                'email': email,
                'username': new_user['username']
            }
        }), 201
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'注册失败: {str(e)}'
        }), 500


@app.route('/api/users', methods=['GET'])
@jwt_required()
def get_users():
    """获取用户列表（仅管理员）"""
    try:
        current_user_email = get_jwt_identity()
        current_user = users_db.get(current_user_email)
        
        if not current_user or current_user['role'] != 'admin':
            return jsonify({
                'success': False,
                'message': '权限不足，仅管理员可访问'
            }), 403
        
        # 过滤敏感信息
        users_list = []
        for email, user in users_db.items():
            user_info = {
                'id': user['id'],
                'email': user['email'],
                'username': user.get('username', ''),
                'role': user['role'],
                'is_super_admin': user.get('is_super_admin', False),
                'status': user['status'],
                'created_at': user['created_at'],
                'approved_at': user.get('approved_at'),
                'approved_by': user.get('approved_by')
                # 密码字段不返回
            }
            users_list.append(user_info)
        
        return jsonify({
            'success': True,
            'result': users_list,
            'message': '获取用户列表成功'
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'获取用户列表失败: {str(e)}'
        }), 500


@app.route('/api/users/<user_id>/approve', methods=['POST'])
@jwt_required()
def approve_user(user_id):
    """审核通过用户（仅管理员）"""
    try:
        current_user_email = get_jwt_identity()
        current_user = users_db.get(current_user_email)
        
        if not current_user or current_user['role'] != 'admin':
            return jsonify({
                'success': False,
                'message': '权限不足，仅管理员可操作'
            }), 403
        
        # 查找目标用户
        target_user = None
        target_email = None
        for email, user in users_db.items():
            if user['id'] == user_id:
                target_user = user
                target_email = email
                break
        
        if not target_user:
            return jsonify({
                'success': False,
                'message': '用户不存在'
            }), 404
        
        # 更新用户状态
        target_user['status'] = 'approved'
        target_user['approved_at'] = datetime.now().isoformat()
        target_user['approved_by'] = current_user_email
        
        save_users_data()
        
        return jsonify({
            'success': True,
            'message': '用户审核通过'
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'审核失败: {str(e)}'
        }), 500


@app.route('/api/users/<user_id>/reject', methods=['POST'])
@jwt_required()
def reject_user(user_id):
    """拒绝用户（仅管理员）"""
    try:
        current_user_email = get_jwt_identity()
        current_user = users_db.get(current_user_email)
        
        if not current_user or current_user['role'] != 'admin':
            return jsonify({
                'success': False,
                'message': '权限不足，仅管理员可操作'
            }), 403
        
        # 查找目标用户
        target_user = None
        for email, user in users_db.items():
            if user['id'] == user_id:
                target_user = user
                break
        
        if not target_user:
            return jsonify({
                'success': False,
                'message': '用户不存在'
            }), 404
        
        # 更新用户状态
        target_user['status'] = 'rejected'
        target_user['approved_at'] = datetime.now().isoformat()
        target_user['approved_by'] = current_user_email
        
        save_users_data()
        
        return jsonify({
            'success': True,
            'message': '用户已拒绝'
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'操作失败: {str(e)}'
        }), 500


@app.route('/api/users/<user_id>/role', methods=['PUT'])
@jwt_required()
def update_user_role(user_id):
    """修改用户角色（仅超级管理员）"""
    try:
        current_user_email = get_jwt_identity()
        current_user = users_db.get(current_user_email)
        
        # 检查是否为超级管理员
        if not current_user or not current_user.get('is_super_admin', False):
            return jsonify({
                'success': False,
                'message': '权限不足，仅超级管理员可修改用户角色'
            }), 403
        
        data = request.get_json()
        new_role = data.get('role', '').strip()
        
        if new_role not in ['admin', 'user']:
            return jsonify({
                'success': False,
                'message': '角色必须是admin或user'
            }), 400
        
        # 查找目标用户
        target_user = None
        for email, user in users_db.items():
            if user['id'] == user_id:
                target_user = user
                break
        
        if not target_user:
            return jsonify({
                'success': False,
                'message': '用户不存在'
            }), 404
        
        # 不能修改超级管理员的角色
        if target_user.get('is_super_admin', False):
            return jsonify({
                'success': False,
                'message': '无法修改超级管理员的角色'
            }), 403
        
        # 更新用户角色
        target_user['role'] = new_role
        save_users_data()
        
        return jsonify({
            'success': True,
            'message': f'用户角色已更新为{new_role}'
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'更新失败: {str(e)}'
        }), 500


@app.route('/api/users/change-password', methods=['POST'])
@jwt_required()
def change_own_password():
    """用户修改自己的密码"""
    try:
        current_user_email = get_jwt_identity()
        current_user = users_db.get(current_user_email)
        
        if not current_user:
            return jsonify({
                'success': False,
                'message': '用户不存在'
            }), 404
        
        data = request.get_json()
        old_password = data.get('old_password', '')
        new_password = data.get('new_password', '')
        
        if not old_password or not new_password:
            return jsonify({
                'success': False,
                'message': '旧密码和新密码不能为空'
            }), 400
        
        # 验证新密码长度
        if len(new_password) < 6:
            return jsonify({
                'success': False,
                'message': '新密码至少需要6个字符'
            }), 400
        
        # 验证旧密码
        if current_user['password'].startswith('pbkdf2:sha256:'):
            if not check_password_hash(current_user['password'], old_password):
                return jsonify({
                    'success': False,
                    'message': '旧密码错误'
                }), 401
        else:
            if current_user['password'] != old_password:
                return jsonify({
                    'success': False,
                    'message': '旧密码错误'
                }), 401
        
        # 更新密码
        current_user['password'] = generate_password_hash(new_password)
        save_users_data()
        
        return jsonify({
            'success': True,
            'message': '密码修改成功'
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'修改密码失败: {str(e)}'
        }), 500


@app.route('/api/users/<user_id>/reset-password', methods=['POST'])
@jwt_required()
def reset_user_password(user_id):
    """重置用户密码（管理员）"""
    try:
        current_user_email = get_jwt_identity()
        current_user = users_db.get(current_user_email)
        
        if not current_user or current_user['role'] != 'admin':
            return jsonify({
                'success': False,
                'message': '权限不足，仅管理员可重置密码'
            }), 403
        
        # 查找目标用户
        target_user = None
        for email, user in users_db.items():
            if user['id'] == user_id:
                target_user = user
                break
        
        if not target_user:
            return jsonify({
                'success': False,
                'message': '用户不存在'
            }), 404
        
        # 普通管理员只能重置普通用户密码
        is_super_admin = current_user.get('is_super_admin', False)
        if not is_super_admin:
            if target_user['role'] == 'admin' or target_user.get('is_super_admin', False):
                return jsonify({
                    'success': False,
                    'message': '普通管理员无法重置其他管理员的密码'
                }), 403
        
        # 超级管理员不能被重置密码
        if target_user.get('is_super_admin', False):
            return jsonify({
                'success': False,
                'message': '超级管理员密码只能通过后端脚本修改'
            }), 403
        
        # 生成随机密码（8位）
        import random
        import string
        new_password = ''.join(random.choices(string.ascii_letters + string.digits, k=8))
        
        # 更新密码
        target_user['password'] = generate_password_hash(new_password)
        save_users_data()
        
        return jsonify({
            'success': True,
            'new_password': new_password,
            'message': f'密码已重置为: {new_password}'
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'重置密码失败: {str(e)}'
        }), 500


@app.route('/api/users/<user_id>', methods=['DELETE'])
@jwt_required()
def delete_user(user_id):
    """删除用户（仅管理员）"""
    try:
        current_user_email, current_user, is_admin = is_admin_user()
        if not is_admin:
            return jsonify({
                'success': False,
                'message': '权限不足，仅管理员可删除用户'
            }), 403

        target_email, target_user = find_user_by_id(user_id)
        if not target_user:
            return jsonify({
                'success': False,
                'message': '用户不存在'
            }), 404

        if target_email == current_user_email:
            return jsonify({
                'success': False,
                'message': '不能删除当前登录用户'
            }), 400

        if target_user.get('is_super_admin', False):
            return jsonify({
                'success': False,
                'message': '不能删除超级管理员'
            }), 403

        if target_user.get('role') == 'admin' and not current_user.get('is_super_admin', False):
            return jsonify({
                'success': False,
                'message': '普通管理员不能删除其他管理员'
            }), 403

        del users_db[target_email]
        save_users_data()
        return jsonify({
            'success': True,
            'message': '用户已删除'
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'删除用户失败: {str(e)}'
        }), 500


@app.route('/api/calculate/coal-transport', methods=['POST'])
@jwt_required()
def calculate_coal_transport():
    """计算火电厂单位发电量的电煤调运量"""
    try:
        data = request.get_json()
        standard_coal_consumption = float(data.get('standard_coal_consumption', 0))
        conversion_factor = float(data.get('conversion_factor', COAL_CONVERSION_FACTOR))
        
        if standard_coal_consumption <= 0 or conversion_factor <= 0:
            return jsonify({
                'success': False,
                'message': '输入参数必须大于0'
            }), 400
        
        # 火电厂单位发电量的电煤调运量 = 发电厂标准煤耗 / 原煤转为等质量标煤的转换系数
        coal_transport_amount = standard_coal_consumption / conversion_factor
        
        return jsonify({
            'success': True,
            'result': {
                'coal_transport_amount': round(coal_transport_amount, 4),
                'unit': 'kg/kWh'
            },
            'message': '计算成功'
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'计算失败: {str(e)}'
        }), 500


@app.route('/api/calculate/transport-emission', methods=['POST'])
@jwt_required()
def calculate_transport_emission():
    """计算运输环节的碳排放量"""
    try:
        data = request.get_json()
        
        # 获取输入参数
        coal_transport_amount = float(data.get('coal_transport_amount', 0))
        
        # 铁路运输参数
        railway_ratio = float(data.get('railway_ratio', 0)) / 100
        diesel_ratio = float(data.get('diesel_ratio', 0)) / 100
        railway_distance = float(data.get('railway_distance', 0))
        railway_fuel_consumption = float(data.get('railway_fuel_consumption', 0))
        
        # 公路运输参数
        highway_ratio = float(data.get('highway_ratio', 0)) / 100
        highway_distance = float(data.get('highway_distance', 0))
        highway_fuel_consumption = float(data.get('highway_fuel_consumption', 0))
        
        # 水路运输参数
        waterway_ratio = float(data.get('waterway_ratio', 0)) / 100
        waterway_distance = float(data.get('waterway_distance', 0))
        waterway_fuel_consumption = float(data.get('waterway_fuel_consumption', 0))
        
        # 共同参数
        fuel_heating_value = float(data.get('fuel_heating_value', 43.0))  # 单位燃油对应的燃烧值 MJ/kg
        co2_factor = float(data.get('co2_factor', 74.1))  # 二氧化碳排放因子 kg CO2/GJ
        
        # 计算各运输方式的碳排放量
        # 铁路部分
        railway_emission = (coal_transport_amount * railway_ratio * diesel_ratio * 
                          railway_distance * railway_fuel_consumption * 
                          fuel_heating_value * co2_factor / 1000)
        
        # 公路部分
        highway_emission = (coal_transport_amount * highway_ratio * 
                          highway_distance * highway_fuel_consumption * 
                          fuel_heating_value * co2_factor / 1000)
        
        # 水路部分
        waterway_emission = (coal_transport_amount * waterway_ratio * 
                           waterway_distance * waterway_fuel_consumption * 
                           fuel_heating_value * co2_factor / 1000)
        
        # 总运输碳排放量
        total_transport_emission = railway_emission + highway_emission + waterway_emission
        
        return jsonify({
            'success': True,
            'result': {
                'railway_emission': round(railway_emission, 4),
                'highway_emission': round(highway_emission, 4),
                'waterway_emission': round(waterway_emission, 4),
                'total_transport_emission': round(total_transport_emission, 4),
                'unit': 'kg CO2'
            },
            'message': '运输碳排放量计算成功'
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'计算失败: {str(e)}'
        }), 500


@app.route('/api/calculate/combustion-emission', methods=['POST'])
@jwt_required()
def calculate_combustion_emission():
    """计算燃烧发电的碳排放量"""
    try:
        data = request.get_json()
        
        # 获取输入参数
        coal_consumption = float(data.get('coal_consumption', 0))  # 锅炉额定负荷时的燃煤量
        coal_type = data.get('coal_type', '烟煤')  # 煤种类型
        carbon_content = float(data.get('carbon_content', 0)) / 100  # 燃料煤的收到基的碳的含量
        custom_heat_loss = data.get('custom_heat_loss')  # 自定义热损失率
        
        # 确定未完全燃烧热损失率
        if custom_heat_loss:
            heat_loss_rate = float(custom_heat_loss) / 100
        else:
            heat_loss_rate = COAL_TYPES.get(coal_type, 0.01)
        
        # 计算二氧化碳排放量
        # CO2排放量 = 3.668 * 燃煤量 * (1 - 热损失率) * 碳含量 * 氧化率
        co2_emission = (CO2_EMISSION_FACTOR * coal_consumption * 
                       (1 - heat_loss_rate) * carbon_content * OXIDATION_RATE)
        
        return jsonify({
            'success': True,
            'result': {
                'co2_emission': round(co2_emission, 4),
                'heat_loss_rate': round(heat_loss_rate * 100, 2),
                'oxidation_rate': round(OXIDATION_RATE * 100, 1),
                'unit': 't CO2'
            },
            'message': '燃烧发电碳排放量计算成功'
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'计算失败: {str(e)}'
        }), 500


@app.route('/api/calculate/ash-handling', methods=['POST'])
@jwt_required()
def calculate_ash_handling():
    """计算灰渣处理碳排放量（简化版本）"""
    try:
        data = request.get_json()
        
        # 获取前端输入的简单参数
        coal_amount = float(data.get('coal_amount', 0))  # 电煤调运量 kg/kWh
        ash_content = float(data.get('ash_content', 15)) / 100  # 灰分含量 %
        ash_emission_factor = float(data.get('ash_emission_factor', 0.05))  # 处理排放因子 kg CO₂/kg灰
        
        if coal_amount <= 0:
            return jsonify({
                'success': False,
                'message': '电煤调运量必须大于0'
            }), 400
        
        # 使用合理的默认值进行计算
        # 假设每kWh发电需要的煤量转换为年度总量（假设年发电量为1000万kWh）
        annual_power_generation = 10000000  # kWh
        annual_coal_consumption = coal_amount * annual_power_generation / 1000  # 转换为吨
        
        # 计算灰渣产生量
        ash_production = annual_coal_consumption * ash_content  # 吨
        
        # 计算灰渣处理的碳排放量
        ash_handling_emission = ash_production * ash_emission_factor * 1000  # kg CO₂
        
        # 转换为单位发电量的排放因子
        ash_emission_per_kwh = ash_handling_emission / annual_power_generation  # kg CO₂/kWh
        
        return jsonify({
            'success': True,
            'result': {
                'ash_handling_emission': round(ash_emission_per_kwh, 6),
                'ash_production': round(ash_production, 2),
                'total_ash_emission': round(ash_handling_emission, 2),
                'unit': 'kg CO₂/kWh'
            },
            'message': '灰渣处理碳排放量计算成功'
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'计算失败: {str(e)}'
        }), 500


@app.route('/api/calculate/total-consumption', methods=['POST'])
@jwt_required()
def calculate_total_consumption():
    """计算消费环节总的碳排放量"""
    try:
        data = request.get_json()
        
        combustion_co2 = float(data.get('combustion_co2', 0))  # 燃烧产生的二氧化碳排放 t CO2
        ash_transport_co2 = float(data.get('ash_transport_co2', 0))  # 灰渣运输的碳排放量 t CO2
        
        # 计算总碳排放量
        total_consumption_emission = combustion_co2 + ash_transport_co2
        
        return jsonify({
            'success': True,
            'result': {
                'combustion_co2': round(combustion_co2, 4),
                'ash_transport_co2': round(ash_transport_co2, 4),
                'total_consumption_emission': round(total_consumption_emission, 4),
                'unit': 't CO2'
            },
            'message': '消费环节总碳排放量计算成功'
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'计算失败: {str(e)}'
        }), 500


@app.route('/api/')
def index():
    return jsonify({
        'message': '电碳系统API服务正在运行',
        'version': '1.0.0'
    })


@app.route('/')
def client_index():
    return send_from_directory(CLIENT_ROOT, 'index.html')


@app.route('/<path:filename>')
def client_static(filename):
    if filename.startswith('api/'):
        return jsonify({'success': False, 'message': '接口不存在'}), 404
    safe_path = os.path.abspath(os.path.join(CLIENT_ROOT, filename))
    if not safe_path.startswith(os.path.abspath(CLIENT_ROOT)):
        return jsonify({'success': False, 'message': '非法路径'}), 400
    if os.path.isdir(safe_path):
        return send_from_directory(safe_path, 'index.html')
    return send_from_directory(CLIENT_ROOT, filename)


if __name__ == '__main__':
    load_data()
    host = os.getenv('SERVER_HOST') or os.getenv('HOST') or APP_CONFIG['server']['host']
    port = int(os.getenv('SERVER_PORT') or os.getenv('CORE_API_PORT') or os.getenv('PORT') or APP_CONFIG['server']['port'])
    print('A2 host process: '+str(os.getpid()),flush=True)
    def stop_dispatch_host(_signum,_frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM,stop_dispatch_host)
    try:
        FACTOR_MANAGER.start()
        DISPATCH_MANAGER.start()
        from system_runtime import running
        running()
        app.run(debug=os.getenv('DEBUG', 'false').lower() == 'true', host=host, port=port,use_reloader=False)
    finally:
        try:FACTOR_MANAGER.stop()
        finally:DISPATCH_MANAGER.shutdown()
