"""Depth-two CART with nested leave-one-configuration-out threshold selection.

The estimator has fixed depth=2/minimum leaf=5 and no hyperparameter search.
Outer configuration labels never select thresholds or imputations.
"""
import argparse
import json
import math
from pathlib import Path
import numpy as np
from scipy.stats import rankdata
from tools.rules_dataset import DATA, FEATURES, digest, write_json, verify_fingerprint


def wilson(successes, total):
    if not total:return None
    z=1.959963984540054;p=successes/total;den=1+z*z/total
    center=(p+z*z/(2*total))/den
    half=z*math.sqrt(p*(1-p)/total+z*z/(4*total*total))/den
    return [max(0.,center-half),min(1.,center+half)]


def confusion(labels, predictions):
    y=np.asarray(labels,bool);p=np.asarray(predictions,bool)
    tp=int(np.sum(y&p));fp=int(np.sum(~y&p));fn=int(np.sum(y&~p));tn=int(np.sum(~y&~p))
    return dict(tp=tp,fp=fp,fn=fn,tn=tn,recall=tp/(tp+fn) if tp+fn else None,
                false_positive_rate=fp/(fp+tn) if fp+tn else None,
                precision=tp/(tp+fp) if tp+fp else None,
                recall_wilson95=wilson(tp,tp+fn),false_positive_rate_wilson95=wilson(fp,fp+tn),
                precision_wilson95=wilson(tp,tp+fp))


def roc(labels, scores):
    y=np.asarray(labels,bool);s=np.asarray(scores,float);pos=int(y.sum());neg=len(y)-pos
    if not pos or not neg:return dict(auc=None,points=[],positives=pos,negatives=neg)
    auc=(rankdata(s)[y].sum()-pos*(pos+1)/2)/(pos*neg)
    cuts=np.r_[np.nextafter(s.max(),math.inf),np.unique(s)[::-1]]
    points=[dict(threshold=float(t),tpr=float(np.mean(s[y]>=t)),fpr=float(np.mean(s[~y]>=t))) for t in cuts]
    return dict(auc=float(auc),points=points,positives=pos,negatives=neg)


def quantize(feature,value):
    if not math.isfinite(value):return value
    places=2 if feature.endswith('_cal') else 1 if feature.endswith('_deg') else 8
    return round(round(float(value),10),places)


def fit_tree(matrix, labels, groups, min_groups=2, minimum_gain=1.e-5):
    x=np.array(matrix,float,copy=True);y=np.asarray(labels,bool)
    groups=np.asarray(groups)
    if len(groups)!=len(y) or min_groups<1:raise ValueError('Invalid configuration groups')
    for i,k in enumerate(FEATURES):
        x[:,i]=[quantize(k,v) for v in x[:,i]]
    medians=[float(np.median(col[np.isfinite(col)])) if np.isfinite(col).any() else 0. for col in x.T]
    for i,m in enumerate(medians):x[~np.isfinite(x[:,i]),i]=m
    def build(indices,depth):
        n=len(indices);positives=int(y[indices].sum())
        node=dict(n=n,groups=len(set(groups[indices])),positives=positives,score=(positives+1)/(n+2))
        if depth==2 or n<10 or positives in (0,n):return node
        best=None;impurity=2*positives*(n-positives)/n
        for feature in range(x.shape[1]):
            order=indices[np.argsort(x[indices,feature],kind='stable')]
            values=x[order,feature];cumulative=np.cumsum(y[order])
            for cut in np.flatnonzero(values[1:]>values[:-1])+1:
                if cut<5 or n-cut<5:continue
                if min(len(set(groups[order[:cut]])),len(set(groups[order[cut:]])))<min_groups:continue
                left=int(cumulative[cut-1]);right=positives-left
                loss=2*left*(cut-left)/cut+2*right*(n-cut-right)/(n-cut)
                threshold=float(values[cut-1]+(values[cut]-values[cut-1])/2)
                candidate=(float(loss),feature,threshold)
                if best is None or candidate<best[0]:best=(candidate,order[:cut],order[cut:])
        if best is None or best[0][0]>=impurity-minimum_gain*n:return node
        (_,feature,threshold),left,right=best
        node.update(feature=FEATURES[feature],threshold=threshold,left=build(left,depth+1),right=build(right,depth+1))
        return node
    return dict(medians=dict(zip(FEATURES,medians)),tree=build(np.arange(len(y)),0),depth=2,minimum_leaf=5,
                minimum_groups=min_groups,minimum_gain=minimum_gain,quantized=True)


