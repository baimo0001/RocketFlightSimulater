"""Galejs body lift, independently implemented from Niskanen (2013) §3.2.1.

Equations 3.26–3.27, https://openrocket.sourceforge.net/techdoc.pdf:
CN = K A_plan/A_ref sin(alpha)^2, K=1.1; force at the planform centroid.
No coefficient is fitted to flights. Axial drag and damping remain unchanged.
"""
import math
from scipy.integrate import quad
from .geometry import body_radius, contraction

BODY_LIFT_K = 1.1
MODEL_ID = 'galejs-niskanen2013-k1.1-v1'


def cylinder_body_lift(diameter, length, pressure, alpha):
    """Signed cylinder force (N), for independent closed-form validation."""
    return BODY_LIFT_K * diameter * length * pressure * math.sin(alpha) * abs(math.sin(alpha))


class BodyLift:
    def __init__(self, base, body):
        self.base = base
        self.mode = base.mode
        self.area = math.pi * body['diameter_m']**2 / 4
        boundaries = [0., body['nose_length_m'], body['length_m']]
        transition = contraction(body)
        if transition:
            boundaries += [transition.position_m, transition.end_m]
        boundaries = sorted(set(boundaries))
        area = moment = 0.
        for start, end in zip(boundaries, boundaries[1:]):
            area += quad(lambda x: 2*body_radius(body, x), start, end, epsabs=1e-12)[0]
            moment += quad(lambda x: 2*x*body_radius(body, x), start, end, epsabs=1e-12)[0]
        self.planform_area_m2 = area
        self.planform_cp_m = moment / area
        self.lift_scale = BODY_LIFT_K * area / self.area

    def coefficients(self, *args, **kwargs):
        return self.base.coefficients(*args, **kwargs)

    def estimate(self, *args, **kwargs):
        return self.base.estimate(*args, **kwargs)

    def normal_components(self, mach, reynolds, alpha):
        # Preserve the pre-existing damping law; no damping multiplier is fitted.
        return self.base.normal_components(mach, reynolds, alpha)

    def normal_stiffness_components(self, mach, reynolds, alpha):
        derivative = 2*self.lift_scale*abs(math.sin(alpha))*math.cos(alpha)
        return (*self.normal_components(mach, reynolds, alpha), (derivative, self.planform_cp_m))

    def coeffs(self, mach, reynolds, alpha, powered=False):
        original = self.base.coeffs(mach, reynolds, alpha, powered=powered)
        if abs(alpha) < 1e-12:
            return original
        extra = self.lift_scale * math.sin(alpha) * abs(math.sin(alpha))
        normal = original.normal_gradient*alpha
        total = normal + extra
        moment = normal*original.cp_m + extra*self.planform_cp_m
        return original._replace(normal_gradient=total/alpha,
                                 cp_m=moment/total if abs(total)>1e-12 else original.cp_m)
