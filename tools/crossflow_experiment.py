"""Developer-only normal-force ablations; never selected by a project or GUI.

Independent implementation of Niskanen (2013), equations 3.19, 3.26–3.27:
https://openrocket.sourceforge.net/techdoc.pdf
The K=1.1 body-lift force acts at the side-view area centroid. Optional
low-speed attenuation / 20-degree fin cap reproduce specific 23.09 choices
for diagnosis, not a validated replacement for the production aero model.
"""
import math
from scipy.integrate import quad
from rocket.aerodynamics import stability_components
from rocket.geometry import body_radius, contraction


class CrossflowExperiment:
    def __init__(self, base, body, *, fixed_cp=False, low_speed=False, finite_angle=False):
        self.base=base;self.mode=base.mode;self.fixed_cp=fixed_cp
        self.low_speed=low_speed;self.finite_angle=finite_angle
        self.components=stability_components(body)
        self.area=math.pi*body['diameter_m']**2/4
        limits=[0.,body['nose_length_m'],body['length_m']]
        transition=contraction(body)
        if transition:limits += [transition.position_m,transition.position_m+transition.length_m]
        limits=sorted(set(limits));area=moment=0.
        for start,end in zip(limits,limits[1:]):
            area+=quad(lambda x:2*body_radius(body,x),start,end,epsabs=1e-12)[0]
            moment+=quad(lambda x:2*x*body_radius(body,x),start,end,epsabs=1e-12)[0]
        self.planform_area_m2=area;self.planform_cp_m=moment/area

    def normal_components(self, mach, reynolds, alpha):
        # Hold the production damping law fixed to isolate force/moment changes.
        return self.base.normal_components(mach,reynolds,alpha)

    def coeffs(self,mach,reynolds,alpha,powered=False):
        original=self.base.coeffs(mach,reynolds,alpha,powered=powered)
        if abs(alpha)<1e-12:return original
        sine=math.sin(alpha)
        body_cn=1.1*self.planform_area_m2/self.area*sine*sine
        if self.low_speed and mach<.05 and alpha>math.pi/4:
            body_cn *= (mach/.05)**2
        if self.finite_angle:
            terms=[(gradient*(min(alpha,math.radians(20)) if i==1 else sine),cp)
                   for i,(gradient,cp) in enumerate(self.components)]
            base_cn=sum(force for force,_ in terms)
            moment=sum(force*cp for force,cp in terms)
        else:
            base_cn=original.normal_gradient*alpha;moment=base_cn*original.cp_m
        total=base_cn+body_cn
        moment+=body_cn*(original.cp_m if self.fixed_cp else self.planform_cp_m)
        return original._replace(normal_gradient=total/alpha,cp_m=moment/total if abs(total)>1e-12 else original.cp_m)
