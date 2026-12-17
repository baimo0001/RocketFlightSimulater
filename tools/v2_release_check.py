"""V2 distribution decision, separate from the unchanged historical qualification."""
import csv
import hashlib
import math
from pathlib import Path

from tools.v2_audit import ARCHIVE, audit, check, read


def decision():
    report,_=audit()
    diag=ARCHIVE.parent/'v2_diagnostics'
    check(report==read(diag/'followup','audit'), 'Archived qualification drift')
    check(report['failed']==['duration','parabolic_control','landing_count','full_plot'] and
          set(report['unassessed'])=={'apogee_5_recall','apogee_5_false_positive_rate','landing_10_recall'},
          'Review new validation findings before releasing')
    check(report['source_changes']==['rocket/kernel.py'],'Unexpected change to a locked model')
    fingerprint=hashlib.sha256((Path(__file__).resolve().parents[1]/'rocket/kernel.py')
                               .read_bytes().replace(b'\r\n',b'\n')).hexdigest()
    for name in ('retry_arm','retry_x86'):
        check(fingerprint==read(diag/'followup',name)['kernel_sha256'],'Unreviewed solver version')
    matched=read(diag,'matched')
    tab=diag/'matched.csv'
    check(hashlib.sha256(tab.read_bytes()).hexdigest()==matched['table_sha256'],'Replay table changed')
    with tab.open(encoding='utf-8-sig') as stream:
        rows=list(csv.DictReader(stream))
    dt=sorted(abs(float(x['matched_delta_s'])) for x in rows)
    check(len(rows)==len({x['id'] for x in rows})==120 and all(map(math.isfinite,dt)),
          'Incomplete deployment replay')
    p95=dt[113]+.05*(dt[114]-dt[113])
    check(abs(p95-matched['all']['matched']['p95'])<1.e-12 and p95<=.05,'Replay P95 failed')
    coverage=read(diag,'coverage')['rows']
    check(len(coverage)==4 and all(x['all_21']['intersects'] and x['all_21']['n']==10500 for x in coverage),
          'Pooled calibration review required')
    for table in ('standard_parity','standard_same_binary'):
        data=read(diag/'followup',table)
        check(data['n']==1000 and data['revised_pass'] and not data['violations'],table)
    check(read(diag/'followup','standard_same_binary')['exact_rows']==1000,'Repeatability failed')
    notes=(Path(__file__).resolve().parents[1]/'docs/releases/v2.0.0.md').read_text(encoding='utf8')
    for warning in ('落点精度未经实飞验证','1.968','93.87%','5.87%','负载','原判定'):
        check(warning in notes,'Missing release limitation '+warning)
    print('Historical qualification remains unmet:',report['failed'],report['unassessed'])
    print('Distribution review passed. Matched descent P95 (s)',p95)


if __name__=='__main__':
    decision()
