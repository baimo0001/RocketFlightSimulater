"""Zero-angle drag estimates for a cone, cylindrical body and trapezoidal fins.

Equations: Niskanen, OpenRocket technical documentation (2013), §3.4 and
Appendix B, https://openrocket.sourceforge.net/techdoc.pdf. Implemented here
from the published equations, independently of the OpenRocket Java engine.
All coefficients use the body's frontal area. No flight-data tuning is used.
"""
import math
from typing import NamedTuple
from .atmosphere import dynamic_viscosity


AERO_DEFAULTS = {
    'drag_model': 'constant',  # Missing fields in a schema-1 file retain its old physics.
    'drag_scale': 1.,
    'drag_scale_std': None,
    'surface_roughness_m': 60e-6,
    'fin_thickness_m': .001,
    'fin_profile': 'square',
    'powered_base_diameter_m': 0.,  # Unknown/recessed plume: do not assume it fills the base.
    'launch_lug_count': 0,
    'launch_lug_outer_diameter_m': .005,
    'launch_lug_inner_diameter_m': .003,
    'launch_lug_length_m': .02,
}

MODEL_VERSIONS = {'constant': 'constant-1', 'geometry': 'niskanen2013-1'}


class DragEstimate(NamedTuple):
    total: float
    friction: float
    nose_pressure: float
    fin_pressure: float
    base: float
    reynolds: float
    body_friction: float = 0.
    fin_friction: float = 0.
    nose_wave: float = 0.
    fin_leading: float = 0.
    fin_trailing: float = 0.
    fin_interference: float = 0.
    launch_lug: float = 0.


class AeroCoefficients(NamedTuple):
    axial: float
    normal_gradient: float
    cp_m: float
    drag: DragEstimate | None = None


def stability_components(body):
    """Same small-angle Barrowman cone/fin result used by the design analysis."""
    d = body['diameter_m']
    cr, ct, span, sweep = (body[k] for k in ('fin_root_m','fin_tip_m','fin_span_m','fin_sweep_m'))
    midchord = math.hypot(span, sweep+(ct-cr)/2)
    fins = (1+(d/2)/(span+d/2))*(4*body['fin_count']*(span/d)**2)/(1+math.sqrt(1+(2*midchord/(cr+ct))**2))
    x_fins = body['fin_position_m']+sweep/3*(cr+2*ct)/(cr+ct)+(cr+ct-cr*ct/(cr+ct))/6
    return ((2.,2*body['nose_length_m']/3),(fins,x_fins))


def stability_coefficients(body):
    components=stability_components(body)
    total=sum(cna for cna,x in components)
    return total,sum(cna*x for cna,x in components)/total


def _hermite(x, x0, x1, y0, y1, d0, d1):
    u = (x - x0) / (x1 - x0)
    return ((2*u**3-3*u*u+1)*y0 + (u**3-2*u*u+u)*(x1-x0)*d0
            + (-2*u**3+3*u*u)*y1 + (u**3-u*u)*(x1-x0)*d1)


def cone_pressure(mach, sine_half_angle):
    """Eq. 3.86, B.4–B.6; finite, continuous wave-drag rise at Mach 1."""
    low = .8 * sine_half_angle**2
    sonic = sine_half_angle
    slope = 4 / 2.4 * (1 - .5 * sonic)
    if mach <= 1:
        exponent = slope / max(sonic - low, 1e-12)
        return low + (sonic - low) * mach**exponent
    def supersonic(m):
        return 2.1*sine_half_angle**2 + .5*sine_half_angle/math.sqrt(m*m-1)
    if mach >= 1.3:
        return supersonic(mach)
    end_slope = -.5*sine_half_angle*1.3 / (1.3**2-1)**1.5
    return max(0., _hermite(mach, 1., 1.3, sonic, supersonic(1.3), slope, end_slope))


def _stagnation_drag(mach):
    sub = .85*(1+mach*mach/4+mach**4/40)
    if mach <= .95:
        return sub
    sup = .85*(1.84-.76/mach**2+.166/mach**4+.035/mach**6)
    if mach >= 1.05:
        return sup
    u = (mach-.95)/.1
    u = u*u*(3-2*u)
    return (1-u)*sub+u*sup


def _base_drag(mach):
    return .12 + .13*mach*mach if mach <= 1 else .25/mach


def _rounded_leading_edge(mach):
    if mach <= .9:
        return (1-mach*mach)**(-.417)-1
    if mach < 1:
        # Join the published low- and high-speed curves without a jump.
        start = (1-.9**2)**(-.417)-1
        return start + (1.214-.502+.1095-start)*(mach-.9)/.1
    return 1.214-.502/mach**2+.1095/mach**4


class ConstantDrag:
    mode = 'constant'

    def __init__(self, project):
        self.constant = project['body']['drag_coefficient']
        self.length = project['body']['length_m']
        self.area = math.pi*project['body']['diameter_m']**2/4
        self.normal_gradient, self.cp_m = stability_coefficients(project['body'])
        self.components=stability_components(project['body'])

    def normal_components(self,mach,reynolds,alpha):
        return self.components

    def coeffs(self, mach, reynolds, alpha, powered=False):
        drag = self.coefficients(mach, reynolds, powered)
        return AeroCoefficients(drag.total, self.normal_gradient, self.cp_m, drag)

    def coefficients(self, mach, reynolds, powered=False):
        return DragEstimate(self.constant, 0., 0., 0., 0., reynolds)

    def estimate(self, speed, density, temperature, powered=False):
        re = density*abs(speed)*self.length/dynamic_viscosity(temperature)
        return self.coefficients(abs(speed)/math.sqrt(1.4*287.05287*temperature), re, powered)