def score_tree(model, rows):
    def one(row):
        node=model['tree']
        while 'feature' in node:
            key=node['feature'];value=row.get(key)
            if value is None or not math.isfinite(value):value=model['medians'][key]
            if model.get('quantized'):value=quantize(key,value)
            node=node['left' if value<=node['threshold'] else 'right']
        return node['score']
    return np.array([one(row) for row in rows])


def matrix(rows):
    return np.array([[r.get(k) if r.get(k) is not None else np.nan for k in FEATURES] for r in rows])


def grouped_scores(rows,label):
    groups=sorted({r['configuration'] for r in rows});scores=np.zeros(len(rows))
    for group in groups:
        train=[r for r in rows if r['configuration']!=group]
        test=[i for i,r in enumerate(rows) if r['configuration']==group]
        if not train:raise ValueError('Need at least two independent configurations')
        tree=fit_tree(matrix(train),[r[label] for r in train],[r['configuration'] for r in train])
        scores[test]=score_tree(tree,[rows[i] for i in test])
    return scores


def select_threshold(labels,scores,kind):
    y=np.asarray(labels,bool);scores=np.asarray(scores,float)
    if not y.any():return None
    candidates=[]
    for threshold in np.unique(scores):
        c=confusion(y,scores>=threshold)
        if kind in ('notice','operating'):
            target=.98 if kind=='notice' else .95
            if c['recall']>=target:
                candidates.append(((c['fp'],-c['tp'],-float(threshold)),float(threshold)))
        elif c['precision'] is not None and c['precision']>=.90:
            candidates.append(((-c['tp'],c['fp'],-float(threshold)),float(threshold)))
    return min(candidates)[1] if candidates else None


def predicted(scores,threshold):
    return np.asarray(scores)>=threshold if threshold is not None else np.zeros(len(scores),bool)


def paths(tree,prefix=()):
    if 'feature' not in tree:return [dict(conditions=list(prefix),score=tree['score'],n=tree['n'],positives=tree['positives'])]
    key=tree['feature'];cut=tree['threshold']
    return paths(tree['left'],(*prefix,dict(feature=key,operator='<=',threshold=cut)))+paths(tree['right'],(*prefix,dict(feature=key,operator='>',threshold=cut)))


def fit_output(rows,label):
    groups=sorted({r['configuration'] for r in rows});folds=[];outer=[]
    for group in groups:
        training=[r for r in rows if r['configuration']!=group]
        testing=[r for r in rows if r['configuration']==group]
        inner=grouped_scores(training,label)
        thresholds={kind:select_threshold([r[label] for r in training],inner,kind) for kind in ('operating','notice','exceeded')}
        model=fit_tree(matrix(training),[r[label] for r in training],[r['configuration'] for r in training]);scores=score_tree(model,testing)
        folds.append(dict(held_out=group,training_configurations=sorted({r['configuration'] for r in training}),thresholds=thresholds))
        for row,score in zip(testing,scores):
            outer.append(dict(id=row['id'],configuration=group,label=row[label],score=float(score),
                **{kind:bool(predicted([score],threshold)[0]) for kind,threshold in thresholds.items()}))
    outer.sort(key=lambda r:r['id'])
    oof=grouped_scores(rows,label)
    thresholds={kind:select_threshold([r[label] for r in rows],oof,kind) for kind in ('operating','notice','exceeded')}
    model=fit_tree(matrix(rows),[r[label] for r in rows],[r['configuration'] for r in rows])
    metrics={kind:confusion([r['label'] for r in outer],[r[kind] for r in outer]) for kind in thresholds}
    # Precision gating uses OUTER predictions, never in-sample leaves.
    precision=metrics['exceeded']['precision']
    eligible=precision is not None and precision>=.90
    model.update(label=label,thresholds=thresholds,exclusion_enabled=eligible,
                 exclusion_basis='nested leave-one-configuration-out precision >= 0.90',
                 positives=sum(r[label] for r in rows),
                 positive_configurations=sorted({r['configuration'] for r in rows if r[label]}),
                 notice_target_met=metrics['notice']['recall'] is not None and metrics['notice']['recall']>=.98,
                 nested_metrics=metrics,category='error_warning',
                 levels=dict(notice=dict(severity='warning',target_recall=.98),
                             exceeded=dict(severity='fail',target_precision=.90)),
                 paths=paths(model['tree']))
    univariate={}
    x=matrix(rows)
    for index,key in enumerate(FEATURES):
        mask=np.isfinite(x[:,index]);y=np.array([r[label] for r in rows])[mask]
        univariate[key]=dict(available=int(mask.sum()),increasing=roc(y,x[mask,index]),decreasing=roc(y,-x[mask,index]))
    return model,dict(nested_metrics=metrics,outer_predictions=outer,folds=folds,
        grouped_score_roc=roc([r['label'] for r in outer],[r['score'] for r in outer]),
        univariate_roc=univariate,final_threshold_selection_oof=list(map(float,oof)))


