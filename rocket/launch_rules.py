"""Editable field rules and reproducible comparison-envelope screening."""
import copy
import math
import operator

OPERATORS = {'<': operator.lt, '<=': operator.le, '>': operator.gt, '>=': operator.ge}
EMPIRICAL_LIMITS = dict(max_alpha_deg=126.14402244911709,
                        rail_exit_wind_speed_ratio=.41804110801866595,
                        rail_exit_speed_m_s=11.613715042230895)
METRICS = {
    'alpha_over_5_duration_s': ('攻角超过5°持续时间（离轨至首伞）', 's'),
    'lateral_impulse_proxy_pa_s': ('横向冲量代理量（离轨至首伞）', 'Pa·s'),
    'apogee_m': ('最高高度', 'm'),
    'rail_exit_speed_m_s': ('离轨速度', 'm/s'),
    'rail_exit_alpha_deg': ('离轨攻角', '°'),
    'rail_exit_static_margin_cal': ('离轨静稳定裕度', 'cal'),
    'rail_exit_wind_speed_m_s': ('离轨风速', 'm/s'),
    'rail_exit_wind_speed_ratio': ('离轨风速/地速', ''),
    'minimum_static_margin_cal': ('开伞前最小静稳定裕度', 'cal'),
    'max_alpha_deg': ('自由飞行最大攻角（开伞前）', '°'),
    'alpha_over_10_duration_s': ('自由飞行攻角超过 10° 的时间','s'),
    'alpha_over_20_duration_s': ('自由飞行攻角超过 20° 的时间','s'),
    'free_minimum_static_margin_cal': ('自由飞行最小静稳定裕度','cal'),
    'max_q_static_margin_cal': ('最大动压时静稳定裕度','cal'),
    'burnout_static_margin_cal': ('燃尽静稳定裕度','cal'),
    'negative_margin_exposure_cal_pa_s': ('负裕度动压积分','cal·Pa·s'),
    'max_alpha_dynamic_pressure_pa': ('最大攻角对应动压', 'Pa'),
    'max_alpha_all_deg': ('全程最大攻角（含导轨及回收段）', '°'),
    'max_mach': ('最大马赫数', ''),
    'max_dynamic_pressure_pa': ('最大动压', 'Pa'),
    'launch_thrust_weight_ratio': ('平均推力/起飞重量', ''),
    'liftoff_thrust_weight_ratio': ('离地瞬时推重比', ''),
    'deployment_speed_m_s': ('首伞开伞地速', 'm/s'),
    'deployment_airspeed_m_s': ('首伞开伞空速', 'm/s'),
    'deployment_flight_path_angle_deg': ('首伞开伞航迹角（向上为正）', '°'),
    'deployment_apogee_offset_s': ('首伞距最高点时间', 's'),
    'main_deployment_speed_m_s': ('主伞开伞地速', 'm/s'),
    'main_deployment_airspeed_m_s': ('主伞开伞空速', 'm/s'),
    'main_deployment_flight_path_angle_deg': ('主伞开伞航迹角', '°'),
    'landing_speed_m_s': ('落地地速', 'm/s'),
    'landing_energy_j': ('落地动能', 'J'),
}


