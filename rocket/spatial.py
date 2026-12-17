"""Monte Carlo adapter; physics and events are shared with ordinary flight."""
from .model_sensitivity import product_flight


def simulate_spatial(project, motor, environment, cancel=None, models=None):
    compare = (project.get('montecarlo') or {}).get('compare_models',False)
    result = product_flight(project,motor,environment,cancel,models,compare,retain_samples=False)
    return {'status': result['status'], 'valid_subsonic': result['valid_subsonic'],
            'east_m': result['east_m'], 'north_m': result['north_m'], 'warnings': result['warnings'],
            'statically_stable':result['statically_stable'], 'assessment':result['assessment'],
            **result['summary']}
