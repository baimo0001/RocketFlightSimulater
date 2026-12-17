"""Quantized inference interface. Score numerical discrepancy, not flight safety."""
import math
import json
import hashlib
from functools import lru_cache
from pathlib import Path

BASE=('rail_exit_alpha_deg','max_alpha_deg','alpha_over_10_duration_s','alpha_over_20_duration_s',
      'lateral_impulse_proxy_pa_s','rail_exit_speed_m_s','rail_exit_wind_speed_ratio',
      'free_minimum_static_margin_cal','negative_margin_exposure_cal_pa_s')
DISAGREEMENT=('cross_height_delta','cross_position_delta','attitude_height_delta','attitude_position_delta')
DIRECTION={k:(-1 if k in ('rail_exit_speed_m_s','free_minimum_static_margin_cal') else 1)
           for k in BASE+DISAGREEMENT}


def features(summary,extra):
    result={}
    for key in BASE+DISAGREEMENT:
        value=(summary if key in BASE else extra).get(key)
        if value is None or not math.isfinite(value):
            result[key]=None
        else:
            places=2 if key.endswith('_cal') else 1 if key.endswith('_deg') else 8
            result[key]=round(round(float(value),10),places)
    return result


def difference(nominal,other,kind):
    dh=abs(nominal['summary']['apogee_m']-other['summary']['apogee_m'])
    dp=math.hypot(nominal['east_m']-other['east_m'],nominal['north_m']-other['north_m'])
    return {kind+'_height_delta':dh/max(nominal['summary']['apogee_m'],1.),
            kind+'_position_delta':dp/max(math.hypot(nominal['east_m'],nominal['north_m']),50.)}


@lru_cache(maxsize=2)
def frozen_rules(version=3):
    if version not in (3,4):raise ValueError('未知规则版本')
    path=Path(__file__).parent/f'assets/rules_v{version}.json'
    if not path.exists():return None
    data=json.loads(path.read_text(encoding='utf8'))
    raw=json.dumps({k:v for k,v in data.items() if k!='sha256'},ensure_ascii=False,sort_keys=True,
                   separators=(',',':'),allow_nan=False).encode()
    if data.get('version')!=version or hashlib.sha256(raw).hexdigest()!=data.get('sha256'):
        raise ValueError('实验性规则版本或指纹无效')
    return data


def probability(values,model):
    score=model['intercept']
    for key,weight in model['weights'].items():
        signed=DIRECTION[key]*math.log1p(max(0.,values[key])) if not key.endswith('_cal') else -values[key]
        score+=weight*(signed-model['means'][key])/model['scales'][key]
    logit=model['slope']*score+model['offset']
    return 1./(1.+math.exp(-min(700.,max(-700.,logit))))


def evaluate(values,rules):
    if not rules:return dict(state='unassessed',reason='missing_rules',outputs={})
    outside=[k for k,(lo,hi) in rules['bounds'].items() if values.get(k) is None
             or not math.isfinite(values[k]) or not lo<=values[k]<=hi]
    if outside:return dict(state='unassessed',reason='outside_or_missing',outside=outside,outputs={})
    outputs={}
    for label,model in rules['models'].items():
        p=probability(values,model)
        notice=model['notice']
        if notice is None:continue
        outputs[label]=dict(probability=p,warning=p>=notice,
                            exceeded=model['exceeded'] is not None and p>=model['exceeded'])
    state='high' if any(x['warning'] for x in outputs.values()) else 'low' if len(outputs)==2 else 'unassessed'
    return dict(state=state,outputs=outputs)



