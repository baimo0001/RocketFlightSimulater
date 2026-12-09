"""Seeded, cancellable Monte Carlo recovery simulations without GUI imports."""
import copy
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from datetime import datetime
import math
import multiprocessing
import os
from time import perf_counter

from . import __version__
from .project import ProjectError, validate_project, without_source_fields


MODEL_DESCRIPTION = ('简化三维平移模型：平坦地面、定常水平风、固定推力轴、相对空气速度阻力；'
                     '不模拟姿态翻滚、迎风转向、阵风或地形。95%椭圆覆盖本次有效落点样本，'
                     '不是均值置信区间，也不是实际安全区保证。')


def _finite_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def default_config():
    return dict(trials=500, seed=12345, workers=0,
                wind_speed_mean_m_s=3., wind_speed_std_m_s=1.,
                wind_direction_mean_deg=0., wind_direction_std_deg=10.,
                thrust_error_pct=3., mass_error_pct=2., density_error_pct=3.,
                rail_tilt_deg=0., rail_azimuth_deg=0., rail_error_deg=.5,
                latitude_deg=None, longitude_deg=None, risk_zones=[])


def validate_config(config=None):
    if config is not None and not isinstance(config, dict):
        raise ProjectError('散布设置：需要 JSON 参数对象')
    result = default_config()
    unknown = set(config or {}) - set(result)
    if unknown:
        raise ProjectError('散布设置：未知字段 ' + ', '.join(sorted(map(str, unknown))))
    result.update(copy.deepcopy(config or {}))

    def number(key, label, lower, upper, integer=False, upper_open=False):
        value = result[key]
        if not _finite_number(value) or (integer and int(value) != value):
            raise ProjectError(label + '：需要' + ('整数' if integer else '有限数值'))
        if value < lower or (value >= upper if upper_open else value > upper):
            raise ProjectError(f'{label}：范围为 {lower} 至 ' + ('小于 ' if upper_open else '') + str(upper))
        result[key] = int(value) if integer else float(value)

    number('trials', '仿真次数', 1, 20000, True)
    number('seed', '随机种子', 0, 2**32-1, True)
    number('workers', '并行进程数', 0, 16, True)
    number('wind_speed_mean_m_s', '平均风速', 0, 100)
    number('wind_speed_std_m_s', '风速标准差', 0, 100)
    number('wind_direction_mean_deg', '风的来向', 0, 360)
    number('wind_direction_std_deg', '风向标准差', 0, 180)
    for key, label in [('thrust_error_pct', '推力误差'), ('mass_error_pct', '质量误差'),
                       ('density_error_pct', '空气密度误差')]:
        number(key, label, 0, 100, upper_open=True)
    number('rail_tilt_deg', '导轨倾角', 0, 15)
    number('rail_azimuth_deg', '导轨方位角', 0, 360)
    number('rail_error_deg', '导轨每轴指向误差', 0, 5)
    slope = math.tan(math.radians(result['rail_tilt_deg']))
    azimuth = math.radians(result['rail_azimuth_deg'])
    error = math.tan(math.radians(result['rail_error_deg']))
    maximum = math.degrees(math.atan(math.hypot(abs(slope*math.sin(azimuth))+error,
                                               abs(slope*math.cos(azimuth))+error)))
    if maximum > 20 + 1e-10:
        raise ProjectError('导轨指向：倾角与每轴误差组合会超过20°模型范围')
    if (result['latitude_deg'] is None) != (result['longitude_deg'] is None):
        raise ProjectError('发射点：纬度和经度须同时填写或同时留空')
    if result['latitude_deg'] is not None:
        number('latitude_deg', '发射点纬度', -85, 85)
        number('longitude_deg', '发射点经度', -180, 180)
    zones = result['risk_zones']
    if not isinstance(zones, list) or len(zones) > 20:
        raise ProjectError('风险区域：需要不多于20个圆形区域')
    for zone in zones:
        if (not isinstance(zone, dict) or set(zone) != {'name', 'east_m', 'north_m', 'radius_m'}
                or not isinstance(zone['name'], str) or not zone['name'].strip() or len(zone['name']) > 100):
            raise ProjectError('风险区域：需要名称、东坐标、北坐标和半径')
        for key in ('east_m', 'north_m', 'radius_m'):
            value = zone[key]
            if not _finite_number(value):
                raise ProjectError('风险区域坐标和半径需要有限数值')
        if zone['radius_m'] <= 0:
            raise ProjectError('风险区域半径必须为正数')
    return result


def sample_inputs(config):
    import numpy as np

    c = validate_config(config)
    slope = math.tan(math.radians(c['rail_tilt_deg']))
    azimuth = math.radians(c['rail_azimuth_deg'])
    inputs = []
    # Separate per-trial streams preserve a run's prefix when N is increased.
    for sequence in np.random.SeedSequence(c['seed']).spawn(c['trials']):
        rng = np.random.default_rng(sequence)
        speed = c['wind_speed_mean_m_s']
        if c['wind_speed_std_m_s']:
            speed = -1.
            while speed < 0:
                speed = float(rng.normal(c['wind_speed_mean_m_s'], c['wind_speed_std_m_s']))
        direction = float((c['wind_direction_mean_deg'] + rng.normal(0, c['wind_direction_std_deg'])) % 360)
        radians = math.radians(direction)
        row = dict(wind_speed_m_s=speed, wind_direction_deg=direction,
                   wind_east_m_s=-speed*math.sin(radians), wind_north_m_s=-speed*math.cos(radians))
        for name in ('thrust', 'mass', 'density'):
            deviation = c[name + '_error_pct'] / 100
            row[name + '_factor'] = float(rng.uniform(1-deviation, 1+deviation))
        for axis, nominal in [('east', slope*math.sin(azimuth)), ('north', slope*math.cos(azimuth))]:
            perturbation = math.tan(math.radians(float(rng.uniform(-c['rail_error_deg'], c['rail_error_deg']))))
            row['tilt_' + axis + '_deg'] = math.degrees(math.atan(nominal + perturbation))
        inputs.append(row)
    return inputs


