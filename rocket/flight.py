"""Single-flight adapter; wind, rail and attitude settings use the shared kernel."""
from .kernel import integrate_flight
from .motor import G0


def vertical_acceleration(height, velocity, mass, thrust, cd, area, rho):
    return (thrust-.5*rho*cd*area*velocity*abs(velocity))/mass-G0


def simulate(project, motor, cancel=None, ascent_only=False, models=None):
    return integrate_flight(project, motor, cancel=cancel, models=models, ascent_only=ascent_only)
