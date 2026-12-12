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


MODEL_DESCRIPTION = ('共享 ENU 三维平动与箭轴姿态内核：风廓线、固定种子的 OU 阵风和渐进双伞回收；'
                     '有风扫描的 A/B 落点差超过5%，默认 B 档；不含地形、滚转、科氏力或多级。分别显示有效样本与全部数值落点的95%椭圆及全部数值落点范围；'
                     '样本覆盖不是均值置信区间，也不是实际安全区保证。')


def _finite_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def default_config():
    return dict(trials=2000, seed=12345, workers=0,
                wind_speed_mean_m_s=3., wind_speed_std_m_s=1.,
                wind_direction_mean_deg=0., wind_direction_std_deg=10.,
                thrust_error_pct=3., mass_error_pct=2., density_error_pct=3.,cd_std_fraction=0.,
                rail_tilt_deg=0., rail_azimuth_deg=0., rail_error_deg=.5,
                latitude_deg=None, longitude_deg=None, risk_zones=[],
                parameters=[],attitude_mode='B',auto_stop=True,convergence_window=500,
                convergence_min_trials=1000,convergence_tolerance=.02,convergence_check_every=50)


def project_config(project,config=None):
    from .wind import reference_wind
    east,north=reference_wind(project['wind'])
    base=default_config()
    base.update(wind_speed_mean_m_s=math.hypot(east,north),
        wind_direction_mean_deg=math.degrees(math.atan2(-east,-north))%360 if east or north else 0.,
        rail_tilt_deg=project['launch']['rail_tilt_deg'],rail_azimuth_deg=project['launch']['rail_azimuth_deg'])
    if project['body'].get('drag_scale_std') is not None:
        base['cd_std_fraction']=project['body']['drag_scale_std']/project['body']['drag_scale']
    base.update(copy.deepcopy(config if config is not None else project.get('montecarlo') or {}))
    return validate_config(base)


PARAMETER_LIMITS = {
    'wind_speed_m_s':(0.,100.),'wind_direction_deg':(None,None),'wind_shear_exponent':(0.,1.),
    'gust_fraction':(0.,2.),'temperature_offset_k':(-60.,60.),'rail_tilt_deg':(0.,20.),
    'rail_azimuth_deg':(None,None),'thrust_factor':(.01,5.),'mass_factor':(.01,5.),
    'cg_shift_m':(-1.,1.),'cd_factor':(.001,100.),'deployment_delay_offset_s':(-60.,60.),
    'parachute_factor':(.001,10.),'thrust_tilt_east_deg':(-10.,10.),'thrust_tilt_north_deg':(-10.,10.)}


def parameter_preset(project, name='standard'):
    """Editable SI units; sigma is standard deviation for both distributions."""
    wind,launch=project['wind'],project['launch']
    from .wind import reference_wind
    east,north=reference_wind(wind)
    means=dict(wind_speed_m_s=wind['speed_m_s'],wind_direction_deg=wind['direction_deg'],
        wind_shear_exponent=wind['shear_exponent'],gust_fraction=wind['gust_fraction'] if wind['gust_enabled'] else 0.,
        temperature_offset_k=0.,rail_tilt_deg=launch['rail_tilt_deg'],rail_azimuth_deg=launch['rail_azimuth_deg'],
        thrust_factor=1.,mass_factor=1.,cg_shift_m=0.,cd_factor=1.,deployment_delay_offset_s=0.,
        parachute_factor=1.,thrust_tilt_east_deg=0.,thrust_tilt_north_deg=0.)
    sigmas=dict(wind_speed_m_s=.5,wind_direction_deg=10.,wind_shear_exponent=.02,gust_fraction=.03,
        temperature_offset_k=2.,rail_tilt_deg=.3,rail_azimuth_deg=2.,thrust_factor=.03,mass_factor=.02,
        cg_shift_m=.002,cd_factor=.05,deployment_delay_offset_s=.1,parachute_factor=.05,
        thrust_tilt_east_deg=.1,thrust_tilt_north_deg=.1)
    means.update(wind_speed_m_s=math.hypot(east,north),wind_direction_deg=math.degrees(math.atan2(-east,-north))%360 if east or north else 0.)
    if not wind['gust_enabled']:sigmas['gust_fraction']=0.
    if name=='measured':sigmas.update(thrust_factor=.01,mass_factor=.005,cg_shift_m=.001)
    if project['body'].get('drag_scale_std') is not None:
        sigmas['cd_factor']=project['body']['drag_scale_std']/project['body']['drag_scale']
    if name=='zero':sigmas={k:0. for k in means};means['gust_fraction']=0.
    return [dict(name=key,distribution='normal',mean=value,sigma=sigmas[key],
                 lower=PARAMETER_LIMITS[key][0],upper=PARAMETER_LIMITS[key][1]) for key,value in means.items()]


