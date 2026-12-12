"""Frozen error-warning trees. Scope and safety are deliberately separate."""
import hashlib
import json
import math
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def load_rules():
    rules=json.loads((Path(__file__).parent/'assets/rules_v2.json').read_text(encoding='utf-8'))
    payload={k:v for k,v in rules.items() if k!='sha256'}
    actual=hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
    if rules.get('version')!=2 or actual!=rules.get('sha256'):
        raise ValueError('误差预警规则版本或数据指纹无效')
    return rules


@lru_cache(maxsize=1)
def load_deployment_gate():
    path=Path(__file__).parent/'assets/rules_v2_deployment.json'
    gate=json.loads(path.read_text(encoding='utf-8'))
    payload={k:v for k,v in gate.items() if k!='sha256'}
    actual=hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
    if actual!=gate.get('sha256'):raise ValueError('误差剔除验收记录指纹无效')
    return gate


def exclusion_allowed(name,label,tree,rules):
    gate=load_deployment_gate()
    return bool(tree['exclusion_enabled'] and gate['rules_sha256']==rules['sha256']
                and gate['models'][name][label]['enabled'])


def score(model,features):
    node=model['tree']
    while 'feature' in node:
        key=node['feature'];value=features.get(key)
        if value is None or not math.isfinite(value):value=model['medians'][key]
        node=node['left' if value<=node['threshold'] else 'right']
    return node['score']


def evaluate_error_warnings(summary,project,status,attitude):
    def scope(key,message):
        return dict(id=key,category='scope',metric='max_mach',severity='warning',
                    value=None,threshold=None,message=message)
    if attitude!='B':
        return [scope('error_rules_attitude_unassessed','误差预警以 B 档构型分组验证；当前姿态模式未评估')]
    if status!='landed' or project is None:
        return [scope('error_rules_incomplete','完整飞行特征尚未取得，误差预警未评估')]
    rules=load_rules();name='crossflow' if project['body'].get('crossflow_enabled',False) else 'legacy'
    model=rules['models'][name]
    from .wind import reference_wind
    east,north=reference_wind(project['wind'])
    features={**summary,'wind_m_s':math.hypot(east,north),'rail_length_m':project['launch']['rail_length_m']}
    result=[]
    outside=[key for key,(lo,hi) in model['training_bounds'].items()
             if features.get(key) is not None and not lo-1e-8<=features[key]<=hi+1e-8]
    if outside:
        from .launch_rules import METRICS
        labels={**METRICS,'wind_m_s':('参考风速','m/s'),'rail_length_m':('导轨长度','m')}
        result.append(scope('error_rules_extrapolation','预警特征超出训练取值范围；预警精度未经验证：'+'、'.join(labels.get(k,(k,''))[0] for k in outside)))
    for label,tree in model['outputs'].items():
        output='最高点' if label=='apogee_label' else '落点距离'
        if not tree['positives']:
            result.append(scope('error_rules_no_positives_'+label,output+'训练集中没有超差样本，召回率不可估计'))
            continue
        value=score(tree,features);limits=tree['thresholds']
        eligible=exclusion_allowed(name,label,tree,rules)
        severity='pass';threshold=None
        if eligible and limits['exceeded'] is not None and value>=limits['exceeded']:
            severity='fail';threshold=limits['exceeded']
        elif limits['notice'] is not None and value>=limits['notice']:
            severity='warning';threshold=limits['notice']
        message=output+'与 OpenRocket 差异风险'
        if not tree['notice_target_met']:message+='；候选规则的分组验证召回率未达到98%'
        result.append(dict(id='error_'+label,category='error_warning',severity=severity,
            metric='error_score_'+label,value=value,threshold=threshold,operator='>=',
            message=message,rules_sha256=rules['sha256'],rules_version=2,
            exclusion_enabled=eligible))
    return result
