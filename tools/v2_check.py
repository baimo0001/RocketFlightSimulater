"""Regenerate development features only. No prospective evaluations in CI."""
import argparse
import gzip
import json
from pathlib import Path
import tempfile
from tools.rules_dataset import ROOT,verify_fingerprint,write_json
from tools.v2_validation import calculate,write_table
from tools.v2_freeze import fit
from tools.validation_design import load


def check(output,workers):
    root=ROOT/'validation/v2_release'
    rules=json.loads((root/'rules_v4.json').read_text())
    verify_fingerprint(rules)
    if rules!=json.loads((ROOT/'rocket/assets/rules_v4.json').read_text()):
        raise ValueError('Bundled rules do not match the release candidate')
    old=json.loads((root/'grouped.json').read_text())
    entries=load('development')+json.loads(gzip.decompress((root/'extension.json.gz').read_bytes()))
    if len(entries)!=720 or len({r['configuration'] for r in entries})!=120:
        raise ValueError('Incomplete development cohort')
    output.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory() as directory:
        rows=calculate(entries,Path(directory),workers)
    write_table(output/'comparison-development.csv',rows)
    trained,new=fit(rows)
    write_json(output/'comparison-grouped.json',new)
    if trained['counts']!=rules['counts']:raise ValueError('Reference labels changed')
    for output_name in rules['models']:
        for key in ('recall95','warning'):
            before=old[output_name][key]
            after=new[output_name][key]
            if (after['recall']<before['recall'] or
                    after['false_positive_rate']>before['false_positive_rate']):
                raise ValueError((output_name,key,before,after))
            print(output_name,key,after['recall'],after['false_positive_rate'])


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--output',type=Path,default=ROOT/'validation/generated-rules')
    p.add_argument('--workers',type=int,default=2)
    args=p.parse_args()
    check(args.output,args.workers)