def validate_config(config=None):
    if config is not None and not isinstance(config, dict):
        raise ProjectError('散布设置：需要 JSON 参数对象')
    result = default_config()
    unknown = set(config or {}) - set(result)
    if unknown:
        raise ProjectError('散布设置：未知字段 ' + ', '.join(sorted(map(str, unknown))))
    result.update(copy.deepcopy(config or {}))
    if result['attitude_mode'] not in ('A','B','fixed') or not isinstance(result['auto_stop'],bool):
        raise ProjectError('散布姿态或自动停止设置无效')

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
    number('convergence_window','收敛观察窗口',50,10000,True)
    number('convergence_min_trials','最少收敛样本',100,20000,True)
    number('convergence_check_every','收敛检查间隔',10,1000,True)
    number('convergence_tolerance','椭圆面积相对变化',.001,.2)
    params=result['parameters']
    if not isinstance(params,list) or len(params)>len(PARAMETER_LIMITS):raise ProjectError('不确定性参数表格式无效')
    seen=set()
    for row in params:
        if not isinstance(row,dict) or set(row)!={'name','distribution','mean','sigma','lower','upper'}:
            raise ProjectError('参数表需要名称、分布、均值、标准差、下界、上界')
        key=row['name']
        if key not in PARAMETER_LIMITS or key in seen:raise ProjectError('参数表包含未知或重复参数：'+str(key))
        seen.add(key)
        if row['distribution'] not in ('normal','uniform'):raise ProjectError('参数分布须为 normal 或 uniform')
        if not _finite_number(row['mean']) or not _finite_number(row['sigma']) or row['sigma']<0:raise ProjectError('参数均值和标准差须为有限数，标准差不能为负')
        low,high=PARAMETER_LIMITS[key]
        for bound,limit,compare in [('lower',low,lambda a,b:a<b),('upper',high,lambda a,b:a>b)]:
            v=row[bound]
            if v is not None and (not _finite_number(v) or limit is not None and compare(v,limit)):
                raise ProjectError('参数边界超出物理范围：'+key)
            if limit is not None and v is None:raise ProjectError('有物理范围的参数须填写边界：'+key)
        if row['lower'] is not None and row['mean']<row['lower'] or row['upper'] is not None and row['mean']>row['upper']:
            raise ProjectError('参数均值须位于边界内：'+key)
        if row['lower'] is not None and row['upper'] is not None and row['lower']>=row['upper']:
            raise ProjectError('参数上下界颠倒：'+key)
    number('wind_speed_mean_m_s', '平均风速', 0, 100)
    number('wind_speed_std_m_s', '风速标准差', 0, 100)
    number('wind_direction_mean_deg', '风的来向', 0, 360)
    number('wind_direction_std_deg', '风向标准差', 0, 180)
    number('cd_std_fraction','k 相对标准差',0,10)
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
        sample_sequence,gust_sequence=sequence.spawn(2)
        rng = np.random.default_rng(sample_sequence)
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
        if c['parameters']:
            row.update(thrust_factor=1.,mass_factor=1.,density_factor=1.)
            defaults=dict(wind_speed_m_s=c['wind_speed_mean_m_s'],wind_direction_deg=c['wind_direction_mean_deg'],
                rail_tilt_deg=c['rail_tilt_deg'],rail_azimuth_deg=c['rail_azimuth_deg'])
            for parameter in c['parameters']:
                mean,sigma=parameter['mean'],parameter['sigma']
                value=mean
                if sigma:
                    from scipy.stats import truncnorm
                    if parameter['distribution']=='normal':
                        low=(parameter['lower']-mean)/sigma if parameter['lower'] is not None else -np.inf
                        high=(parameter['upper']-mean)/sigma if parameter['upper'] is not None else np.inf
                        value=float(truncnorm.rvs(low,high,loc=mean,scale=sigma,random_state=rng))
                    else:
                        low,high=mean-math.sqrt(3)*sigma,mean+math.sqrt(3)*sigma
                        if parameter['lower'] is not None:low=max(low,parameter['lower'])
                        if parameter['upper'] is not None:high=min(high,parameter['upper'])
                        value=float(rng.uniform(low,high))
                defaults[parameter['name']]=value
            row.update(defaults)
            direction=math.radians(defaults['wind_direction_deg']%360)
            speed=defaults['wind_speed_m_s']
            row.update(wind_east_m_s=-speed*math.sin(direction),wind_north_m_s=-speed*math.cos(direction))
            tilt=math.tan(math.radians(defaults['rail_tilt_deg']));az=math.radians(defaults['rail_azimuth_deg']%360)
            row.update(tilt_east_deg=math.degrees(math.atan(tilt*math.sin(az))),tilt_north_deg=math.degrees(math.atan(tilt*math.cos(az))))
            if 'gust_fraction' in defaults:row['gust_sigma_m_s']=speed*defaults.pop('gust_fraction')
        row['gust_seed']=int(gust_sequence.generate_state(1)[0])
        if not c['parameters']:
            row['cd_factor']=1.
            if c['cd_std_fraction']:
                from scipy.stats import truncnorm
                row['cd_factor']=float(truncnorm.rvs(-.999/c['cd_std_fraction'],math.inf,
                    loc=1.,scale=c['cd_std_fraction'],random_state=rng))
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
        assessment=flight['assessment']
        return dict(index=index, inputs=environment, valid=bool(flight['status'] == 'landed'
                    and assessment['model_valid']),error=None,model_flags=assessment['model_flags'],
                    launch_flags=assessment['launch_flags'],scope_flags=assessment['scope_flags'],error_flags=assessment['error_flags'],assessment=assessment,
                    **{key:value for key,value in flight.items() if key not in ('assessment','status','warnings','valid_subsonic','statically_stable')},
                    status=flight['status'],warnings=flight['warnings'])
    except Exception as error:
        if _worker_cancel.is_set():
            raise ProjectError('计算已取消') from error
        from .launch_rules import METRICS
        row = dict(index=index, inputs=environment, valid=False, status='failed',
                    east_m=None, north_m=None, apogee_m=None, deployment_altitude_m=None,
                    flight_time_s=None,max_mach=None,rail_exit_speed_m_s=None,landing_speed_m_s=None,
                    landing_energy_j=None,opening_load_estimate_n=None,main_deployment_altitude_m=None,
                    max_alpha_deg=None,max_rotation_step_period_fraction=None,error=str(error),warnings=[],model_flags=['calculation_failed'])
        for key in METRICS:
            row.setdefault(key, None)
        return row


