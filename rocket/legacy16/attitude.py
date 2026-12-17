"""Linear pitch/yaw stiffness and component damping, without roll."""
import math
from typing import NamedTuple


class RotationParameters(NamedTuple):
    stiffness_nm_rad: float
    damping_nms_rad: float
    natural_frequency_rad_s: float
    damping_ratio: float


def rotation_parameters(q,area,speed,components,cg,inertia,mass_flow=0.,nozzle_position=0.,
                        aerodynamic_factor=1.,jet_factor=1.):
    stiffness=q*area*sum(cna*(x-cg) for cna,x in components)
    damping=(q*area/speed*sum(cna*(x-cg)**2 for cna,x in components)
             if speed>1e-9 else 0.)*aerodynamic_factor
    damping+=jet_factor*mass_flow*(nozzle_position-cg)**2
    frequency=math.sqrt(max(0.,stiffness)/inertia)
    ratio=damping/(2*inertia*frequency) if frequency>0 else 0.
    return RotationParameters(stiffness,damping,frequency,ratio)
