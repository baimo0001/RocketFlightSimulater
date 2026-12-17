import copy
from datetime import datetime
from . import __version__
from .project import validate_project, without_source_fields
from .motor import build_motor
from .analysis import analyze
from .flight import simulate


def run_project(project, cancel=None, models=None, observation_times=None, *, compare_models=True):
    validate_project(project)
    p = copy.deepcopy(without_source_fields(project))
    motor = build_motor(p, cancel)
    analysis = analyze(p, motor)
    saved=p.get('flight_calibration')
    # The 1.6 solver has no observation-time API. A saved record is historical
    # metadata in replay mode, independent of an explicit new fitting request.
    legacy_record = p['attitude']['physics'] == 'legacy16' and isinstance(saved, dict)
    if observation_times is None and isinstance(saved,dict) and not legacy_record:
        rec=saved.get('record',{})
        if isinstance(rec,dict):
            observation_times=[s['time_s'] for s in rec.get('samples',[]) if isinstance(s,dict)
                               and 0<=s.get('time_s',-1)<=rec.get('measured_apogee_time_s',-1)]
    flight = simulate(p, motor, cancel, models=models,observation_times=observation_times,
                      compare_models=compare_models)
    warnings = motor.warnings+flight['warnings']
    if min(analysis['stability_initial_cal'], analysis['stability_burnout_cal']) <= 0:
        warnings.append('点火或燃尽静稳定裕度非正；A 档准静态近似失效，B 档可用于检查姿态偏离。')
    result = {'project': p, 'version': __version__, 'created_at': datetime.now().astimezone().isoformat(),
            'analysis': analysis, 'flight': flight, 'warnings': warnings,
            'motor': {'time_s': motor.time.tolist(), 'thrust_n': motor.thrust.tolist(),
                      'remaining_propellant_kg': motor.remaining.tolist(),
                      'pressure_pa': motor.pressure.tolist() if motor.pressure is not None else None,
                      'total_impulse_ns': motor.total_impulse_ns, 'isp_s': motor.isp_s,
                      'propellant_mass_kg': motor.propellant_mass_kg,
                      'duration_s': motor.duration, 'burnout_time_s':motor.burnout_time,
                      'effective_burn_time_s':motor.effective_burn_time}}
    from .calibration import attach_saved_calibration
    if legacy_record:
        result['warnings'].append('1.6 模型复现旧轨迹，保留原标定记录。本次未重新验证标定。')
    elif models is None:
        attach_saved_calibration(result)
    elif 'flight_calibration' in p:
        result['warnings'].append('本次使用外部模型提供器，保存的标定仅保留为原始记录，未作为当前模型的验证结果。')
    return result