def assess_flight(p,motor,environment,summary,status,east,north,cancel,custom=False):
    """Only evaluate the same B-mode family used for grouped calibration."""
    from .kernel import integrate_flight
    def abstain(reason):
        return dict(state='unassessed',reason=reason,outputs={})
    if environment.get('skip_risk'):return abstain('disabled')
    if 'aero_damping' in environment:
        return abstain('unsupported_model')
    model=p['attitude'].get('physics','standard')
    if model=='openrocket23' and not custom and status=='landed':
        rules=frozen_rules(4)
        if not rules:return abstain('missing_rules')
        if not p['wind'].get('gust_enabled') or p['recovery']['mode']!='apogee' or p['recovery']['inflation_time_s'] or p['recovery']['main']['enabled']:
            return abstain('unsupported_model')
        result=evaluate(features(summary,{}),rules)
        result.update(rules_version=4,rules_sha256=rules['sha256'])
        if result['state']=='unassessed':result.setdefault('reason','single_class')
        return result
    if model!='standard':return abstain('unsupported_model')
    if status!='landed':return abstain('incomplete')
    if p['attitude']['mode']!='B' or p['body'].get('crossflow_enabled') or custom:
        return abstain('unsupported_model')
    rules=frozen_rules()
    if not rules:return abstain('missing_rules')
    values=features(summary,{})
    outside=[k for k in BASE if values[k] is None or not rules['bounds'][k][0]<=values[k]<=rules['bounds'][k][1]]
    if outside:return dict(**abstain('outside_or_missing'),outside=outside)
    primary=dict(summary=summary,east_m=east,north_m=north)
    extra={}
    for kind in ('attitude','cross'):
        variant=dict(p,attitude=dict(p['attitude'],mode='A' if kind=='attitude' else 'B'),
                     body=dict(p['body'],crossflow_enabled=kind=='cross'))
        alt=integrate_flight(variant,motor,dict(environment,skip_risk=True),cancel=cancel,retain_samples=False)
        if alt['status']!='landed':return abstain('incomplete_comparison')
        extra.update(difference(primary,alt,kind))
    result=evaluate(features(summary,extra),rules)
    result.update(disagreement=extra,rules_sha256=rules['sha256'])
    return result


@lru_cache(maxsize=2)
def severity_evidence(fingerprint):
    path=Path(__file__).parent/'assets/rules_v3_evidence.json'
    if not path.exists():return None
    data=json.loads(path.read_text(encoding='utf8'))
    raw=json.dumps({k:v for k,v in data.items() if k!='sha256'},ensure_ascii=False,sort_keys=True,
                   separators=(',',':'),allow_nan=False).encode()
    if data.get('rules_sha256')!=fingerprint or hashlib.sha256(raw).hexdigest()!=data.get('sha256'):
        return None
    return data


def risk_rows(risk,attitude):
    if risk.get('rules_version')==4:
        rules=frozen_rules(4)
        rows=[dict(id='error_apogee_unassessed',category='scope',metric='error_assessment',
                   severity='warning',value=None,threshold=None,
                   message='兼容模式开发集没有最高点超差样本，最高点风险未评估。')]
        entry=risk['outputs'].get('landing_10')
        if entry is None:
            rows.append(dict(id='error_rules_extrapolation',category='scope',metric='error_assessment',
                             severity='warning',value=None,threshold=None,message='超出训练范围，落点风险未评估。'))
        else:
            rows.append(dict(id='error_landing_label',category='error_warning',
                        metric='error_score_landing_label',severity='warning' if entry['warning'] else 'pass',
                        value=entry['probability'],threshold=rules['models']['landing_10']['notice'],
                        operator='>=',message='兼容模式二维落点与参考差异风险（实验性）',
                        rules_version=4,rules_sha256=rules['sha256'],exclusion_enabled=False))
        return rows
    if risk['state']=='unassessed':
        key='error_rules_extrapolation'
        message='超出实验性预警的训练范围或缺少输入，误差风险未评估。'
        if attitude!='B':
            key='error_rules_attitude_unassessed'
            message=('A 档落点不可靠，仅作快速预估。' if attitude=='A' else '')+'此姿态档位的误差风险未评估。'
        elif risk['reason']!='outside_or_missing':
            key='error_rules_'+risk['reason']
            message='预警模型或配对特征不可用，误差风险未评估。'
        return [dict(id=key,category='scope',metric='error_assessment',severity='warning',
                     value=None,threshold=None,message=message)]
    rules=frozen_rules()
    evidence=severity_evidence(rules['sha256'])
    rows=[]
    for label,name in [('apogee_5','最高点'),('landing_10','二维落点')]:
        if label not in risk['outputs']:continue
        output=risk['outputs'][label]
        # The severity gate is bound to both the freeze and its independent
        # assessment. Missing evidence can never promote a notice.
        hard=bool(evidence and evidence['outputs'].get(label,{}).get('enabled') and output['exceeded'])
        level='fail' if hard else 'warning' if output['warning'] else 'pass'
        metric='apogee_label' if label=='apogee_5' else 'landing_label'
        rows.append(dict(id='error_'+metric,category='error_warning',metric='error_score_'+metric,
                         severity=level,value=output['probability'],threshold=rules['models'][label]['exceeded' if hard else 'notice'],
                         operator='>=',message=name+'与 OpenRocket 差异风险（实验性）',rules_version=3,
                         rules_sha256=rules['sha256'],exclusion_enabled=False))
    return rows
