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


MODEL_DESCRIPTION = ('共享 ENU 三维平动与箭轴姿态内核。默认 B 档，A 档落点不可靠。'
                     '模型包括风廓线、固定种子的 OU 阵风和渐进双伞回收，不含地形、滚转、科氏力或多级。'
                     '分别统计全部数值落点、适用范围内的落点和其中的低风险子集。'
                     '样本内覆盖率不能替代独立预测检验或实际安全评估。')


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
                parameters=[],attitude_mode='B',damping_uncertainty=False,compare_models=False,auto_stop=True,convergence_window=500,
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
    'density_factor':(0.,2.), 'rail_east_error_deg':(-5.,5.), 'rail_north_error_deg':(-5.,5.),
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
    if name=='zero':
        means.update(density_factor=1.,rail_east_error_deg=0.,rail_north_error_deg=0.,gust_fraction=0.)
        sigmas={k:0. for k in means}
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

    if not isinstance(result['compare_models'],bool):
        raise ProjectError('逐次比较模型必须为布尔值')
    if result['compare_models'] and result['attitude_mode']!='B':
        raise ProjectError('逐次比较模型需要 B 档')
    if not isinstance(result['damping_uncertainty'],bool):
        raise ProjectError('阻尼模型抽样必须为布尔值')
    if result['damping_uncertainty'] and result['attitude_mode']!='B':
        raise ProjectError('气动阻尼抽样需要 B 档')

    def number(key, label, lower, upper, integer=False, upper_open=False):
        value = result[key]
        if not _finite_number(value) or (integer and int(value) != value):
            raise ProjectError(label + '：需要' + ('整数' if integer else '有限数值'))
        if value < lower or (value >= upper if upper_open else value > upper):
            raise ProjectError(f'{label}：范围为 {lower} 至 ' + ('小于 ' if upper_open else '') + str(upper))
        result[key] = int(value) if integer else float(value)

    number('trials', '仿真次数', 1, 50000, True)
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


def merged_parameters(config, project=None):
    """Resolve basic distributions and sparse overrides without modifying either."""
    c=validate_config(config)
    table={}
    def add(name,mean,sigma=0.,distribution='normal',limits=None):
        lo,hi=limits if limits is not None else PARAMETER_LIMITS[name]
        table[name]=dict(name=name,mean=mean,sigma=sigma,distribution=distribution,lower=lo,upper=hi)
    add('wind_speed_m_s',c['wind_speed_mean_m_s'],c['wind_speed_std_m_s'],limits=PARAMETER_LIMITS['wind_speed_m_s'])
    add('wind_direction_deg',c['wind_direction_mean_deg'],c['wind_direction_std_deg'])
    add('rail_tilt_deg',c['rail_tilt_deg'])
    add('rail_azimuth_deg',c['rail_azimuth_deg'])
    for axis in ('east','north'):
        add('rail_'+axis+'_error_deg',0.,c['rail_error_deg']/math.sqrt(3),'uniform')
    for name in ('mass','density','thrust'):
        add(name+'_factor',1.,c[name+'_error_pct']/100/math.sqrt(3),'uniform',limits=PARAMETER_LIMITS[name+'_factor'])
    add('cd_factor',1.,c['cd_std_fraction'],limits=PARAMETER_LIMITS['cd_factor'])
    if project is not None:
        for spec in parameter_preset(project):
            if spec['name'] not in table:
                table[spec['name']]={**spec,'sigma':0.}
    for override in c['parameters']:
        table[override['name']]=override.copy()
    return list(table.values())


def draw_parameter(spec,rng,n):
    """Shared bounded draws for forward dispersion and inverse uncertainty."""
    import numpy as np
    from scipy.special import ndtr,ndtri
    mean,sigma=spec['mean'],spec['sigma']
    low,high=spec['lower'],spec['upper']
    if not sigma:return np.full(n,mean,dtype=float)
    if spec['distribution']=='uniform':
        spread=math.sqrt(3)*sigma
        a,b=mean-spread,mean+spread
        return rng.uniform(max(a,low) if low is not None else a,min(b,high) if high is not None else b,n)
    a=ndtr((low-mean)/sigma) if low is not None else 0.
    b=ndtr((high-mean)/sigma) if high is not None else 1.
    return mean+sigma*ndtri(np.clip(rng.uniform(a,b,n),np.nextafter(0.,1.),np.nextafter(1.,0.)))


def sample_inputs(config):
    return list(iter_sample_inputs(config))


def iter_sample_inputs(config):
    import hashlib
    import numpy as np
    c=validate_config(config)
    n=c['trials']
    def stream(key):
        tag=int.from_bytes(hashlib.sha256(key.encode()).digest()[:8],'big')
        return np.random.default_rng(np.random.SeedSequence([c['seed'],tag]))
    specs=merged_parameters(c)
    streams={s['name']:stream(s['name']) for s in specs}
    gust_rng, law_rng = stream('gust_seed'), stream('aero_damping')
    for offset in range(0,n,256):
        count=min(256,n-offset)
        columns={s['name']:draw_parameter(s,streams[s['name']],count) for s in specs}
        gust=gust_rng.integers(0,2**32,count,dtype=np.uint32)
        laws=law_rng.integers(0,2,count) if c['damping_uncertainty'] else None
        yield from _sample_rows(columns, gust, laws)


