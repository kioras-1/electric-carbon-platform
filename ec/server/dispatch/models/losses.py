"""Differentiable physical objective, residuals, and alternating losses."""
import torch


def physical_values(energy,batch):
    parameters=batch['parameters'];a,b,g,d,e,f=parameters.unbind(-1)
    # Linear units' unused exponential parameters are zero by encoding.
    thermal=a*energy.square()+b*energy+g+d*torch.exp(e*energy)
    emissions=torch.where(batch['thermal'],thermal,f*energy)
    residuals=torch.einsum('bmn,bn->bm',batch['a'],energy)+batch['c']
    return emissions.sum(-1),residuals


def primal_loss(energy,batch,duals,rho,scales):
    objective,residuals=physical_values(energy,batch)
    residuals=residuals/scales.energy
    return (objective/scales.emission+(duals.detach()*residuals).sum(-1)+rho*residuals.clamp_min(0).square().sum(-1)).mean()


def dual_loss(duals,old_duals,energy,batch,rho,scales):
    with torch.no_grad():
        _,residuals=physical_values(energy.detach(),batch)
        target=(old_duals.detach()+rho*residuals/scales.energy).clamp_min(0)
    return (duals-target).square().mean()
