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
    folder=diag/'distribution'
    previous=(folder/'kernel_before_ballistic.py.txt').read_bytes().replace(b'\r\n',b'\n')
    with (ARCHIVE/'arm64_1000.csv').open(encoding='utf-8-sig') as stream:
        subset={int(r['index']):r for r in csv.DictReader(stream) if r['physics']=='openrocket23'
                and r['status']=='landed' and 'deployment' not in r['order']}
    check(len(subset)==28 and 221 in subset,'Missing ballistic controls')
    outputs=[]
    for arch,cpu in [('arm','arm64'),('x86','x86_64')]:
        check(hashlib.sha256(previous).hexdigest()==read(diag/'followup','retry_'+arch)['kernel_sha256'],
              'Unexpected change to archived retry solver')
        test=read(folder,'ballistic_'+arch)
        check(fingerprint==test['kernel_sha256'] and test['architecture']==cpu,'Unreviewed solver version')
        result={r['index']:r for r in test['rows']}
        check(len(test['rows'])==len(subset) and result.keys()==subset.keys(),'Ballistic controls changed')
        for i,r in result.items():
            mm=1000*math.hypot(*(r[k]-float(subset[i][k]) for k in ('east_m','north_m')))
            check(mm<=1 and abs(mm-r['reference_distance_mm'])<1e-9 and
                  0<=r['fine_distance_mm']<=1 and 0<=r['fine_time_ms']<=1 and
                  0<=r['peak_delta_m']<=1e-9,'Ballistic check failed')
        outputs.append(result)
    check(all(math.hypot(*(outputs[0][i][k]-outputs[1][i][k] for k in ('east_m','north_m')))<=.001
              for i in subset),'Ballistic platform difference')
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