_worker_project = _worker_motor = _worker_stable = _worker_cancel = None
_worker_models_factory = None


def _initialize_worker(project, motor, stable, cancel, models_factory=None):
    global _worker_project, _worker_motor, _worker_stable, _worker_cancel, _worker_models_factory
    _worker_project, _worker_motor, _worker_stable, _worker_cancel = project, motor, stable, cancel
    _worker_models_factory = models_factory


def _run_trial(index, environment):
    from .spatial import simulate_spatial

    try:
        models = _worker_models_factory(_worker_project,environment) if _worker_models_factory else None
        flight = simulate_spatial(_worker_project, _worker_motor, environment, _worker_cancel,models=models)
        return dict(index=index, inputs=environment, valid=bool(flight['status'] == 'landed'
                    and flight['valid_subsonic'] and _worker_stable), error=None,
                    **{key: flight[key] for key in ('status', 'east_m', 'north_m', 'apogee_m',
                         'deployment_altitude_m', 'flight_time_s', 'max_mach', 'warnings')})
    except Exception as error:
        if _worker_cancel.is_set():
            raise ProjectError('计算已取消') from error
        return dict(index=index, inputs=environment, valid=False, status='failed',
                    east_m=None, north_m=None, apogee_m=None, deployment_altitude_m=None,
                    flight_time_s=None, max_mach=None, error=str(error), warnings=[])


def run_dispersion(project, config=None, cancel=None, progress=None, models_factory=None):
    """Run on a coordinator thread or from CLI; the callback never runs in Tk.

    Completed rows and source settings are snapshots. Each worker receives a
    precomputed deterministic motor once and integrates independent full flights.
    """
    from .dispersion_stats import summarize_trials

    started = perf_counter()
    validate_project(project)
    p = copy.deepcopy(without_source_fields(project))
    c = validate_config(config)
    workers = min(c['trials'], c['workers'] or min(4, max(1, (os.cpu_count() or 2)-1)))
    rows = []
    cancelled = lambda: cancel is not None and cancel.is_set()
    if progress is not None:
        progress(0, c['trials'])
    if not cancelled():
        from .motor import build_motor
        from .analysis import analyze

        try:
            motor = build_motor(p, cancel)
        except ProjectError:
            if not cancelled():
                raise
            motor = None
        stable = False
        environments = []
        if motor is not None and not cancelled():
            analysis = analyze(p, motor)
            stable = min(analysis['stability_initial_cal'], analysis['stability_burnout_cal']) > 0
            environments = sample_inputs(c)
        context = multiprocessing.get_context('spawn')
        stop = context.Event()
        pool = None
        pending = {}
        next_index = 0
        try:
            if motor is not None and not cancelled():
                pool = ProcessPoolExecutor(max_workers=workers, mp_context=context,
                                           initializer=_initialize_worker, initargs=(p, motor, stable, stop, models_factory))
                while next_index < c['trials'] or pending:
                    if cancelled():
                        break
                    while next_index < c['trials'] and len(pending) < workers * 2:
                        future = pool.submit(_run_trial, next_index+1, environments[next_index])
                        pending[future] = next_index
                        next_index += 1
                    done, _ = wait(pending, timeout=.05, return_when=FIRST_COMPLETED)
                    for future in sorted(done, key=lambda f: pending[f]):
                        if cancelled():
                            break
                        pending.pop(future)
                        rows.append(future.result())
                        if progress is not None:
                            progress(len(rows), c['trials'])
        finally:
            stop.set()
            for future in pending:
                future.cancel()
            if pool is not None:
                pool.shutdown(wait=True, cancel_futures=True)
            if cancelled():
                # Cancellation may arrive between harvesting two futures that
                # are both already complete. Retain every successfully returned
                # trial; interrupted/queued work has no fictional landing row.
                before = len(rows)
                for future in sorted(pending, key=lambda item: pending[item]):
                    if future.cancelled():
                        continue
                    try:
                        rows.append(future.result())
                    except Exception:
                        continue  # Shared stop event interrupted this trial.
                if progress is not None and len(rows) != before:
                    progress(len(rows), c['trials'])
    rows.sort(key=lambda row: row['index'])
    return dict(version=__version__, created_at=datetime.now().astimezone().isoformat(),
                project=p, config=c, model=MODEL_DESCRIPTION, trials=rows,
                summary=summarize_trials(rows, c), requested=c['trials'], completed=len(rows),
                cancelled=bool(cancelled()), elapsed_s=perf_counter()-started, workers=workers)
