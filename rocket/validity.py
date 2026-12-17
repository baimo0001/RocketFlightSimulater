"""Shared, conservative model-domain and launch-condition screening.

These are diagnostic thresholds, not certified launch limits. See VALIDITY.md.
No threshold changes the equations or stops integration.
"""
import math

ALPHA_LIMIT_DEG = 10.
MACH_LIMIT = .8
MIN_RAIL_SPEED_M_S = 15.
MAX_WIND_SPEED_RATIO = .2
MIN_STATIC_MARGIN_CAL = 1.

FLAG_LABELS = {
    'rail_angle_exceeded': '离轨攻角超过10°',
    'small_angle_extrapolation': '自由飞行最大攻角超过10°',
    'subsonic_range_exceeded': '最大马赫数达到0.8',
    'nonpositive_static_margin': '静稳定裕度非正',
    'altitude_range_exceeded': '超出大气高度范围',
    'no_rail_exit': '没有离轨记录',
    'low_rail_speed': '离轨速度低于15 m/s',
    'high_wind_ratio': '离轨处风速/离轨速度大于0.2',
    'insufficient_static_margin': '最小静稳定裕度低于1 cal',
    'calculation_failed': '计算失败',
}
SCREENING_NOTE = ('筛查阈值：攻角≤10°、Mach<0.8；离轨速度≥15 m/s、离轨处风速比≤0.2、'
                  '静稳定裕度≥1 cal。阈值内不等于已验证或允许发射；有提示时需复核风况、有效导轨、实称质量和稳定性。')
METRICS = (
    ('rail_exit_speed_m_s', '离轨地速', 'm/s'),
    ('rail_exit_alpha_deg', '离轨攻角', '°'),
    ('max_alpha_deg', '自由飞行最大攻角（开伞前）', '°'),
    ('max_alpha_dynamic_pressure_pa', '最大攻角对应动压', 'Pa'),
    ('max_mach', '最大相对空气马赫数', ''),
    ('rail_exit_wind_speed_m_s', '离轨处风速（含阵风）', 'm/s'),
    ('rail_exit_wind_speed_ratio', '离轨处风速/离轨地速', ''),
    ('minimum_static_margin_cal', '最小静稳定裕度（开伞前）', 'cal'),
)


from .launch_rules import METRICS as EXTRA_METRICS, default_profile
METRICS += tuple((key,label,unit) for key,(label,unit) in EXTRA_METRICS.items()
                 if key not in {entry[0] for entry in METRICS})
FLAG_LABELS.update({row['id']:row['message'] for row in default_profile()['rules']})


def assess(summary, status, attitude_mode, altitude_exceeded=False, project=None, environment=None,risk=None):
    """The same declarative rules drive single-flight UI, CSV and MC eligibility."""
    from .launch_rules import evaluate_rules, calibration_extrapolation, migrate_profile
    from .error_warnings import evaluate_error_warnings
    profile = migrate_profile(project['site_rules']) if project is not None else default_profile()
    rules = evaluate_rules(summary, profile, status)
    saved=(project or {}).get('flight_calibration')
    calibration=calibration_extrapolation(summary,saved)
    calibration_state=('unassessed' if not saved or not saved.get('flight_envelope') else
                       'outside' if calibration else 'inside')
    if risk is None and not (environment or {}).get('archived_v2'):
        risk=dict(state='unassessed',reason='missing_comparisons',outputs={})
    from .risk import risk_rows
    warnings=(risk_rows(risk,attitude_mode) if risk is not None else
              evaluate_error_warnings(summary,project,status,attitude_mode,environment))
    rules += calibration+warnings
    if altitude_exceeded:
        rules.append(dict(id='altitude_range_exceeded', category='scope', metric='apogee_m',
                          value=summary.get('apogee_m'), severity='fail', threshold=None,
                          message='超出大气高度范围'))
    margin = summary.get('minimum_static_margin_cal')
    if margin is not None and margin <= 0:
        rules.append(dict(id='nonpositive_static_margin', category='safety', metric='minimum_static_margin_cal',
                          value=margin, severity='fail', threshold=0., operator='<=', message='最小静稳定裕度非正'))
    active = [r for r in rules if r['severity'] in ('warning', 'fail')]
    model_flags = [r['id'] for r in active if r['category']=='scope' and r['severity']=='fail' and r not in calibration]
    scope_flags = [r['id'] for r in active if r['category']=='scope']
    error_flags = [r['id'] for r in active if r['category']=='error_warning']
    launch_flags = [r['id'] for r in active if r['category']=='safety']
    safety_pass = not any(r['category']=='safety' and r['severity']=='fail' for r in rules)
    return dict(model_valid=not model_flags, safety_pass=safety_pass,
                numerical_valid=status=='landed',calibration_state=calibration_state,
                error_risk=risk['state'] if risk else 'unassessed',risk=risk,
                overall_pass=not model_flags and safety_pass, model_flags=model_flags, launch_flags=launch_flags,
                scope_flags=scope_flags,error_flags=error_flags,
                rules=rules, profile_name=profile['name'], profile_notice=profile['notice'],
                attitude_mode=attitude_mode)


def messages(assessment):
    if 'rules' in assessment:
        return [r['message'] for r in assessment['rules'] if r['severity'] in ('warning','fail')]
    lines = []
    if assessment['model_flags']:
        lines.append('模型范围：'+'；'.join(FLAG_LABELS[f] for f in assessment['model_flags'])+'。轨迹仅作外推诊断。')
    if assessment['launch_flags']:
        lines.append('发射条件需复核：'+'；'.join(FLAG_LABELS[f] for f in assessment['launch_flags'])+'。')
    return lines


