"""Feasible capacity-proportional baseline and convex numerical reference."""
import time
import numpy as np
from scipy.optimize import minimize, linprog

from dispatch.knowledge.store import capacity_summary
from .problem import evaluate, unit_emission, emission_derivative


def baseline(snapshot):
    start=time.perf_counter()
    capacity=capacity_summary(snapshot)
    if capacity['feasibility']!='feasible':
        raise ValueError('场景容量不可行，无法生成基准方案')
    rows={r['unit_id']:r for r in snapshot['unit_periods']}
    units={u['id']:u for u in snapshot['units']}
    plant_bounds=capacity['plants']
    minimum=sum(p['min_energy_kwh'] for p in plant_bounds)
    target=max(minimum,snapshot['scenario']['demand_kwh'])
    slack=sum(p['max_energy_kwh']-p['min_energy_kwh'] for p in plant_bounds)
    ratio=(target-minimum)/slack if slack>0 else 0.
    energies={}
    for p in plant_bounds:
        ids=[u for u in snapshot['unit_order'] if units[u]['plant_id']==p['plant_id']]
        plant_target=p['min_energy_kwh']+ratio*(p['max_energy_kwh']-p['min_energy_kwh'])
        lower=sum(rows[u]['min_energy_kwh'] for u in ids)
        room=sum(rows[u]['max_energy_kwh']-rows[u]['min_energy_kwh'] for u in ids)
        fraction=(plant_target-lower)/room if room>0 else 0.
        for uid in ids:
            r=rows[uid]
            energies[uid]=r['min_energy_kwh']+fraction*(r['max_energy_kwh']-r['min_energy_kwh'])
    result=evaluate(snapshot,energies,'baseline')
    if not result['feasible']:
        raise RuntimeError('基准构造未通过独立约束检查')
    result.update(solver='hierarchical_capacity_proportional',solve_seconds=time.perf_counter()-start)
    return result


def reference(snapshot):
    start=time.perf_counter()
    base=baseline(snapshot)
    ids=snapshot['unit_order'];units={u['id']:u for u in snapshot['units']}
    rows={r['unit_id']:r for r in snapshot['unit_periods']}
    # Scaling is solver-local; all reporting and independent checks use physical units.
    scale=max(1.,max(r['max_energy_kwh'] for r in rows.values()))
    bounds=[(rows[u]['min_energy_kwh']/scale,rows[u]['max_energy_kwh']/scale) for u in ids]
    a=[];b=[]
    for p in snapshot['plant_periods']:
        mask=np.array([float(units[u]['plant_id']==p['plant_id']) for u in ids])
        a.extend([mask,-mask]);b.extend([p['max_energy_kwh']/scale,-p['min_energy_kwh']/scale])
    a.append(-np.ones(len(ids)));b.append(-snapshot['scenario']['demand_kwh']/scale)
    a=np.array(a);b=np.array(b)
    def objective(x):
        return sum(unit_emission(units[u],max(0.,float(x[i]*scale))) for i,u in enumerate(ids))/scale
    def gradient(x):
        return np.array([emission_derivative(units[u],max(0.,float(x[i]*scale))) for i,u in enumerate(ids)])
    x0=np.array([base['energy_kwh'][u]/scale for u in ids])
    result=minimize(objective,x0,jac=gradient,method='SLSQP',bounds=bounds,
                    constraints=[dict(type='ineq',fun=lambda x:b-a@x,jac=lambda x:-a)],
                    options=dict(ftol=1e-11,maxiter=1000))
    plan=evaluate(snapshot,{u:float(result.x[i]*scale) for i,u in enumerate(ids)},'reference')
    # Supporting hyperplane of convex F yields a numerical lower bound over same polytope.
    tangent=linprog(gradient(result.x),A_ub=a,b_ub=b,bounds=bounds,method='highs')
    lower=None;gap=None
    if tangent.success:
        lower=float((objective(result.x)+tangent.fun-gradient(result.x)@result.x)*scale)
        gap=max(0.,plan['total_emission_kg_co2e']-lower)
    allowed_gap=max(1e-4,1e-6*abs(plan['total_emission_kg_co2e']))
    bound_consistent=lower is not None and lower<=plan['total_emission_kg_co2e']+allowed_gap
    quality=bool(result.success and plan['feasible'] and bound_consistent and gap is not None and gap<=allowed_gap)
    plan.update(solver='SLSQP',solver_success=bool(result.success),solver_status=int(getattr(result,'status',0)),
                solver_message=str(result.message),iterations=int(getattr(result,'nit',0)),
                numerical_lower_bound_kg_co2e=lower,numerical_gap_kg_co2e=gap,lower_bound_consistent=bound_consistent,
                reference_accepted=quality,proof='numerical_convex_tangent_LP_bound_not_formal_certificate',
                solve_seconds=time.perf_counter()-start)
    return plan


def solve_comparison(snapshot):
    capacity=capacity_summary(snapshot)
    if capacity['feasibility']!='feasible':
        return dict(status='infeasible',input_snapshot=snapshot,capacity_summary=capacity,plans=None)
    base=baseline(snapshot);ref=reference(snapshot)
    accepted=ref['reference_accepted']
    saving=base['total_emission_kg_co2e']-ref['total_emission_kg_co2e'] if accepted else None
    return dict(status='succeeded' if accepted else 'reference_failed',source_type='simulation',
                input_snapshot=snapshot,capacity_summary=capacity,plans=dict(baseline=base,reference=ref),
                reduction_kg_co2e=saving,
                reduction_percent=100*saving/base['total_emission_kg_co2e'] if saving is not None and base['total_emission_kg_co2e']>0 else None,
                neural_model_used=False)