def legacy_profile():
    def rule(key, metric, comparison, warning, failure, message, category='safety', source='场地可调整的经验示例'):
        return dict(id=key, category=category, metric=metric, operator=comparison,
                    warning=warning, failure=failure, message=message, source=source, enabled=True)
    empirical = '90组对照拟合，三项差异最大值≥5%为阳性，召回100%，误报42%'
    return dict(name='通用模型火箭场地示例', version=1,
        notice='请按所在场地和协会规则调整。落地和开伞阈值须由场地确认；对照包络误报率42%，未达到10%目标，包络内不代表小攻角模型已验证。',
        rules=[
            rule('static_margin', 'rail_exit_static_margin_cal', '<', 1.5, 1., '复核离轨静裕度与实称重心'),
            rule('rail_speed', 'rail_exit_speed_m_s', '<', 15., 10., '复核有效导轨长度和离轨速度'),
            rule('thrust_weight', 'launch_thrust_weight_ratio', '<', 5., 3., '复核起飞质量与平均推力', source='NAR安全员指南5:1建议及高功率规则3:1要求，按场地选用'),
            rule('landing_speed', 'landing_speed_m_s', '>', 8., 12., '复核回收面积及着陆速度'),
            rule('landing_energy', 'landing_energy_j', '>', 15., 30., '复核着陆动能与回收区域'),
            rule('deployment_speed', 'deployment_airspeed_m_s', '>', 20., 30., '复核开伞时机与允许开伞空速'),
            rule('deployment_timing', 'deployment_apogee_offset_s', '>', 2., 5., '复核首伞与最高点的时间差'),
            rule('mach', 'max_mach', '>=', None, .8, '达到保守马赫范围提示线', 'validity', '保留的模型范围提示；0.8不是由90组差异拟合得到的阈值'),
            rule('empirical_angle', 'max_alpha_deg', '>', None, EMPIRICAL_LIMITS['max_alpha_deg'], '超过低差异对照样本的最大攻角', 'validity', empirical),
            rule('empirical_wind_ratio', 'rail_exit_wind_speed_ratio', '>', None, EMPIRICAL_LIMITS['rail_exit_wind_speed_ratio'], '超过对照数据拟合的风速比边界', 'validity', empirical),
            rule('empirical_rail_speed', 'rail_exit_speed_m_s', '<', None, EMPIRICAL_LIMITS['rail_exit_speed_m_s'], '低于对照数据拟合的离轨速度边界', 'validity', empirical),
        ])


def _validate_legacy_profile(profile):
    from .project import ProjectError
    if not isinstance(profile, dict) or not isinstance(profile.get('name'), str) or not profile['name'].strip():
        raise ProjectError('场地档案须包含名称')
    if profile.get('version') != 1 or isinstance(profile.get('version'), bool) or not isinstance(profile.get('notice'), str):
        raise ProjectError('场地档案须包含version=1及说明文字notice')
    rules = profile.get('rules')
    if not isinstance(rules, list) or not rules or len(rules) > 50:
        raise ProjectError('场地规则须为1～50条')
    identifiers = set()
    for row in rules:
        if not isinstance(row, dict) or not isinstance(row.get('id'), str) or not row['id'].strip() or row['id'] in identifiers:
            raise ProjectError('规则标识须为不重复的文字')
        identifiers.add(row['id'])
        if row.get('metric') not in METRICS or row.get('operator') not in OPERATORS or row.get('category') not in ('safety', 'validity'):
            raise ProjectError('规则指标、比较符或类别无效')
        if not isinstance(row.get('enabled'), bool) or not isinstance(row.get('message'), str):
            raise ProjectError('规则须包含启用状态和提示文案')
        for key in ('warning', 'failure'):
            value = row.get(key)
            if value is not None and (isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value)):
                raise ProjectError('规则阈值须为有限数值或空值')
        warning, failure = row.get('warning'), row.get('failure')
        if warning is None and failure is None:
            raise ProjectError('规则至少需要一个阈值')
        if warning is not None and failure is not None:
            ordered = warning >= failure if row['operator'].startswith('<') else warning <= failure
            if not ordered:
                raise ProjectError('警告阈值须先于不通过阈值触发')
    return copy.deepcopy(profile)


