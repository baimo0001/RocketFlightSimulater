"""Check predeclared targets independently of software regression tests.

This reads archived results. It never trains, tunes, or re-scores a holdout.
A non-zero return is expected while any scientific target remains open.
"""
import argparse
import json
from pathlib import Path

from tools.rules_dataset import ROOT, digest, verify_fingerprint, write_json
from tools.validation_design import DEST

REVIEW=ROOT/'validation/review'


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def metrics():
    result=read(DEST/'prospective_metrics.json')
    frozen=read(DEST/'frozen.json')
    for doc in (result,frozen):verify_fingerprint(doc)
    if result['sha256_rules']!=frozen['sha256']:
        raise ValueError('Results do not correspond to this freeze')
    return result


def evidence():
    result=metrics()
    development=read(DEST/'grouped_metrics.json')
    proof=dict(rules_sha256=result['sha256_rules'],assessment_sha256=result['sha256'],
               grouped_sha256=digest(development),threshold=.90,outputs={})
    for label,rows in result['assessed_only'].items():
        hard=rows['exceeded']
        cv=development[label]['exceeded']
        proof['outputs'][label]=dict(tp=hard['tp'],fp=hard['fp'],grouped_precision=cv['precision'],
            enabled=all((x['precision'] or 0.)>=proof['threshold'] for x in (cv,hard)))
    proof['sha256']=digest(proof)
    return proof


def checks():
    stats=read(REVIEW/'statistics.json')
    pairs=read(REVIEW/'paired_metrics.json')
    cards=read(REVIEW/'flight_cards.json')
    verify_fingerprint(cards)
    groups=read(DEST/'grouped_metrics.json')
    results=metrics()
    checks={}
    for k in ('noise','parabolic_control'):
        checks[k]=all(row['trials']>=500 and .93<=row['coverage']<=.97 and abs(row['relative_bias'])<.2
                      for row in stats[k]) and len(stats[k])==4
    for key,row in stats['ellipse'].items():
        checks['coverage_'+key]=row['repetitions']>=4096 and .945<=row['coverage']<=.955
    for k,cohort in pairs.items():
        checks['crossflow_'+k]=all(v['both']['median']<=v['base']['median'] and
            v['both']['p95']<=v['base']['p95'] and v['both']['worse_by_over_1pp']==0
            for v in cohort.values())
    for k,results_for_output in results['assessed_only'].items():
        for scope,sample in [('grouped',groups[k]),('prospective',results_for_output)]:
            notice=sample['warning']
            checks[k+'_'+scope+'_primary']=notice['recall']>=.95 and notice['false_positive_rate']<.10
            checks[k+'_'+scope+'_notice_recall']=notice['recall']>=.98
            checks[k+'_'+scope+'_high_precision']=sample['exceeded']['precision']>=.90
    checks['public_replays']=sum(c['kind']=='ascent' for c in cards['cards'])>=12
    checks['recorded_landings']=sum(c['confirmed_landing'] for c in cards['cards'])>=5
    checks['landing_pit']=cards['pit_summary']['n']>=5
    return checks


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--export-evidence',action='store_true')
    args=parser.parse_args()
    if args.export_evidence:
        path=ROOT/'rocket/assets/rules_v3_evidence.json'
        proof=evidence()
        if path.exists() and read(path)!=proof:raise FileExistsError('Evidence changed')
        write_json(path,proof)
    status=checks()
    for name,passed in status.items():print('PASS' if passed else 'OPEN',name)
    return int(not all(status.values()))


if __name__=='__main__':raise SystemExit(main())
