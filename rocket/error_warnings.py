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


EXPERIMENTAL_NOTICE = ('模型敏感度提示仅描述同一输入下的模型分歧，不能据此推断实飞精度。'
                       '比较标准与兼容模式，以及当前模式的两种气动阻尼。'
                       '最高点差超过 5%，或二维位置差同时超过 5 米和对照距离的 10% 时提示。')


def score(model,features):
    node=model['tree']
    while 'feature' in node:
        key=node['feature'];value=features.get(key)
        if value is None or not math.isfinite(value):value=model['medians'][key]
        node=node['left' if value<=node['threshold'] else 'right']
    return node['score']


def evaluate_error_warnings(summary,project,status,attitude,environment=None):
    def scope(key,message):
        return dict(id=key,category='scope',metric='error_assessment',severity='warning',
                    value=None,threshold=None,message=message)
    if attitude!='B':
        return [scope('error_rules_attitude_unassessed',('A 档落点不可靠，仅作快速预估。' if attitude=='A' else '')+'误差预警按 B 档构型分组验证。当前姿态模式未评估')]
    if status!='landed' or project is None:
        return [scope('error_rules_incomplete','完整飞行特征尚未取得，误差预警未评估')]
    rules=load_rules();name='crossflow' if project['body'].get('crossflow_enabled',False) else 'legacy'
    model=rules['models'][name]
    from .wind import reference_wind
    east,north=reference_wind(project['wind'])
    # Use the same per-trial reference vector as build_models, before shear/gust.
    environment=environment or {}
    east=environment.get('wind_east_m_s',east)
    north=environment.get('wind_north_m_s',north)
    features={**summary,'wind_m_s':math.hypot(east,north),'rail_length_m':project['launch']['rail_length_m']}
    result=[]
    outside=[key for key,(lo,hi) in model['training_bounds'].items()
             if features.get(key) is not None and not lo-1e-8<=features[key]<=hi+1e-8]
    if outside:
        from .launch_rules import METRICS
        labels={**METRICS,'wind_m_s':('参考风速','m/s'),'rail_length_m':('导轨长度','m')}
        result.append(scope('error_rules_extrapolation','、'.join(labels.get(k,(k,''))[0] for k in outside)+'超出训练范围，预警精度未经验证'))
    for label,tree in model['outputs'].items():
        output='最高点' if label=='apogee_label' else '落点距离'
        if not tree['positives']:
            result.append(scope('error_rules_no_positives_'+label,output+'缺少超差样本，误差预警未评估'))
            continue
        value=score(tree,features);limits=tree['thresholds']
        eligible=exclusion_allowed(name,label,tree,rules)
        severity='pass';threshold=None
        if eligible and limits['exceeded'] is not None and value>=limits['exceeded']:
            severity='fail';threshold=limits['exceeded']
        elif limits['notice'] is not None and value>=limits['notice']:
            severity='warning';threshold=limits['notice']
        message=output+'与 OpenRocket 差异风险'
        if limits['notice'] is not None and all(p['score']>=limits['notice'] for p in tree['paths']):
            message+='。当前规则对所有工况均提示，无法区分风险'
        elif not tree['notice_target_met']:
            message+='。候选规则的分组验证召回率未达到98%'
        result.append(dict(id='error_'+label,category='error_warning',severity=severity,
            metric='error_score_'+label,value=value,threshold=threshold,operator='>=',
            message=message,rules_sha256=rules['sha256'],rules_version=2,
            exclusion_enabled=eligible))
    return result