def migrate_profile(profile):
    """Keep user safety limits; retire the old in-sample error envelope."""
    if profile.get('version') != 1:
        return copy.deepcopy(profile)
    _validate_legacy_profile(profile)
    rows=[]
    for row in profile['rules']:
        if row['category']=='validity' and row['id'] in ('empirical_angle','empirical_wind_ratio','empirical_rail_speed'):
            continue
        for key,severity in (('warning','warning'),('failure','fail')):
            if row.get(key) is None:
                continue
            category='scope' if row['category']=='validity' else row['category']
            rows.append({k:v for k,v in row.items() if k not in ('warning','failure')} |
                        dict(id=row['id']+'_'+key,category=category,threshold=row[key],
                             severity='warning' if category=='scope' else severity))
    notice='安全阈值由场地确认。范围提示不计入误差预警指标；误差预警仅表示与 OpenRocket 的差异风险，不能代替实飞验证。'
    if profile['notice']!=legacy_profile()['notice']:notice=profile['notice']+'\n'+notice
    return dict(name=profile['name'],version=2,rules=rows,notice=notice,
        migrated_from=copy.deepcopy(profile))


def default_profile():
    result=migrate_profile(legacy_profile())
    result.pop('migrated_from')
    result['rules'].append(dict(id='small_angle_scope',category='scope',severity='warning',
        metric='alpha_over_10_duration_s',operator='>',threshold=0.,enabled=True,
        message='自由飞行出现攻角超过 10° 的时段，请独立复核',source='模型适用范围提示，不参与误差预警统计'))
    return result


def validate_profile(profile):
    from .project import ProjectError
    if isinstance(profile,dict) and profile.get('version')==1:
        return _validate_legacy_profile(profile)
    if not isinstance(profile,dict) or profile.get('version')!=2 or not isinstance(profile.get('name'),str) or not profile['name'].strip():
        raise ProjectError('场地档案须包含名称及 version=1 或 2')
    if not isinstance(profile.get('notice'),str):
        raise ProjectError('场地档案须包含说明文字 notice')
    rows=profile.get('rules')
    if not isinstance(rows,list) or not 0<=len(rows)<=100:
        raise ProjectError('场地规则须为0～100条')
    ids=set()
    for row in rows:
        if not isinstance(row,dict) or not isinstance(row.get('id'),str) or not row['id'].strip() or row['id'] in ids:
            raise ProjectError('规则标识须为不重复的文字')
        ids.add(row['id'])
        if row.get('metric') not in METRICS or row.get('operator') not in OPERATORS or row.get('category') not in ('scope','safety'):
            raise ProjectError('场地规则指标、比较符或类别无效；误差预警由对应模型的冻结规则提供')
        if row.get('severity') not in ('warning','fail') or not isinstance(row.get('enabled'),bool) or not isinstance(row.get('message'),str):
            raise ProjectError('规则须包含提示/越界等级、启用状态和文案')
        value=row.get('threshold')
        if isinstance(value,bool) or not isinstance(value,(float,int)) or not math.isfinite(value):
            raise ProjectError('规则阈值须为有限数值')
    return copy.deepcopy(profile)


def validate_calibration_envelope(saved):
    from .project import ProjectError
    if not isinstance(saved, dict):
        raise ProjectError('标定记录须为对象')
    envelope = saved.get('flight_envelope')
    if envelope is None:
        return  # Legacy calibrations are retained and marked as unassessed.
    allowed = {'max_mach', 'max_dynamic_pressure_pa', 'max_alpha_deg', 'apogee_m'}
    if not isinstance(envelope, dict) or not envelope or not set(envelope) <= allowed:
        raise ProjectError('标定飞行包络字段无效')
    if any(isinstance(v, bool) or not isinstance(v, (float, int)) or not math.isfinite(v) or v < 0 for v in envelope.values()):
        raise ProjectError('标定飞行包络须为有限非负数值')


