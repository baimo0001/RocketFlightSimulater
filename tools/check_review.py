"""Recompute the whole development cohort in CI. Never rescore the holdout."""
import argparse
import json
from pathlib import Path
import tempfile
from rocket.risk import frozen_rules
from tools.fit_review import build,confusion,read,LABELS
from tools.review_features import generate,join,table
from tools.rules_dataset import digest,verify_fingerprint,write_json
from tools.validation_design import DEST


def enforce(result,expected):
    for key,sign in [('recall',1),('false_positive_rate',-1)]:
        old,new=expected[key],result[key]
        if old is not None and (new is None or sign*(new-old)<-1.e-12):
            raise AssertionError(f'{key} regressed from {old} to {new}')


def check(output,workers):
    rules=frozen_rules()
    verify_fingerprint(rules)
    original=read(DEST/'development.csv')
    if rules!=json.loads((DEST/'frozen.json').read_text()) or rules['development_sha256']!=digest(original):
        raise ValueError('Frozen development data or runtime model changed')
    with tempfile.TemporaryDirectory() as cache:
        rows=join('development',generate('development',workers,Path(cache)))
    table(output/'development.csv',rows)
    source=read(output/'development.csv')
    expected=json.loads((DEST/'grouped_metrics.json').read_text())
    _,grouped=build(source)
    results={}
    for label in LABELS:
        results[label]={key:confusion([r[label] for r in source],grouped[label][key])
                        for key in ('warning','exceeded','recall95')}
    write_json(output/'grouped_metrics.json',results)
    for label in LABELS:
        for key,result in results[label].items():
            print(label,key,result['recall'],result['false_positive_rate'],flush=True)
            enforce(result,expected[label][key])


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--workers',type=int,default=3)
    parser.add_argument('--output',type=Path,default=Path('validation/generated-rules'))
    args=parser.parse_args()
    check(args.output,args.workers)
