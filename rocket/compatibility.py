"""Bundled educational OpenRocket 23.09 comparison profile.

References are listed in docs/V2_MODELS.md. No fixture or fitted parameter is
read here. This is a software comparison, not empirical validation.
"""
import math

from .attitude import AngularLoads

LABELS = {'standard':'标准模型', 'openrocket23':'OpenRocket 23.09 兼容（实验性）',
          'legacy16':'1.6 模型（仅复现旧结果）'}


def damping_multiplier(body, lift):
    """Trapezoidal planform, 48 uniformly sampled chords, pitch origin at tip."""
    length = body['length_m']
    root, tip = body['fin_root_m'], body['fin_tip_m']
    weights = [(i/47, root+(tip-root)*(i/47)) for i in range(48)]
    mid = body['fin_position_m'] + sum(
        (u*body['fin_sweep_m'] + .5*chord)*chord for u,chord in weights
    )/sum(chord for _,chord in weights)
    panel = .5*(root+tip)*body['fin_span_m']
    term = (.275*lift.planform_area_m2*length**3
            + .6*min(4,body['fin_count'])*panel*mid**3)
    return 3*term/(lift.area*body['diameter_m'])


def damping_cm(multiplier, rate, speed, tip_cm):
    if not rate or speed<=0:
        return 0.
    return math.copysign(min(max(tip_cm,0.), multiplier*(rate/speed)**2),rate)


class ReferenceLoads(AngularLoads):
    """F, M and N applied together. The same local Mach is used for the tangent."""
    def __init__(self, components, lift):
        super().__init__(components, lift.lift_scale, lift.planform_cp_m)
        self.mach = 0.
        self.symmetric = self.base-self.fin
        self.symmetric_first = self.first-self.fin*self.fin_x

    def load(self,a,cd,cg):
        s = math.sin(a)
        u = min(1.,max(0.,(a-math.radians(80.))/math.radians(20.)))
        axial = cd*(1.-2.*u*u*(3.-2.*u))
        gate = (self.mach/.05)**2 if self.mach<.05 and a>math.pi/4 else 1.
        side = self.force*gate*s*abs(s)
        fins = self.fin*min(a,math.radians(20.))
        symmetric = self.symmetric*s
        moment = (self.symmetric_first*s-symmetric*cg
                  + fins*(self.fin_x-cg) + side*(self.center-cg))
        return axial, symmetric+fins+side, moment
