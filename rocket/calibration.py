"""Fit one global k: Cd_effective = k * Cd_model(Mach, Reynolds)."""
import copy
import hashlib
import json
import math

import numpy as np
from scipy.optimize import brentq, minimize_scalar

from .measurements import align_altimeter
from .project import ProjectError, validate_project, without_source_fields
from .aerodynamics import MODEL_VERSIONS


def project_signature(project):
    def stable(value):
        if isinstance(value, dict):
            return {key: stable(item) for key, item in value.items()
                    if key not in ('flight_calibration','montecarlo','drag_scale_std','site_rules','ork_import')}
        if isinstance(value, list):
            return [stable(item) for item in value]
        if isinstance(value, (float, int)) and not isinstance(value, bool):
            return format(value, '.8g')
        return value
    text = json.dumps(stable(without_source_fields(project)), sort_keys=True, ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def comparison_metrics(flight, record):
    measured = record['samples']
    samples = flight['samples']
    simulated_apogee_time = next(e['time_s'] for e in flight['events'] if e['event'] == 'apogee')
    ascent_end = min(simulated_apogee_time, record['measured_apogee_time_s'])
    paired = [row for row in measured if 0 <= row['time_s'] <= ascent_end]
    if 'observed_heights_m' in flight:
        prediction=flight['observed_heights_m'][:len(paired)]
    else:
        # Older serialized results do not retain the integrator interpolants.
        from scipy.interpolate import CubicHermiteSpline
        unique={s['time_s']:s for s in samples}
        spline=CubicHermiteSpline(list(unique),[s['altitude_m'] for s in unique.values()],
                                   [s['velocity_m_s'] for s in unique.values()])
        prediction=spline([row['time_s'] for row in paired])
    residuals=[float(h)-row['altitude_m'] for h,row in zip(prediction,paired,strict=True)]
    return {'measured_apogee_m': record['measured_apogee_m'],
            'simulated_apogee_m': flight['summary']['apogee_m'],
            'apogee_difference_m': flight['summary']['apogee_m']-record['measured_apogee_m'],
            'apogee_time_difference_s': simulated_apogee_time-record['measured_apogee_time_s'],
            'ascent_rmse_m': math.sqrt(sum(value*value for value in residuals)/len(residuals)) if residuals else None,
            'ascent_comparison_points': len(paired)}


def attach_saved_calibration(result):
    saved = result['project'].get('flight_calibration')
    if not isinstance(saved, dict):
        return
    expected_model=MODEL_VERSIONS.get(result['project']['body'].get('drag_model','constant'))
    if saved.get('project_signature') != project_signature(result['project']) or saved.get('drag_model_version') != expected_model:
        result['warnings'].append('项目参数或阻力模型已改变，之前的 k 标定需重新验证；保留的原始数据可用于重新标定。')
        return
    try:
        result['calibration'] = {**saved, 'metrics': comparison_metrics(result['flight'], saved['record'])}
    except (KeyError, TypeError, ValueError, StopIteration) as exc:
        raise ProjectError('保存的实飞标定记录不完整，请重新导入高度计记录') from exc


def fit_drag_scale(project, record, k_bounds=(.05, 5.), launch_time_s=None,
                   altitude_offset_m=None, cancel=None, progress=None, method='apogee',
                   filter_window=5, powered_weight=1., coast_weight=4.,
                   resolution_m=None, uncertainty_seed=20261213, draws=2048):
    from .cancellable import integrate_flight
    from .uncertainty import estimate_noise,local_apogee,inverse_uncertainty
    from .dispersion import merged_parameters,parameter_preset
    from .motor import build_motor
    from .pipeline import run_project

    validate_project(project)
    try:
        lower, upper = (float(value) for value in k_bounds)
    except (ValueError, TypeError) as exc:
        raise ProjectError('k 上下限须为数值') from exc
    if not all(math.isfinite(value) for value in (lower, upper)) or not 0 < lower < upper <= 100:
        raise ProjectError('k 搜索范围须满足 0<下限<上限≤100')
    if method not in ('apogee','curve'):
        raise ProjectError('标定方法须为 apogee 或 curve')
    if not all(isinstance(w,(float,int)) and not isinstance(w,bool) and math.isfinite(w) and w > 0
               for w in (powered_weight,coast_weight)):
        raise ProjectError('动力段与滑行段权重必须为有限正数')
    aligned = align_altimeter(record, launch_time_s, altitude_offset_m, filter_window)
    p = copy.deepcopy(without_source_fields(project))
    p.pop('flight_calibration', None)
    motor = build_motor(p, cancel)
    if type(draws) is not int or not 100<=draws<=100000:
        raise ProjectError('标定抽样次数范围为 100 至 100000')
    rng=np.random.default_rng(uncertainty_seed)
    t=np.array([row['time_s'] for row in aligned['samples']])
    h=np.array([row['raw_altitude_m'] for row in aligned['samples']])
    resolution=record.get('resolution_m',0.) if resolution_m is None else resolution_m
    noise=estimate_noise(t,h,resolution)
    height_noise=noise['sigma_m']
    at,target,height_errors,peak_errors=local_apogee(t,h,aligned['measured_apogee_time_s'],height_noise,rng,draws)
    aligned.update(measured_apogee_m=target,measured_apogee_time_s=at)
    points=[row for row in aligned['samples'] if 0<=row['time_s']<=at]
    times=np.array([row['time_s'] for row in points])
    weights=np.ones(1)
    evaluations = 0
    def evaluate(k, full=False, environment=None):
        nonlocal evaluations
        if cancel is not None and cancel.is_set():
            raise ProjectError('标定已取消')
        p['body']['drag_scale'] = float(k)
        flight = integrate_flight(p,motor,cancel=cancel,environment=dict(environment or {},skip_risk=True),retain_samples=False,
                                  ascent_only=not full,observation_times=times if full else None)
        if not any(e['event']=='apogee' for e in flight['events']) or flight['status'] in ('no_liftoff','no_rail_exit','model_limit'):
            raise ProjectError('标定工况未正常离轨并到达最高点，请检查推力、质量和最大仿真时间')
        evaluations += 1
        if progress:
            progress(evaluations, float(k), flight['summary']['apogee_m'])
        return flight if full else flight['summary']['apogee_m']-target
    low_error, high_error = evaluate(lower), evaluate(upper)
    if abs(low_error-high_error) < max(.05, target*1e-5):
        raise ProjectError('该工况的最高点对 k 不敏感，无法可靠识别阻力倍率')
    if low_error <= high_error:
        raise ProjectError('最高点未随 k 单调下降，请检查阻力模型与项目参数')
    if low_error*high_error > 0:
        raise ProjectError(f'实测最高点 {target:.3f} m 不在当前 k 范围可达区间 '
                           f'[{target+min(low_error, high_error):.3f}, {target+max(low_error, high_error):.3f}] m；'
                           '请核对基准、推力、质量或调整 k 搜索范围')
    fitted = brentq(evaluate, lower, upper, xtol=1e-7, rtol=1e-9, maxiter=60)
    if method=='apogee':
        # Estimate deterministic vertex bias, especially across a deployment.
        from .uncertainty import peak_bias
        p['body']['drag_scale']=float(fitted)
        pilot=integrate_flight(p,motor,cancel=cancel,environment={'skip_risk':True},
                               retain_samples=False,observation_times=t)
        s=pilot['summary']
        if t[-1]>s['apogee_time_s']+.25:
            bias=peak_bias(t,pilot['observed_heights_m'],s['apogee_m'],s['apogee_time_s'],height_noise)
            aligned.update(parabolic_peak_m=target,peak_operator_bias_m=bias)
            target-=bias
            aligned['measured_apogee_m']=target
            if abs(bias)>1e-8:
                fitted=brentq(evaluate,lower,upper,xtol=1e-7,rtol=1e-9,maxiter=60)
    apex_k = fitted
    if method == 'curve':
        observed=np.array([row['altitude_m'] for row in points])
        coast=times > motor.burnout_time
        if np.count_nonzero(coast) < 3:
            raise ProjectError('曲线标定至少需要 3 个燃尽后、最高点前的滑行样本')
        weights=np.gradient(times)*np.where(coast,coast_weight,powered_weight)
        weights/=np.sum(weights)
        def objective(k):
            flight=evaluate(k,full=True)
            predicted=np.array(flight['observed_heights_m'])
            return float(np.sum(weights*(predicted-observed)**2))
        optimum=minimize_scalar(objective,bounds=(lower,upper),method='bounded',options={'xatol':1e-6,'maxiter':60})
        if not optimum.success or min(optimum.x-lower,upper-optimum.x) < (upper-lower)*1e-5:
            raise ProjectError('曲线拟合未收敛或落在 k 边界，请核对对齐、推力与质量')
        fitted=float(optimum.x)
    delta=min(max(fitted*1e-3,1e-5),(upper-lower)*.01)
    left=max(lower,fitted-delta);right=min(upper,fitted+delta)
    def response(k,env):
        if method=='apogee':return np.array([evaluate(k,environment=env)+target])
        return np.asarray(evaluate(k,full=True,environment=env)['observed_heights_m'])
    params={s['name']:s for s in merged_parameters(p.get('montecarlo') or {})
            if s['name'] in ('mass_factor','thrust_factor','cg_shift_m')}
    params.setdefault('cg_shift_m',next(s for s in parameter_preset(p) if s['name']=='cg_shift_m'))
    ground_std=height_noise*math.sqrt(math.pi/(2*max(1,np.count_nonzero(t<0)))) if altitude_offset_m is None else 0.
    uncertainty=inverse_uncertainty(fitted,response,left,right,height_noise,(height_errors,peak_errors),
                                    weights,rng,draws,list(params.values()),filter_window,ground_std)
    p['body']['drag_scale'] = float(f'{fitted:.10g}')
    # Conditional uncertainty avoids re-sampling mass, thrust and CG twice.
    p['body']['drag_scale_std']=uncertainty['k_std_noise_only']
    saved = {'method': method, 'fitted_k': p['body']['drag_scale'], 'apogee_brent_k': float(apex_k),
             **uncertainty,'height_noise_mad_m':height_noise,'noise_estimate':noise,
             'uncertainty_parameters':params,'uncertainty_seed':uncertainty_seed,'draws':draws,
             'uncertainty_notice':'局部二次响应蒙特卡洛，忽略输入交互项、风和系统误差。时间对齐固定。曲线法固定拟合窗口，不以峰高为观测量。散布单独抽样质量、推力和重心，k 只传入测量条件标准差。',
             'k_bounds': [lower, upper], 'evaluations': evaluations, 'record': aligned,
             'raw_record': copy.deepcopy(record), 'powered_weight': powered_weight,'coast_weight': coast_weight,
             'drag_model': p['body']['drag_model'], 'drag_model_version': MODEL_VERSIONS[p['body']['drag_model']],
             'project_signature': project_signature(p),
             'notice': '只拟合全局倍率 k，Cd有效=k×Cd模型；最高点吻合是拟合目标，不是独立精度验证。'
                       '质量、推力及对齐误差也可能被 k 吸收。请使用起飞前称重和实测推力，并用其他飞行验证。'}
    result = run_project(p, cancel,observation_times=times)
    from .launch_rules import calibration_envelope
    saved['flight_envelope']=calibration_envelope(result['flight']['summary'])
    result['project']['flight_calibration']=copy.deepcopy(saved)
    attach_saved_calibration(result)
    error = abs(result['flight']['summary']['apogee_m']-target)
    if method == 'apogee' and error > max(.05, target*.0005):
        raise ProjectError('标定后完整仿真的最高点残差超限，请检查求解精度或回收设置')
    return result


def validate_transfer(project, record, launch_time_s=None, altitude_offset_m=None, filter_window=5):
    """Predict a held-out flight with the supplied k; this function never fits it."""
    from .pipeline import run_project
    training=project.get('flight_calibration',{}).get('raw_record',{})
    if training.get('source_sha256') and training['source_sha256']==record.get('source_sha256'):
        raise ProjectError('验证记录与标定记录相同，不能作为留出验证')
    p=copy.deepcopy(project)
    p.pop('flight_calibration',None)
    aligned=align_altimeter(record,launch_time_s,altitude_offset_m,filter_window)
    result=run_project(p,observation_times=[r['time_s'] for r in aligned['samples']
                                            if 0<=r['time_s']<=aligned['measured_apogee_time_s']])
    return {'fitted':False,'k':p['body'].get('drag_scale',1.),
            'source_name':aligned['source_name'],'source_sha256':aligned['source_sha256'],
            'metrics':comparison_metrics(result['flight'],aligned)}


def leave_one_out(flights,k_bounds=(.05,5.),filter_window=5):
    """Fit shared k using only N−1 flights, then predict the untouched flight.

Each item has its own project and record, and optional launch_time_s and
altitude_offset_m. With two flights this is A->B and B->A. Larger training
sets minimize the mean squared relative apogee residual across their projects.
"""
    from .motor import build_motor
    from .cancellable import integrate_flight
    if len(flights)<2:
        raise ProjectError('留一验证至少需要两次独立飞行')
    hashes=[f['record']['source_sha256'] for f in flights]
    if len(set(hashes))!=len(hashes):
        raise ProjectError('留一验证不能包含相同的原始记录')
    prepared=[]
    for flight in flights:
        validate_project(flight['project'])
        p=copy.deepcopy(without_source_fields(flight['project']));p.pop('flight_calibration',None)
        options={key:flight.get(key) for key in ('launch_time_s','altitude_offset_m')}
        aligned=align_altimeter(flight['record'],filter_window=filter_window,**options)
        prepared.append((p,build_motor(p),aligned,options))
    lower,upper=map(float,k_bounds)
    if not 0<lower<upper<=100 or not all(math.isfinite(x) for x in (lower,upper)):
        raise ProjectError('k 搜索范围须满足 0<下限<上限≤100')
    rows=[]
    for heldout in range(len(flights)):
        training=[i for i in range(len(flights)) if i!=heldout]
        if len(training)==1:
            index=training[0]
            result=fit_drag_scale(prepared[index][0],flights[index]['record'],k_bounds=k_bounds,
                                  filter_window=filter_window,**prepared[index][3])
            fitted=result['calibration']['fitted_k']
        else:
            def objective(k):
                errors=[]
                for index in training:
                    p,motor,record,_=prepared[index]
                    p['body']['drag_scale']=float(k)
                    flight=integrate_flight(p,motor,retain_samples=False,ascent_only=True)
                    if flight['status']!='apogee':
                        raise ProjectError('训练飞行未正常达到最高点')
                    errors.append((flight['summary']['apogee_m']/record['measured_apogee_m']-1)**2)
                return sum(errors)/len(errors)
            optimum=minimize_scalar(objective,bounds=(lower,upper),method='bounded',options={'xatol':1e-6})
            if not optimum.success or min(optimum.x-lower,upper-optimum.x)<(upper-lower)*1e-5:
                raise ProjectError('留一训练未收敛或达到边界')
            fitted=float(optimum.x)
        test_project=copy.deepcopy(prepared[heldout][0]);test_project['body']['drag_scale']=fitted
        prediction=validate_transfer(test_project,flights[heldout]['record'],filter_window=filter_window,**prepared[heldout][3])
        rows.append({'held_out':flights[heldout]['record']['source_name'],'held_out_sha256':hashes[heldout],
                     'training_sha256':[hashes[i] for i in training],**prediction})
    return rows
