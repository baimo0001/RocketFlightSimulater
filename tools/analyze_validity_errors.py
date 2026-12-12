"""Attribute the 90-case false positives without changing production rules."""
import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import numpy as np
from rocket.launch_rules import legacy_profile as default_profile, evaluate_rules


def confusion(bad, predicted):
    bad=np.asarray(bad,dtype=bool);predicted=np.asarray(predicted,dtype=bool)
    tp,fp=int(np.sum(bad&predicted)),int(np.sum(~bad&predicted))
    positives,negatives=int(np.sum(bad)),int(np.sum(~bad))
    return dict(true_positive=tp,false_negative=positives-tp,false_positive=fp,true_negative=negatives-fp,
        recall=tp/positives if positives else None,false_positive_rate=fp/negatives if negatives else None,
        false_discovery_rate=fp/(tp+fp) if tp+fp else None)


def analyze(rows):
    profile=default_profile();bad=np.array([r['error']>=.05 for r in rows])
    flags=[{c['id'] for c in evaluate_rules(r,profile) if c['category']=='validity' and c['severity']=='fail'} for r in rows]
    predicted=np.array([bool(f) for f in flags]);ids=sorted(set().union(*flags))
    attributed=[]
    for key in ids:
        active=np.array([key in f for f in flags]);only=np.array([f=={key} for f in flags])
        removed=confusion(bad,[bool(f-{key}) for f in flags])
        attributed.append(dict(rule=key,alone=confusion(bad,active),exclusive_true_positive=int(np.sum(only&bad)),
            exclusive_false_positive=int(np.sum(only&~bad)),without_rule=removed))
    groups=[]
    for field in ('wind_m_s','mode','case'):
        for value in sorted({r[field] for r in rows}):
            mask=np.array([r[field]==value for r in rows])
            groups.append(dict(field=field,value=value,count=int(mask.sum()),**confusion(bad[mask],predicted[mask])))
    false_positives=[dict(r,triggered_rules=sorted(f)) for r,f,b in zip(rows,flags,bad) if f and not b]
    overlap=Counter('+'.join(r['triggered_rules']) for r in false_positives)
    error_sensitivity=[dict(label_threshold=cut,**confusion([r['error']>=cut for r in rows],predicted))
                       for cut in (.03,.04,.05,.06,.07,.10)]
    angle_valid=np.array([r.get('max_alpha_deg') is not None for r in rows])
    old_angle=np.array([r.get('max_alpha_deg') is not None and r['max_alpha_deg']>10 for r in rows])
    envelopes={}
    for name,mask in (('high_difference',bad),('low_difference',~bad)):
        envelopes[name]={}
        for key in ('max_alpha_deg','max_alpha_dynamic_pressure_pa','max_mach','rail_exit_speed_m_s','rail_exit_wind_speed_ratio'):
            values=[r[key] for r,m in zip(rows,mask) if m and r.get(key) is not None]
            envelopes[name][key]=dict(minimum=min(values),median=float(np.median(values)),maximum=max(values))
    return dict(sample_count=len(rows),positive_definition='max of three relative differences >= 0.05',
        evaluation='Same 90 cases used to fit thresholds; software comparison labels, not observed flight errors or safety outcomes.',
        confusion=confusion(bad,predicted),rule_attribution=attributed,false_positive_rule_combinations=dict(overlap),
        groups=groups,error_label_sensitivity=error_sensitivity,envelopes=envelopes,
        legacy_10_degree_angle=dict(available=int(angle_valid.sum()),**confusion(bad,old_angle)),
        false_positives=false_positives,
        rows=[dict(r,flagged=bool(f),triggered_rules=sorted(f),label='high' if b else 'low',
                   outcome='TP' if f and b else 'FP' if f else 'FN' if b else 'TN') for r,f,b in zip(rows,flags,bad)])


def write(source, output):
    payload=json.loads(source.read_text(encoding='utf-8'));rows=payload['rows']
    report=analyze(rows);report['input_sha256']=hashlib.sha256(source.read_bytes()).hexdigest()
    output.mkdir(parents=True,exist_ok=True)
    (output/'validity-error-analysis.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    keys=('case','mode','wind_m_s','max_alpha_deg','max_alpha_dynamic_pressure_pa','rail_exit_speed_m_s',
          'rail_exit_wind_speed_ratio','max_mach','apogee_error','time_error','distance_error','error','flagged','outcome','triggered_rules')
    with (output/'validity-error-analysis.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=keys,extrasaction='ignore');writer.writeheader()
        writer.writerows({**r,'triggered_rules':';'.join(r['triggered_rules'])} for r in report['rows'])
    from rocket.report import _figure_class
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    fig=_figure_class()(figsize=(10,4.8),layout='constrained');FigureCanvasAgg(fig);axes=fig.subplots(1,2)
    for ax,key,xlabel in zip(axes,('rail_exit_wind_speed_ratio','max_mach'),('离轨风速 / 地速','最大马赫数')):
        for outcome,label,color,marker in (('TP','高差异、已标出','#c25722','^'),('FP','低差异、误报','#b53333','x'),('TN','低差异、未标出','#28748a','o')):
            selected=[r for r in report['rows'] if r['outcome']==outcome and r.get(key) is not None]
            ax.scatter([r[key] for r in selected],[100*r['error'] for r in selected],s=32,label=label,color=color,marker=marker,alpha=.7)
        boundary=.41804110801866595 if key=='rail_exit_wind_speed_ratio' else .8
        ax.axvline(boundary,color='#555',linestyle=':');ax.axhline(5,color='#555',linestyle='--')
        ax.set(xlabel=xlabel,ylabel='三项相对差的最大值 / %');ax.grid(alpha=.2)
    axes[0].legend(fontsize=8);fig.savefig(output/'validity-error-analysis.png',dpi=150);fig.clear()
    print(json.dumps({k:report[k] for k in ('confusion','rule_attribution','false_positive_rule_combinations','legacy_10_degree_angle')},ensure_ascii=False,indent=2))
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,default=Path('docs/validation/validity-envelope.json'))
    parser.add_argument('--output',type=Path,default=Path('docs/validation'))
    args=parser.parse_args();write(args.source,args.output)
