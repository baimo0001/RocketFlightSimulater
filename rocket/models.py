"""Model injection boundary used by all flight entry points.

atmosphere.at(altitude) -> AirState; wind.velocity(time, position) -> ENU.
aerodynamics.coefficients(Mach, Reynolds, powered) -> DragEstimate.
recovery.scheduled_time / altitude_trigger / cd_area -> timing and force law.
"""
from dataclasses import dataclass
from typing import Protocol,Sequence
from .aerodynamics import Aerodynamics
from .atmosphere import StandardAtmosphere,AirState
from .recovery import InstantParachute
from .wind import ConstantWind


class AtmosphereModel(Protocol):
    def at(self,altitude_m:float)->AirState: ...


class WindModel(Protocol):
    def velocity(self,time_s:float,position_m:Sequence[float])->Sequence[float]: ...


class DragModel(Protocol):
    def coefficients(self,mach:float,reynolds:float,powered:bool=False): ...


class RecoveryModel(Protocol):
    mode: str
    def scheduled_time(self,apogee_time:float|None)->float: ...
    def altitude_trigger(self,apogee_time:float|None)->float|None: ...
    def cd_area(self,elapsed_since_deployment_s:float)->float: ...


@dataclass(frozen=True)
class FlightModels:
    atmosphere: AtmosphereModel
    wind: WindModel
    aerodynamics: DragModel
    recovery: RecoveryModel


def build_models(project, environment=None):
    env = environment or {}
    launch = project['launch']
    return FlightModels(
        StandardAtmosphere(launch['temperature_k'], launch['sea_level_pressure_pa'], env.get('density_factor', 1.)),
        ConstantWind(env.get('wind_east_m_s', 0.), env.get('wind_north_m_s', 0.)),
        Aerodynamics(project), InstantParachute(**{key:project['recovery'][key] for key in
                          ('mode','delay_s','deploy_altitude_m','area_m2','drag_coefficient')}))
