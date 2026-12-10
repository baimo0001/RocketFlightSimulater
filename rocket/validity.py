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


def assess(summary, status, attitude_mode, altitude_exceeded=False):
    """The same result drives single-flight UI, CSV and MC eligibility."""
    model_flags, launch_flags = [], []
    rail_speed = summary.get('rail_exit_speed_m_s')
    rail_angle = summary.get('rail_exit_alpha_deg')
    if rail_speed is None:
        model_flags.append('no_rail_exit')
        launch_flags.append('no_rail_exit')
    else:
        if rail_speed < MIN_RAIL_SPEED_M_S:
            launch_flags.append('low_rail_speed')
        ratio = summary.get('rail_exit_wind_speed_ratio')
        if ratio is None or ratio > MAX_WIND_SPEED_RATIO:
            launch_flags.append('high_wind_ratio')
    if rail_angle is not None and rail_angle > ALPHA_LIMIT_DEG:
        model_flags.append('rail_angle_exceeded')
    alpha = summary.get('max_alpha_deg')
    if alpha is not None and alpha > ALPHA_LIMIT_DEG:
        model_flags.append('small_angle_extrapolation')
    if summary['max_mach'] >= MACH_LIMIT:
        model_flags.append('subsonic_range_exceeded')
    margin = summary['minimum_static_margin_cal']
    if margin <= 0:
        model_flags.append('nonpositive_static_margin')
    if margin < MIN_STATIC_MARGIN_CAL:
        launch_flags.append('insufficient_static_margin')
    if altitude_exceeded:
        model_flags.append('altitude_range_exceeded')
    return dict(model_valid=not model_flags, model_flags=model_flags, launch_flags=launch_flags,
                attitude_mode=attitude_mode, thresholds=dict(alpha_deg=ALPHA_LIMIT_DEG,
                mach=MACH_LIMIT, rail_speed_m_s=MIN_RAIL_SPEED_M_S,
                wind_speed_ratio=MAX_WIND_SPEED_RATIO, static_margin_cal=MIN_STATIC_MARGIN_CAL))


def messages(assessment):
    lines = []
    if assessment['model_flags']:
        lines.append('模型范围：'+'；'.join(FLAG_LABELS[f] for f in assessment['model_flags'])+'。轨迹仅作外推诊断。')
    if assessment['launch_flags']:
        lines.append('发射条件需复核：'+'；'.join(FLAG_LABELS[f] for f in assessment['launch_flags'])+'。')
    return lines


def flight_lines(summary, assessment):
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
        lines.append('当前姿态为简化模式；A档离轨后攻角被设为零，固定轴模式不解姿态，不能据此验证姿态稳定，请用B档复核。')
    return lines+[SCREENING_NOTE]


def summarize_diagnostics(rows):
    """Count every computed trial, including extrapolated/non-landed trials."""
    computed = [r for r in rows if r.get('assessment')]
    counts = {kind: {} for kind in ('model_flags', 'launch_flags')}
    for row in computed:
        for kind in counts:
            for flag in row['assessment'][kind]:
                counts[kind][flag] = counts[kind].get(flag, 0)+1
    ranges = {}
    for key, _, _ in METRICS:
        values = [r[key] for r in computed if r.get(key) is not None and math.isfinite(r[key])]
        ranges[key] = dict(count=len(values), minimum=min(values) if values else None,
                           maximum=max(values) if values else None)
    return dict(completed=len(rows), assessed=len(computed), unavailable=len(rows)-len(computed),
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
    for kind, label in (('model_flags','模型范围'),('launch_flags','发射条件')):
        for flag, count in sorted(diagnostic[kind].items()):
            lines.append(f'{label} · {FLAG_LABELS[flag]}：{count}次')
    if diagnostic['simplified_attitude']:
        lines.append(f"{diagnostic['simplified_attitude']}次采用简化姿态，攻角记录不能验证姿态稳定；用B档复核。")
    return lines+['各提示可重叠；越界样本保留于逐次CSV/JSON和诊断落点，不计入有效样本椭圆。', SCREENING_NOTE]
