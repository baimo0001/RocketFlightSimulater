"""Monte Carlo adapter; physics and events are shared with ordinary flight."""
from .kernel import integrate_flight


def simulate_spatial(project, motor, environment, cancel=None, models=None):
    result = integrate_flight(project, motor, environment, cancel=cancel, models=models, retain_samples=False)
    return {'status': result['status'], 'valid_subsonic': result['valid_subsonic'],
            'east_m': result['east_m'], 'north_m': result['north_m'], 'warnings': result['warnings'],
            **{key: result['summary'][key] for key in ('apogee_m', 'deployment_altitude_m',
                 'flight_time_s', 'max_mach', 'rail_exit_speed_m_s')}}
