"""Offline import/comparison of native OpenRocket fixtures, no Java required."""
import argparse
import hashlib
import json
from pathlib import Path
from rocket.ork_import import import_ork
from rocket.ork_compare import compare_project


def evaluate(directory):
    manifest=json.loads((directory/'manifest.json').read_text())
    results=[]
    for item in manifest['fixtures']:
        path=directory/item['file']
        if hashlib.sha256(path.read_bytes()).hexdigest()!=item['sha256']:
            raise ValueError('Fixture checksum changed: '+item['file'])
        imported=import_ork(path,motor_directories=[(directory/item['motor_file']).parent])
        supported=imported['project'] is not None
        if supported != item['supported']:
            raise ValueError('Unexpected support result: '+item['case']+' '+json.dumps(imported['report'],ensure_ascii=False))
        row=dict(case=item['case'],supported=supported,source_sha256=item['sha256'],compatibility=imported['report'])
        if supported:
            result=compare_project(imported['project'])
            row.update(metrics=result['metrics'],altitude_rmse_m=result['altitude_rmse_m'],overlap_s=result['overlap_s'])
        results.append(row)
        print(item['case'], 'supported' if supported else 'rejected',flush=True)
    return dict(openrocket_version=manifest['openrocket_version'],rows=results)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixtures',type=Path,default=Path('tests/fixtures/ork'))
    parser.add_argument('--output',type=Path,required=True,help='Explicit output; CI never rewrites the baseline')
    args=parser.parse_args();args.output.write_text(json.dumps(evaluate(args.fixtures),ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')