def run_dispersion(project, config=None, cancel=None, progress=None, models_factory=None):
    """Run on a coordinator thread or from CLI; the callback never runs in Tk.

    Completed rows and source settings are snapshots. Each worker receives a
    precomputed deterministic motor once and integrates independent full flights.
    """
    from .dispersion_stats import summarize_trials

    started = perf_counter()
    validate_project(project)
    p = copy.deepcopy(without_source_fields(project))
    c = project_config(p,config)
    p['attitude']['mode']=c['attitude_mode']
    p['montecarlo']=copy.deepcopy(c)
    workers = min(c['trials'], c['workers'] or min(4, max(1, (os.cpu_count() or 2)-1)))
    rows = [];buffer={};convergence=[];converged=False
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
                while (next_index < c['trials'] or pending) and not converged:
                    if cancelled():
                        break
                    while next_index < c['trials'] and len(pending)+len(buffer) < workers * 2:
                        future = pool.submit(_run_trial, next_index+1, environments[next_index])
                        pending[future] = next_index
                        next_index += 1
                    done, _ = wait(pending, timeout=.05, return_when=FIRST_COMPLETED)
                    for future in sorted(done, key=lambda f: pending[f]):
                        if cancelled():
                            break
                        pending.pop(future)
                        result=future.result();buffer[result['index']]=result
                    while len(rows)+1 in buffer and not cancelled():
                        rows.append(buffer.pop(len(rows)+1))
                        if progress is not None:
                            progress(len(rows), c['trials'])
                        if c['auto_stop'] and len(rows)%c['convergence_check_every']==0:
                            from .dispersion_stats import ellipse_area
                            area,count=ellipse_area(rows)
                            all_area,all_count=ellipse_area(rows,all_landings=True)
                            convergence.append(dict(trials=len(rows),valid=count,area_m2=area,
                                all_area_m2=all_area,numerical_landings=all_count,valid_fraction=count/len(rows)))
                            recent=[point for point in convergence if point['trials']>=len(rows)-c['convergence_window']]
                            if (count>=c['convergence_min_trials'] and recent and recent[0]['trials']<=len(rows)-c['convergence_window']
                                and all(point['area_m2'] is not None and point['all_area_m2'] is not None for point in recent)):
                                areas=[point['area_m2'] for point in recent]
                                all_areas=[point['all_area_m2'] for point in recent]
                                fractions=[point['valid_fraction'] for point in recent]
                                converged=((max(areas)-min(areas))/max(max(areas),1e-12)<c['convergence_tolerance']
                                    and (max(all_areas)-min(all_areas))/max(max(all_areas),1e-12)<c['convergence_tolerance']
                                    and max(fractions)-min(fractions)<c['convergence_tolerance'])
                                if converged:break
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
                rows.extend(buffer.values())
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
                cancelled=bool(cancelled()),converged=bool(converged),convergence=convergence,
                stop_reason='cancelled' if cancelled() else 'ellipse_converged' if converged else 'maximum_trials',
                elapsed_s=perf_counter()-started, workers=workers)