def fit(data,output):
    verify_fingerprint(data)
    rules=dict(version=2,features=list(FEATURES),feature_version='accepted-midpoint-linear-crossing-v1',
        dataset_sha256=data['sha256'],inputs_sha256=data['input_sha256'],physics=data['physics'],
        estimator='CART depth=2, min_leaf=5; Laplace leaf score; nested LOCO thresholds',models={})
    report=dict(dataset_sha256=data['sha256'],evaluation='Nested leave-one-configuration-out; scope/safety rules excluded',models={})
    for name in data['models']:
        if name not in ('legacy','crossflow'):continue
        rows=[r for r in data['rows'] if r['model']==name and r['attitude']=='B']
        if len(rows)!=90:raise ValueError('Expected the frozen 90 training cases')
        bounds={key:[min(r[key] for r in rows if r.get(key) is not None),max(r[key] for r in rows if r.get(key) is not None)] for key in FEATURES}
        model_rules=dict(attitude='B',outputs={},training_bounds=bounds);results={}
        for label in ('apogee_label','landing_label'):
            fitted,result=fit_output(rows,label);model_rules['outputs'][label]=fitted;results[label]=result
        rules['models'][name]=model_rules;report['models'][name]=results
        print(name,{k:v['nested_metrics'] for k,v in results.items()},flush=True)
    rules['sha256']=digest(rules)
    write_json(output/'rules_v2.json',rules);write_json(output/'evaluation.json',report)
    plot(report,output)
    return rules,report


def plot(report,output):
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    for model,outputs in report['models'].items():
        fig=Figure(figsize=(12,9),layout='constrained');FigureCanvasAgg(fig);axes=fig.subplots(2,2)
        for row,(label,result) in enumerate(outputs.items()):
            ax=axes[row,0]
            for key,data in result['univariate_roc'].items():
                curve=data['increasing'];points=curve['points']
                if points:ax.plot([p['fpr'] for p in points],[p['tpr'] for p in points],label=f"{key}: {curve['auc']:.2f}",alpha=.7)
            ax.plot([0,1],[0,1],'--',color='grey');ax.set(title=label+' / univariate',xlabel='False positive rate',ylabel='Recall')
            if ax.lines:ax.legend(fontsize=6)
            ax=axes[row,1];points=result['grouped_score_roc']['points']
            if points:ax.plot([p['fpr'] for p in points],[p['tpr'] for p in points],label='Outer held-out scores')
            for level,metric in result['nested_metrics'].items():
                if metric['recall'] is not None and metric['false_positive_rate'] is not None:
                    ax.scatter(metric['false_positive_rate'],metric['recall'],label=level)
            ax.axvline(.1,linestyle=':',color='grey');ax.axhline(.95,linestyle=':',color='grey')
            ax.set(title=model+' / nested LOCO',xlabel='False positive rate',ylabel='Recall',xlim=(-.02,1.02),ylim=(-.02,1.02))
            if points:ax.legend(fontsize=8)
        fig.savefig(output/f'roc_{model}.png',dpi=150)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--data',type=Path,default=DATA/'paired.json')
    parser.add_argument('--output',type=Path,default=DATA.parent/'reproduced-fit')
    args=parser.parse_args();fit(json.loads(args.data.read_text()),args.output)