def flight_lines(summary, assessment):
    if 'rules' in assessment:
        from .launch_rules import METRICS as diagnostic_metrics, rule_lines
        lines=['模型有效性与发射条件']
        for key,(label,unit) in diagnostic_metrics.items():
            value=summary.get(key)
            lines.append(label+'：'+('未取得' if value is None else f'{value:.4g} {unit}'.strip()))
        states={'low':'低风险','high':'高风险','unassessed':'未评估'}
        if 'model_sensitivity' in assessment:
            from .model_sensitivity import summary_lines
            lines.extend(summary_lines(assessment))
            alpha=summary.get('rail_exit_alpha_deg')
            if alpha is not None and 20 <= alpha < 25 and assessment['attitude_mode']=='B':
                lines.append('开发集按标准模式离轨攻角分组，20° 至不足 25° 的 98 个工况中，'
                             '44 个（44.9%）的标准与兼容模式落点差超过提示阈值。此比例仅描述模型分歧。')
        else:
            lines.append('与 OpenRocket 差异风险 · '+states[assessment.get('error_risk','unassessed')])
        if assessment['attitude_mode'] != 'B':
            lines.append('简化模式下 A 档落点不可靠，仅作快速预估。' if assessment['attitude_mode']=='A' else
                         '固定箭轴属于简化模式，不解姿态，落点不可靠。')
        return lines+rule_lines(assessment)
    lines = ['模型有效性与发射条件',
             '模型范围：'+('未触发已检查的越界项（不代表实飞验证）' if assessment['model_valid'] else '超出范围，仅作诊断'),
             '发射条件：'+('有提示，需复核' if assessment['launch_flags'] else '未触发筛查提示')]
    metric_flags = {
        'rail_exit_speed_m_s': ('low_rail_speed', 'no_rail_exit'),
        'rail_exit_alpha_deg': ('rail_angle_exceeded',),
        'max_alpha_deg': ('small_angle_extrapolation',),
        'max_mach': ('subsonic_range_exceeded',),
        'rail_exit_wind_speed_ratio': ('high_wind_ratio',),
        'minimum_static_margin_cal': ('nonpositive_static_margin', 'insufficient_static_margin'),
    }
    for key, label, unit in METRICS:
        value = summary.get(key)
        flags = metric_flags.get(key, ())
        marker = ('【超限】' if any(f in assessment['model_flags'] for f in flags) else
                  '【需复核】' if any(f in assessment['launch_flags'] for f in flags) else '')
        lines.append(f'{label}：'+('未取得' if value is None else f'{value:.4g} {unit}'.rstrip())+marker)
    lines += messages(assessment)
    if assessment['attitude_mode'] != 'B':
        lines.append('简化模式不能用于验证姿态稳定。A 档落点不可靠，固定轴模式不解姿态。')
    return lines+[SCREENING_NOTE]


def summarize_diagnostics(rows):
    """Count every computed trial, including extrapolated/non-landed trials."""
    computed = [r for r in rows if r.get('assessment')]
    counts = {kind: {} for kind in ('model_flags', 'launch_flags','scope_flags','error_flags')}
    for row in computed:
        for kind in counts:
            for flag in row['assessment'].get(kind,[]):
                counts[kind][flag] = counts[kind].get(flag, 0)+1
    ranges = {}
    for key, _, _ in METRICS:
        values = [r[key] for r in computed if r.get(key) is not None and math.isfinite(r[key])]
        ranges[key] = dict(count=len(values), minimum=min(values) if values else None,
                           maximum=max(values) if values else None)
    profile=computed[0]['assessment'] if computed else {}
    labels={rule['id']:rule['message'] for row in computed for rule in row['assessment'].get('rules',[])}
    return dict(profile_name=profile.get('profile_name',''),profile_notice=profile.get('profile_notice',''),
                flag_labels=labels,
                completed=len(rows), assessed=len(computed), unavailable=len(rows)-len(computed),
                model_exceeded=sum(not r['assessment']['model_valid'] for r in computed),
                launch_warned=sum(bool(r['assessment']['launch_flags']) for r in computed),
                simplified_attitude=sum(r['assessment']['attitude_mode']!='B' for r in computed),
                ranges=ranges, **counts)


def dispersion_lines(diagnostic):
    lines = ['模型有效性与发射条件（全部已完成试验）',
             f"已检查 {diagnostic['assessed']} / {diagnostic['completed']}；未取得诊断 {diagnostic['unavailable']}；"
             f"模型越界 {diagnostic['model_exceeded']}；发射条件提示 {diagnostic['launch_warned']}"]
    for key, label, unit in METRICS:
        r = diagnostic['ranges'][key]
        value = '未取得' if not r['count'] else f"{r['minimum']:.4g} 至 {r['maximum']:.4g} {unit}（{r['count']}次）"
        lines.append(f'{label}：{value}')
    for kind, label in (('model_flags','剔除原因'),('scope_flags','适用范围'),('error_flags','模型敏感度提示'),('launch_flags','发射条件')):
        for flag, count in sorted(diagnostic[kind].items()):
            message=diagnostic.get('flag_labels',{}).get(flag,FLAG_LABELS.get(flag,flag))
            lines.append(f'{label} · {message}：{count}次')
    if diagnostic['simplified_attitude']:
        lines.append(f"{diagnostic['simplified_attitude']}次采用简化姿态，攻角记录不能验证姿态稳定；用B档复核。")
    note=diagnostic.get('profile_notice') or SCREENING_NOTE
    return lines+['场地规则档案：'+diagnostic.get('profile_name',''), '各提示可重叠。模型敏感度与标定范围单独标注，均不剔除落点。另绘全部数值落点和低敏感度子集。', note]
