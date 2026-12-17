"""Create fresh app-side snapshots while preserving every archived OR measurement."""
import csv
import json
from pathlib import Path
from tools.rules_dataset import ROOT,write_json
from rocket.ork_import import import_ork
from rocket.ork_compare import compare_project

FIX=ROOT/'tests/fixtures/ork'


def comparisons():
    original=json.loads((FIX/'baseline-comparison.json').read_text())['rows']
    rows={}
    for fixture in json.loads((FIX/'manifest.json').read_text())['fixtures']:
        if not fixture['supported']:continue
        case=fixture['case']
        p=import_ork(FIX/fixture['file'],motor_directories=[FIX/case])['project']
        current=compare_project(p)
        archived=next(r for r in original if r['case']==case)
        for old,new in zip(archived['metrics'],current['metrics'],strict=True):
            if old['openrocket']!=new['openrocket'] or old['metric']!=new['metric']:
                raise ValueError('Native flight data changed')
        rows[case]=dict(app={r['metric']:r['app'] for r in current['metrics']},
                        altitude_rmse_m=current['altitude_rmse_m'])
    return rows


if __name__=='__main__':write_json(FIX/'continuous-app.json',comparisons())