def _sample_rows(columns, gust, laws):
    for i in range(len(gust)):
        row={key:float(col[i]) for key,col in columns.items()}
        row['wind_direction_deg']%=360.
        direction=math.radians(row['wind_direction_deg'])
        speed=row['wind_speed_m_s']
        row.update(wind_east_m_s=-speed*math.sin(direction),wind_north_m_s=-speed*math.cos(direction))
        tilt=math.tan(math.radians(row['rail_tilt_deg']))
        az=math.radians(row['rail_azimuth_deg'])
        for axis,base in [('east',tilt*math.sin(az)),('north',tilt*math.cos(az))]:
            error=math.tan(math.radians(row['rail_'+axis+'_error_deg']))
            row['tilt_'+axis+'_deg']=math.degrees(math.atan(base+error))
        if 'gust_fraction' in row:row['gust_sigma_m_s']=speed*row['gust_fraction']
        row['gust_seed']=int(gust[i])
        if laws is not None:
            row['aero_damping']=('linear','reference')[laws[i]]
        yield row


def convergence_window(history,config):
    from bisect import bisect_right
    if not history:return []
    boundary=history[-1]['trials']-config['convergence_window']
    start=bisect_right(history,boundary,key=lambda r:r['trials'])-1
    return history[start:] if start>=0 else []


def convergence_reached(history,config):
    recent=convergence_window(history,config)
    if len(recent)<2 or recent[-1]['valid']<config['convergence_min_trials']:return False
    tol=config['convergence_tolerance']
    for key in ('area_m2','all_area_m2','valid_fraction'):
        values=[r[key] for r in recent]
        if any(v is None or not math.isfinite(v) for v in values):return False
        scale=1. if key=='valid_fraction' else max(max(values),1e-12)
        if max(values)-min(values)>=tol*scale:return False
    return True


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


class _StreamRows:
    """Keep only counters. The caller owns the stream and handles disk errors."""
    def __init__(self,sink):
        self.sink=sink
        self.count=self.errors=self.landed=0

    def __len__(self):
        return self.count

    def append(self,row):
        self.sink(row)
        self.count+=1
        self.errors+=int(bool(row.get('error')))
        self.landed+=int(row['status']=='landed')

    def extend(self,rows):
        for row in rows:
            self.append(row)


def run_dispersion(project, config=None, cancel=None, progress=None, models_factory=None, *, trial_sink=None):
    """Run on a coordinator thread or from CLI; the callback never runs in Tk.

    Completed rows and source settings are snapshots. Each worker receives a
    precomputed deterministic motor once and integrates independent full flights.
    """
    from .dispersion_stats import summarize_trials

    started = perf_counter()
    validate_project(project)
    p = copy.deepcopy(without_source_fields(project))
    c = project_config(p,config)
    if trial_sink is None and c['trials']>20000:
        raise ProjectError('超过 20000 次请使用命令行 --trials-jsonl 流式导出')
    if trial_sink is not None and c['auto_stop']:
        raise ProjectError('逐行导出需要固定次数，请关闭自动停止')
    p['attitude']['mode']=c['attitude_mode']
    if c['compare_models'] and p['attitude']['physics']=='legacy16':
        raise ProjectError('模型敏感度比较只适用于标准和兼容模式')
    if c['damping_uncertainty'] and p['attitude']['physics']=='legacy16':
        raise ProjectError('1.6 模型保留原始阻尼，不支持模型混合')
    p['montecarlo']=copy.deepcopy(c)
    validate_project(p)
    workers = min(c['trials'], c['workers'] or min(4, max(1, (os.cpu_count() or 2)-1)))
    rows = [] if trial_sink is None else _StreamRows(trial_sink)
    buffer={};convergence=[];converged=False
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
            environments = iter_sample_inputs(c)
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
                        future = pool.submit(_run_trial, next_index+1, next(environments))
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
                            recent=convergence_window(convergence,c)
                            convergence[-1]['actual_window']=len(rows)-recent[0]['trials'] if recent else None
                            converged=convergence_reached(convergence,c)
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
                remaining = list(buffer.values())
                for future in sorted(pending, key=lambda item: pending[item]):
                    if future.cancelled():
                        continue
                    try:
                        remaining.append(future.result())
                    except Exception:
                        continue  # Shared stop event interrupted this trial.
                rows.extend(sorted(remaining, key=lambda r:r['index']))
                if progress is not None and len(rows) != before:
                    progress(len(rows), c['trials'])
    if trial_sink is not None:
        summary=dict(requested=c['trials'],completed=len(rows),landed=rows.landed,
                     errors=rows.errors,seed=c['seed'],streamed=True)
        return dict(version=__version__,project=p,config=c,summary=summary,requested=c['trials'],
                    completed=len(rows),cancelled=bool(cancelled()),workers=workers,
                    stop_reason='cancelled' if cancelled() else 'maximum_trials',elapsed_s=perf_counter()-started)
    rows.sort(key=lambda row: row['index'])
    return dict(version=__version__, created_at=datetime.now().astimezone().isoformat(),
                project=p, config=c, model=MODEL_DESCRIPTION, trials=rows,
                summary=summarize_trials(rows, c), requested=c['trials'], completed=len(rows),
                cancelled=bool(cancelled()),converged=bool(converged),convergence=convergence,
                stop_reason='cancelled' if cancelled() else 'ellipse_converged' if converged else 'maximum_trials',
                elapsed_s=perf_counter()-started, workers=workers)
