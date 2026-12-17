"""Single-flight adapter; wind, rail and attitude settings use the shared kernel."""
from .model_sensitivity import product_flight
from .motor import G0


def vertical_acceleration(height, velocity, mass, thrust, cd, area, rho):
    return (thrust-.5*rho*cd*area*velocity*abs(velocity))/mass-G0


def simulate(project, motor, cancel=None, ascent_only=False, models=None, observation_times=None, *, compare_models=False):
    return product_flight(project, motor, {}, cancel, models, compare_models,
                          ascent_only=ascent_only, observation_times=observation_times)
