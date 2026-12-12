"""Evaluate frozen rules on the untouched prospective configurations."""
import argparse
import json
from pathlib import Path
import numpy as np
from tools.rules_dataset import DATA, write_json, digest, verify_cases, verify_fingerprint
from tools.error_warning_fit import confusion, predicted, score_tree, roc


def clustered_intervals(rows, repetitions=2000):
    groups=sorted({r['configuration'] for r in rows});rng=np.random.default_rng(20261218)
    members={g:[r for r in rows if r['configuration']==g] for g in groups}
    samples={k:[] for k in ('recall','false_positive_rate','precision')}
    for draw in rng.integers(0,len(groups),size=(repetitions,len(groups))):
        batch=[r for i in draw for r in members[groups[i]]]
        c=confusion([r['label'] for r in batch],[r['prediction'] for r in batch])
        for key in samples:
            if c[key] is not None:samples[key].append(c[key])
    return {key:dict(interval95=list(map(float,np.quantile(values,[.025,.975]))) if values else None,
                     defined_replicates=len(values),total_replicates=repetitions)
            for key,values in samples.items()}


def verify_design(design, training):
    """Also detect renamed copies of an existing geometry."""
    def geometry(row):
        body = row['project']['body']
        fields = ('diameter_m','length_m','nose_shape','nose_length_m','fin_count',
                  'fin_root_m','fin_tip_m','fin_span_m','fin_sweep_m','fin_position_m',
                  'transition_length_m','transition_position_m','aft_diameter_m')
        return tuple(body[key] for key in fields)

    for key, getter in [('configuration', lambda r: r['configuration']),
                        ('seed', lambda r: r['project']['wind']['seed']),
                        ('geometry', geometry)]:
        new = {getter(r) for r in design['rows']}
        if len(new) != 30 or new.intersection(getter(r) for r in training['rows']):
            raise ValueError(f'Prospective {key} reused')


def verify_holdout(rules, data, manifest):
    design = json.loads((DATA/'prospective_design.json').read_text())
    training = json.loads((DATA/'training_inputs.json').read_text())
    for value in (rules, design, training):
        verify_fingerprint(value)
    verify_cases(data, manifest, 30)
    if training['sha256'] != rules['inputs_sha256'] or training['jar_sha256'] != manifest['jar_sha256']:
        raise ValueError('Training inputs or OpenRocket version changed')
    if design['sha256'] != manifest['design_sha256'] or design['rules_sha256'] != rules['sha256']:
        raise ValueError('Rules changed after holdout design')
    original = {k:v for k,v in manifest.items() if k in design}
    original.update(kind='prospective_design', sha256=manifest['design_sha256'],
                    rows=[{k:v for k,v in r.items() if k not in ('reference','matched_input_checks')}
                          for r in manifest['rows']])
    if original != design:
        raise ValueError('Holdout inputs changed after design')
    verify_design(design, training)


def evaluate(rules,data,manifest):
    verify_holdout(rules, data, manifest)
    result=dict(kind='one-shot prospective validation',rules_sha256=rules['sha256'],
                dataset_sha256=data['sha256'],count=len(manifest['rows']),models={})
    for model_name,model in rules['models'].items():
        rows=[r for r in data['rows'] if r['model']==model_name and r['attitude']=='B']
        if len(rows)!=30:raise ValueError('Expected exactly 30 prospective configurations')
        outputs={};predictions={}
        for label,tree in model['outputs'].items():
            scores=score_tree(tree,rows);levels={}
            for level,cut in tree['thresholds'].items():
                preds=predicted(scores,cut)
                individual=[dict(id=r['id'],configuration=r['configuration'],label=r[label],prediction=bool(p),score=float(s)) for r,p,s in zip(rows,preds,scores)]
                levels[level]={**confusion([r[label] for r in rows],preds),
                               'cluster_bootstrap95':clustered_intervals(individual),'predictions':individual}
                predictions[(label,level)]=preds
            outputs[label]=dict(metrics=levels,score_roc=roc([r[label] for r in rows],scores),
                deployed_exclusion_enabled=tree['exclusion_enabled'])
        union={}
        for level in ('operating','notice','exceeded'):
            labels=[r['apogee_label'] or r['landing_label'] for r in rows]
            preds=predictions[('apogee_label',level)]|predictions[('landing_label',level)]
            union[level]=confusion(labels,preds)
        result['models'][model_name]=dict(outputs=outputs,any_output=union)
    result['sha256']=digest(result)
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path,default=DATA.parent/'reproduced-prospective.json')
    args=parser.parse_args()
    result=evaluate(json.loads((DATA/'rules_v2.json').read_text()),json.loads((DATA/'prospective.json').read_text()),json.loads((DATA/'prospective_inputs.json').read_text()))
    if args.output.exists() and json.loads(args.output.read_text())!=result:raise ValueError('Refusing to replace prospective evaluation with different results')
    write_json(args.output,result)
    for name,m in result['models'].items():
        for label,row in m['outputs'].items():
            print(name,label,{k:{x:y for x,y in v.items() if x in ('tp','fp','fn','tn','recall','false_positive_rate','precision')} for k,v in row['metrics'].items()})
