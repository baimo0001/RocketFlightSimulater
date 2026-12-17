"""Pair changes in model form. Results are advisory and never affect eligibility."""
import logging
import math

from .cancellable import integrate_flight

LOG = logging.getLogger(__name__)
PROFILES = {'standard':'linear', 'openrocket23':'reference'}
LABELS = {'profile':'标准与兼容模式', 'damping':'线性与参考气动阻尼'}
REASONS = {'disabled':'未启用逐次比较', 'unsupported':'仅支持内置标准或兼容 B 档',
           'incomplete':'没有完整的配对结果', 'pending':'正在比较模型',
           'failed':'比较未完成，保留原始结果'}
STATES = {'low':'未触发提示','high':'提示','unassessed':'未评估'}


def pair(a, b):
    """Use the first model as denominator and a Euclidean horizontal distance."""
    if any(f is None or f['status']!='landed' for f in (a,b)):
        return None
    h, other = (f['summary']['apogee_m'] for f in (a,b))
    u, v = (f['east_m'] for f in (a,b))
    x, y = (f['north_m'] for f in (a,b))
    if not all(z is not None and math.isfinite(z) for z in (h,other,u,v,x,y)) or min(h,other)<=0:
        return None
    dh = abs(other-h)
    d = math.hypot(v-u,y-x)
    radius = math.hypot(u,x)
    limit = max(5.,.10*radius)
    return dict(height_pct=100*dh/h, distance_m=d, limit_m=limit,
                distance_pct=100*d/radius if radius>=1.e-6 else None,
                reference_radius_m=radius, height_warning=dh>.05*h, position_warning=d>limit)


def applicable(p, f, custom=False):
    return (not custom and p['attitude']['mode']=='B' and p['attitude']['physics'] in PROFILES
            and not p['body'].get('crossflow_enabled') and f['status']=='landed')


def evaluate(p, motor, env, nominal, cancel=None):
    """Cache by both switches. A sampled damping override must not leak into the profile pair."""
    physics = p['attitude']['physics']
    native = PROFILES[physics]
    cache = {(physics,env.get('aero_damping',native)):nominal}
    common = dict(env,skip_risk=True)
    common.pop('aero_damping',None)

    def get(mode, law):
        if (mode,law) not in cache:
            values = dict(common)
            if law!=PROFILES[mode]:
                values['aero_damping']=law
            project = dict(p,attitude=dict(p['attitude'],physics=mode))
            try:
                alternate = integrate_flight(project,motor,values,cancel=cancel,retain_samples=False)
            except Exception:
                if cancel is not None and cancel.is_set():
                    raise
                LOG.exception('Additional model comparison failed')
                alternate = None
            cache[mode,law] = alternate
        return cache[mode,law]

    profiles = pair(get('standard','linear'),get('openrocket23','reference'))
    damping = pair(get(physics,'linear'),get(physics,'reference'))
    return dict(profile=profiles,damping=damping)


def annotate(flight, pairs=None, reason=None):
    """Replace archived score annotations only. Keep safety, scope and calibration independent."""
    a = flight['assessment']
    old = [rule for rule in a['rules'] if rule['id'].startswith('error_') and
           (rule['metric']=='error_assessment' or rule['category']=='error_warning')]
    omitted = {r['id'] for r in old}
    def keep(r):
        return r['id'] not in omitted and r['category']!='model_sensitivity'
    a['rules'] = [r for r in a['rules'] if keep(r)]
    a['scope_flags'] = [k for k in a['scope_flags'] if k not in omitted]
    flight['warnings'] = [s for s in flight['warnings'] if s not in {r['message'] for r in old}]
    from .launch_rules import display_notice
    a['profile_notice'] = display_notice(a['profile_notice'])
    pairs = pairs or {}
    flags = []
    for key, label in LABELS.items():
        data = pairs.get(key)
        if data is None:
            continue
        for k in ('height_pct','distance_m','limit_m'):
            a[key+'_'+k]=data[k]
        for metric, flag, value, limit, desc in (
                ('height','height_warning',data['height_pct'],5.,'最高点相对差 / %'),
                ('position','position_warning',data['distance_m'],data['limit_m'],'二维位置差 / m')):
            name = 'sensitivity_'+key+'_'+metric
            a['rules'].append(dict(id=name,category='model_sensitivity',metric=desc,
                value=value,threshold=limit,operator='>',severity='warning' if data[flag] else 'pass',
                message=label,exclusion_enabled=False))
            if data[flag]:
                flags.append(name)
    complete = all(pairs.get(k) is not None for k in LABELS)
    state = 'high' if flags else 'low' if complete else 'unassessed'
    info = dict(kind='model_sensitivity',version=1,state=state,pairs=pairs,
                reason=None if complete else (reason or 'incomplete'),outputs={})
    # Keep old field names readable by existing CSV/ellipse clients.
    a.update(model_sensitivity=state,risk=info,error_risk=state,error_flags=flags)
    return flight


def product_flight(project, motor, env, cancel, models, compare, **options):
    flight = integrate_flight(project,motor,dict(env,skip_risk=True),cancel=cancel,models=models,**options)
    if not applicable(project,flight,models is not None):
        return annotate(flight,reason='incomplete' if flight['status']!='landed' else 'unsupported')
    if not compare:
        return annotate(flight,reason='disabled')
    return annotate(flight,evaluate(project,motor,env,flight,cancel))


def summary_lines(assessment):
    info = assessment['risk']
    lines = ['模型敏感度 · '+STATES[info['state']]]
    if info.get('reason'):
        lines.append(REASONS[info['reason']])
    for k,label in LABELS.items():
        z = info['pairs'].get(k)
        if z:
            warning = '提示' if z['height_warning'] or z['position_warning'] else '未触发'
            base = '标准' if k=='profile' else '线性阻尼'
            radius = z.get('reference_radius_m')
            percent = (f"占{base}落点距发射点距离的 {100*z['distance_m']/radius:.3g}%"
                       if radius is not None and radius>=1.e-6 else "基准距离接近零，仅显示米数")
            lines.append(f"{label} · {warning} · 最高点差 {z['height_pct']:.3g}%（阈值 5%），"
                         f"二维位置差 {z['distance_m']:.3g} m（{percent}，阈值 {z['limit_m']:.3g} m）")
    return lines
