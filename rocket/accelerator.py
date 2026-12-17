"""Fast-path eligibility. All unrecognized providers use the full evaluator."""
import os

from .aerodynamics import ConstantDrag
from .dynamics import FlightDynamics
from .wind import ConstantWind
from .motor import Motor

try:
    from ._point import Point
except ImportError:
    Point=None


def bind(dynamics, custom):
    d=dynamics
    if (Point is None or custom or type(d) is not FlightDynamics or
            os.environ.get('NEBULA_PURE_PYTHON')=='1' or type(d.motor) is not Motor or
            d.mode!='B' or type(d.aero) is not ConstantDrag or
            type(d.models.wind) is not ConstantWind or d.models.wind.up_m_s or
            d.models.atmosphere.ground_pressure_pa is not None or
            d.env.get('ablation') or 'aero_damping' in d.env):
        return None
    settings=d.p['attitude']
    for side in ('east','north'):
        tilt='thrust_tilt_'+side+'_deg'
        if settings[tilt] or d.env.get(tilt) or settings['thrust_offset_'+side+'_m']:
            return None
    return Point(d).point