class GeometryDrag(ConstantDrag):
    """Precompute geometry once; reuse the same model in 1D and 3D solvers."""
    def __init__(self, project):
        super().__init__(project)
        body = {**AERO_DEFAULTS, **project['body']}
        self.mode = 'geometry'
        self.constant = body['drag_coefficient']
        self.length = body['length_m']
        diameter, nose = body['diameter_m'], body['nose_length_m']
        self.area = math.pi*diameter**2/4
        self.sine = diameter/2/math.hypot(nose, diameter/2)
        root, tip, span = (body[key] for key in ('fin_root_m', 'fin_tip_m', 'fin_span_m'))
        thickness, count = body['fin_thickness_m'], body['fin_count']
        mac = 2/3 * (root*root+root*tip+tip*tip)/(root+tip)
        body_wet = math.pi*diameter*(self.length-nose) + math.pi*diameter/2*math.hypot(nose, diameter/2)
        fin_wet = count*(root+tip)*span
        self.body_friction_ratio = (1+diameter/(2*self.length))*body_wet/self.area
        self.fin_friction_ratio = (1+2*thickness/mac)*fin_wet/self.area
        self.fin_area_ratio = count*thickness*span/self.area
        self.sweep_cos2 = span*span/(span*span+body['fin_sweep_m']**2)
        self.profile = body['fin_profile']
        self.roughness_ratio = body['surface_roughness_m']/self.length
        self.powered_base_ratio = max(0., 1-(body['powered_base_diameter_m']/diameter)**2)
        lug_length = body['launch_lug_length_m']
        lug_diameter = body['launch_lug_outer_diameter_m']
        lug_inner = body['launch_lug_inner_diameter_m']
        self.lug_ratio = (body['launch_lug_count']*math.pi/4*(lug_diameter**2
                          - lug_inner**2*max(1-lug_length/lug_diameter,0.))/self.area
                          *max(1.3-.3*lug_length/lug_diameter,1.))

    def estimate(self, speed, density, temperature, powered=False):
        speed = abs(float(speed))
        reynolds = density*speed*self.length/dynamic_viscosity(temperature)
        return self.coefficients(speed/math.sqrt(1.4*287.05287*temperature), reynolds, powered)

    def coefficients(self, mach, reynolds, powered=False):
        smooth = 1/(1.5*math.log(max(reynolds, 1e4))-5.6)**2
        rough = .032*self.roughness_ratio**.2
        if mach <= .8:
            cf = max(smooth, rough)*(1-.1*mach*mach)
        elif mach >= 1.2:
            cf = max(smooth/(1+.15*mach*mach)**.58, rough/(1+.18*mach*mach))
        else:
            # Continuous interpolation of the two compressibility correlations.
            u = (mach-.8)/.4
            u = u*u*(3-2*u)
            sub = max(smooth, rough)*(1-.1*mach*mach)
            sup = max(smooth/(1+.15*mach*mach)**.58, rough/(1+.18*mach*mach))
            cf = (1-u)*sub+u*sup
        body_friction, fin_friction = cf*self.body_friction_ratio, cf*self.fin_friction_ratio
        friction = body_friction+fin_friction
        nose = .8*self.sine**2
        wave = max(0., cone_pressure(mach, self.sine)-nose)
        base_coefficient = _base_drag(mach)
        leading = _stagnation_drag(mach) if self.profile == 'square' else _rounded_leading_edge(mach)
        trailing = {'square': 1., 'rounded': .5, 'airfoil': 0.}[self.profile]*base_coefficient
        fin_leading, fin_trailing = leading*self.sweep_cos2*self.fin_area_ratio, trailing*self.fin_area_ratio
        fins = fin_leading+fin_trailing
        base = base_coefficient*(self.powered_base_ratio if powered else 1.)
        lug = self.lug_ratio*_stagnation_drag(mach)
        # Niskanen §3.4 explicitly neglects fin/body interference and tip-vortex
        # drag at zero AoA. Keep that component visible as zero, not a tuned term.
        return DragEstimate(friction+nose+wave+fins+base+lug, friction, nose, fins, base, reynolds,
                            body_friction, fin_friction, wave, fin_leading, fin_trailing, 0., lug)


def Aerodynamics(project):
    return GeometryDrag(project) if project['body'].get('drag_model', 'constant') == 'geometry' else ConstantDrag(project)


def aerodynamic_curve(project, max_mach=2., points=201, powered=False):
    from .atmosphere import atmosphere
    aero = Aerodynamics(project)
    launch = project['launch']
    rho, _, temperature, sound = atmosphere(launch['altitude_m'],launch['temperature_k'],launch['sea_level_pressure_pa'])
    scale = project['body'].get('drag_scale',1.)
    rows=[]
    for index in range(points):
        mach=max_mach*index/(points-1)
        reynolds=rho*mach*sound*project['body']['length_m']/dynamic_viscosity(temperature)
        estimate=aero.coefficients(mach,reynolds,powered)
        row={'mach':mach,'reynolds':reynolds,'cd_model':estimate.total,'cd_effective':scale*estimate.total}
        row.update({key:scale*value for key,value in estimate._asdict().items() if key not in ('total','reynolds')})
        row['constant']=scale*estimate.total if aero.mode=='constant' else 0.
        rows.append(row)
    return rows
