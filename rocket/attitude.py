"""Linear pitch/yaw stiffness and component damping, without roll."""
import math
from typing import NamedTuple


class RotationParameters(NamedTuple):
    stiffness_nm_rad: float
    damping_nms_rad: float
    natural_frequency_rad_s: float
    damping_ratio: float | None


def rotation_parameters(q,area,speed,components,cg,inertia,mass_flow=0.,nozzle_position=0.,
                        aerodynamic_factor=1.,jet_factor=1.):
    stiffness=q*area*sum(cna*(x-cg) for cna,x in components)
    damping=(q*area/speed*sum(cna*(x-cg)**2 for cna,x in components)
             if speed>1e-9 else 0.)*aerodynamic_factor
    damping+=jet_factor*mass_flow*(nozzle_position-cg)**2
    frequency=math.sqrt(max(0.,stiffness)/inertia)
    ratio=damping/(2*inertia*frequency) if frequency>0 else 0.
    return RotationParameters(stiffness,damping,frequency,ratio)


class AngularLoads:
    """Continuous B-mode components. The last output is moment/(q S) in metres.

    The side-view contribution is the literature K times area ratio (or 0).
    Its moment is summed directly so a zero net normal force never divides by CN.
    Diagnostic variants are supplied only by the paired ablation runner.
    """
    def __init__(self,components,side=0.,centroid=0.,variant='both'):
        self.base=sum(g for g,x in components)
        self.first=sum(g*x for g,x in components)
        self.fin,self.fin_x=components[1] if len(components)>1 else (0.,0.)
        self.force=0. if variant=='moment' else side
        self.moment=0. if variant=='force' else side
        self.center=self.first/self.base if variant=='static_cp' and self.base else centroid
        self.variant=variant

    def load(self,a,cd,cg):
        s,c=math.sin(a),math.cos(a)
        # C1 signed axial coefficient, 80..100 degrees.
        u=min(1.,max(0.,(a-math.radians(80.))/math.radians(20.)))
        axial=cd*(1.-2.*u*u*(3.-2.*u))
        cn=self.base*s*c+self.force*s*abs(s)
        pitch=(self.first-self.base*cg)*s*c+self.moment*(self.center-cg)*s*abs(s)
        if self.variant in ('fin_cap','nose_sine'):
            # Developer comparisons to the clipped-fin / sine-body alternatives.
            if self.variant=='fin_cap':
                extra=self.fin*(min(a,math.pi-a,math.radians(20.))-s*c)
                cn+=extra
                pitch+=extra*(self.fin_x-cg)
            else:
                cn+=(self.base-self.fin)*s*(1.-c)
                pitch+=(self.first-self.fin*self.fin_x-(self.base-self.fin)*cg)*s*(1.-c)
        return axial,cn,pitch

    def tangent(self,a,cg,q_area,inertia,damping):
        # Partial derivatives of the current planar moment at fixed q, Mach
        # and mass. Relative pitch error is positive in the restoring direction.
        h=1.e-6
        # Differentiate the two additive terms separately to avoid loss of
        # rate precision when the static torque dominates the perturbation.
        def static_torque(angle):
            return q_area*self.load(angle,0.,cg)[2]
        def rate_torque(rate):
            return -damping*rate
        stiffness=(static_torque(a+h)-static_torque(a-h))/(2*h)
        drag=(rate_torque(-h)-rate_torque(h))/(2*h)
        freq=math.sqrt(abs(stiffness)/inertia)
        ratio=drag/(2*inertia*freq) if stiffness>0 else None
        return RotationParameters(stiffness,drag,freq,ratio)