def evaluate_rules(summary, profile, status='landed'):
    results = []
    for rule in profile['rules']:
        if not rule['enabled']:
            continue
        value = summary.get(rule['metric'])
        severity, threshold = 'pass', None
        if value is None or not math.isfinite(value):
            severity = 'unavailable'
        else:
            compare = OPERATORS[rule['operator']]
            if profile['version']==2:
                if compare(value,rule['threshold']):
                    severity,threshold=rule['severity'],rule['threshold']
            else:
                for level, key in (('fail', 'failure'), ('warning', 'warning')):
                    if rule.get(key) is not None and compare(value, rule[key]):
                        severity, threshold = level, rule[key]
                        break
        results.append(dict(id=rule['id'], category=rule['category'], metric=rule['metric'],
                            operator=rule['operator'], value=value, severity=severity,
                            threshold=threshold, message=rule['message']))
    # A flight which never leaves the guide cannot acquire a usable flight envelope.
    if summary.get('rail_exit_speed_m_s') is None:
        results.append(dict(id='no_rail_exit', category='scope' if profile['version']==2 else 'validity', metric='rail_exit_speed_m_s',
                            value=None, severity='fail', threshold=None, operator='<', message='未取得离轨事件'))
    if status not in ('rail_exit', 'apogee', 'landed'):
        results.append(dict(id='incomplete_flight', category='safety', metric='landing_speed_m_s',
                            value=None, severity='fail', threshold=None, operator='>', message='飞行未完整落地，需检查终止原因'))
    return results


def calibration_envelope(summary):
    return {key: float(summary[key]) for key in ('max_mach', 'max_dynamic_pressure_pa', 'max_alpha_deg', 'apogee_m')
            if summary.get(key) is not None}


def calibration_extrapolation(summary, saved):
    if not saved:
        return []
    envelope = saved.get('flight_envelope')
    if not envelope:
        return [dict(id='calibration_envelope_missing', category='scope', metric='max_mach', value=None,
                     severity='warning', threshold=None, message='旧标定缺少飞行包络，重新标定后可检查外推')]
    return [dict(id='calibration_extrapolation_'+key, category='scope', metric=key,
                 value=summary[key], severity='warning', threshold=limit,
                 message='超过标定飞行包络：'+METRICS.get(key, ('最高高度', 'm'))[0])
            for key, limit in envelope.items() if summary.get(key) is not None and summary[key] > limit*(1+1e-6)+1e-8]


def display_notice(text):
    """Keep the original site profile intact for historical input hashes."""
    return text.replace(
        '范围提示不计入误差预警指标；误差预警仅表示与 OpenRocket 的差异风险，不能代替实飞验证。',
        '范围与安全提示单独列示。模型敏感度提示不参与剔除。')


def rule_lines(assessment):
    lines = ['场地规则 · '+assessment['profile_name'], assessment['profile_notice']]
    labels = {'pass': '通过', 'warning': '提示', 'fail': '越界', 'unavailable': '未取得'}
    categories={'scope':'适用范围','safety':'安全','error_warning':'误差预警'}
    rank={'unavailable':0,'pass':1,'warning':2,'fail':3}
    strongest={}
    for row in assessment['rules']:
        if row['category']=='model_sensitivity':
            continue  # Both deltas are shown together in the paired summary.
        key=(row['category'],row['metric'],row['message'])
        if key not in strongest or rank[row['severity']]>rank[strongest[key]['severity']]:strongest[key]=row
    for row in strongest.values():
        if row['metric']=='error_assessment':
            lines.append(f"适用范围 · {labels[row['severity']]} · {row['message']}")
            continue
        labels_by_metric={**METRICS,'error_score_apogee_label':('最高点差异预警分数',''),
                          'error_score_landing_label':('二维落点差异概率','')}
        label, unit = labels_by_metric.get(row['metric'], (row['metric'], ''))
        value = '未取得' if row['value'] is None else f"{row['value']:.4g} {unit}".strip()
        threshold = '' if row.get('threshold') is None else f"，触发 {row.get('operator', '>')} {row['threshold']:.4g}"
        lines.append(f"{categories.get(row['category'],row['category'])} · {labels[row['severity']]} · {label} {value}{threshold} · {row['message']}")
    return lines
