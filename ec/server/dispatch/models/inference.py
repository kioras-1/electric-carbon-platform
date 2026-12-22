import time
import torch

from dispatch.core.problem import evaluate
from .encoding import encode,collate


def predict_snapshot(gat,scales,snapshot):
    """No solver projection/repair; infeasible inputs are rejected by encoder."""
    start=time.perf_counter();device=next(gat.parameters()).device
    batch=collate([encode(snapshot,scales)],device)
    gat.eval()
    with torch.no_grad():
        energy=gat(batch)[0].cpu().tolist()
    result=evaluate(snapshot,dict(zip(snapshot['unit_order'],energy)),'model_raw')
    result['inference_seconds']=time.perf_counter()-start
    result['repaired']=False
    return result
