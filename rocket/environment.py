"""Public environment boundary: absolute-altitude air, AGL wind, ENU velocity."""
from .atmosphere import AirState, StandardAtmosphere, dynamic_viscosity, gravity
from .wind import ConstantWind, ProfileWind

__all__ = ['AirState', 'StandardAtmosphere', 'dynamic_viscosity', 'gravity',
           'ConstantWind', 'ProfileWind']


class Environment(StandardAtmosphere):
    """One project/environment mapping shared by the preview and flight RHS."""
    @classmethod
    def from_project(cls, project, overrides=None):
        l = project['launch']
        env = overrides or {}
        return cls(l['temperature_k'], l['sea_level_pressure_pa'], env.get('density_factor', 1.),
                   l['temperature_offset_k']+env.get('temperature_offset_k', 0.),
                   l['ground_pressure_pa'], l['altitude_m'], l['variable_gravity'])


def flow_numbers(air, speed, length):
    return speed/air.sound_speed, air.density*speed*length/dynamic_viscosity(air.temperature)


__all__ += ['Environment', 'flow_numbers']
