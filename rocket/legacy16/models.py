"""Model injection boundary used by all flight entry points.

atmosphere.at(altitude) -> AirState; wind.velocity(time, position) -> ENU.
aerodynamics.coeffs(Mach, Reynolds, alpha, powered) -> axial/normal-gradient/CP.
recovery.chutes / cd_area_at(time, deployments) -> trigger definitions and force law.
"""
from dataclasses import dataclass
from typing import Protocol,Sequence
from .aerodynamics import Aerodynamics
from ..atmosphere import StandardAtmosphere,AirState
from .recovery import RecoverySystem, Chute
from ..mass import MassState
from ..wind import ConstantWind, ProfileWind, reference_wind
import math


class AtmosphereModel(Protocol):
    def at(self,altitude_m:float)->AirState: ...


class WindModel(Protocol):
    def velocity(self,time_s:float,position_m:Sequence[float])->Sequence[float]: ...


class DragModel(Protocol):
    def coeffs(self,mach:float,reynolds:float,alpha:float,powered:bool=False): ...


class RecoveryModel(Protocol):
    mode: str
    chutes: list[Chute]
    def cd_area_at(self,time_s:float,deployments:dict[str,float])->float: ...


class MassProvider(Protocol):
    def at(self,time_s:float)->MassState: ...


@dataclass(frozen=True)
class FlightModels:
    atmosphere: AtmosphereModel
    wind: WindModel
    aerodynamics: DragModel
    recovery: RecoveryModel
    mass: MassProvider | None = None


def build_models(project, environment=None):
    env = environment or {}
    launch = project['launch']
    wind=project['wind'];base_east,base_north=reference_wind(wind)
    east=env.get('wind_east_m_s',base_east);north=env.get('wind_north_m_s',base_north)
    table=wind['table'] if wind['mode']=='table' else ()
    if table and ('wind_east_m_s' in env or 'wind_north_m_s' in env):
        length=math.hypot(base_east,base_north)
        if length>1e-12:
            scale=math.hypot(east,north)/length
            turn=math.atan2(north,east)-math.atan2(base_north,base_east)
            cosine,sine=math.cos(turn),math.sin(turn)
            table=[(z,scale*(e*cosine-n*sine),scale*(e*sine+n*cosine)) for z,e,n in table]
        else:table=[(z,e+east,n+north) for z,e,n in table]
    wind_model=ConstantWind(east,north)
    if wind['mode']!='constant' or wind['gust_enabled'] or env.get('gust_sigma_m_s',0)>0:
        sigma=env.get('gust_sigma_m_s',math.hypot(east,north)*wind['gust_fraction'] if wind['gust_enabled'] else 0.)
        wind_model=ProfileWind(east,north,wind['reference_height_m'],
            env.get('wind_shear_exponent',wind['shear_exponent']) if wind['mode']=='power' else 0.,
            table,sigma,wind['gust_tau_s'],
            int(env.get('gust_seed',wind['seed'])),project['solver']['max_time_s'],wind['gust_step_s'])
    recovery=dict(project['recovery']);recovery['main']=dict(recovery['main'])
    recovery['delay_s']=max(0.,recovery['delay_s']+env.get('deployment_delay_offset_s',0.))
    for config in (recovery,recovery['main']):config['area_m2']*=env.get('parachute_factor',1.)
    return FlightModels(
        StandardAtmosphere(launch['temperature_k'],launch['sea_level_pressure_pa'],env.get('density_factor',1.),
            launch['temperature_offset_k']+env.get('temperature_offset_k',0.),launch['ground_pressure_pa'],
            launch['altitude_m'],launch['variable_gravity']),wind_model,Aerodynamics(project),RecoverySystem(recovery))
