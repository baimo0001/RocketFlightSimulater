import math
from dataclasses import dataclass

G0 = 9.80665
R = 287.05287
EARTH_RADIUS_M = 6371000.


def dynamic_viscosity(temperature_k):
    """Sutherland dry-air viscosity in Pa s; temperatures are kelvin."""
    return 1.716e-5*(temperature_k/273.15)**1.5*(273.15+110.4)/(temperature_k+110.4)


def gravity(altitude_m):
    return G0*(EARTH_RADIUS_M/(EARTH_RADIUS_M+altitude_m))**2


@dataclass(frozen=True)
class AirState:
    density: float
    pressure: float
    temperature: float
    sound_speed: float

    @property
    def viscosity(self):
        return dynamic_viscosity(self.temperature)


@dataclass(frozen=True)
class StandardAtmosphere:
    temperature_k: float = 288.15
    sea_level_pressure_pa: float = 101325.
    density_factor: float = 1.
    temperature_offset_k: float = 0.
    ground_pressure_pa: float | None = None
    ground_altitude_m: float = 0.
    variable_gravity: bool = False

    def at(self, altitude_m):
        reference = self.temperature_k+self.temperature_offset_k
        pressure0 = self.sea_level_pressure_pa
        if self.ground_pressure_pa is not None:
            ground = atmosphere(self.ground_altitude_m, reference, pressure0)[1]
            pressure0 *= self.ground_pressure_pa/ground
        rho, pressure, temperature, sound = atmosphere(altitude_m, reference, pressure0)
        return AirState(rho*self.density_factor, pressure, temperature, sound)

    def gravity(self, altitude_m):
        return gravity(altitude_m) if self.variable_gravity else G0


def atmosphere(altitude_m, temperature_k=288.15, pressure_pa=101325.):
    """干空气两层静力近似，-500~20000 m；海平面温度/压力可指定。"""
    if not -500 <= altitude_m <= 20000:
        from .project import ProjectError
        raise ProjectError('大气模型超出 -500~20000 m 适用范围')
    lapse = .0065
    if altitude_m <= 11000:
        t = temperature_k-lapse*altitude_m
        p = pressure_pa*(t/temperature_k)**(G0/(R*lapse))
    else:
        t = temperature_k-lapse*11000
        p11 = pressure_pa*(t/temperature_k)**(G0/(R*lapse))
        p = p11*math.exp(-G0*(altitude_m-11000)/(R*t))
    return p/(R*t), p, t, math.sqrt(1.4*R*t)
