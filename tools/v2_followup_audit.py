"""Read-only checks for the follow-up package. Does not rerun the holdout."""
from collections import Counter
import hashlib
from pathlib import Path

from tools.v2_audit import ARCHIVE, audit, check, read
from tools.v2_notice_rates import summarize, pairs_from_row
from rocket.notice_rates import flags, band
from tools.v2_parity import read as records
from tools.v2_standard_gust import analyze


def check_rates(folder):
    rows=records(folder/'notices.csv')
    original=records(ARCHIVE/'development.csv')
    for r,old in zip(rows,original,strict=True):
        check(r['id']==old['id'] and r['compatible_sha256']==old['input_sha256'],'Development ID mismatch')
        for key in ('apogee_m','east_m','north_m'):
            check(float(r['compatible_'+key])==float(old[key]), 'Wrong stored primary comparison')
    for primary,suffix in [(False,''),(True,'_primary')]:
        name='notice_rates'+suffix
        result,table=summarize(folder/'notices.csv',primary)
        saved=read(folder,name)
        check(saved['rows_sha256']==result['rows_sha256'],'Notice input hash mismatch')
        for row,stored in zip(table,records(folder/(name+'.csv')),strict=True):
            for key,x in row.items():
                if key in ('ci95_lower','ci95_upper','rate') and x is not None:
                    check(abs(float(stored[key])-x)<1.e-12,'Rate or interval mismatch')
                else:
                    check(stored[key]==('' if x is None else str(x)),'Notice CSV mismatch')
        for obs,ref in zip(result['by_mode'],saved['by_mode'],strict=True):
            check(obs['mode']==ref['mode'],'Profile mismatch')
            for a,b in zip(obs['rates'],ref['rates'],strict=True):
                check(a['band']==b['band'] and a['n']==b['n'],'Band mismatch')
                for k in a.keys()-{'n','band'}:
                    for metric,v in a[k].items():
                        u=b[k][metric]
                        check(v==u or (v is not None and u is not None and abs(v-u)<1.e-12),'Notice JSON mismatch')
    sets=[]
    for profile in ('standard','openrocket23'):
        state=[flags(pairs_from_row(r,profile)) for r in rows]
        check(all(None not in x.values() for x in state),'Unexpected missing pair')
        check(not any(x['profile_height'] and not x['profile_position'] for x in state),'Overlap changed')
        sets.append({r['id'] for r,x in zip(rows,state,strict=True) if x['any']})
    check(sets[0]==sets[1] and len(sets[0])==406,'Notice union mismatch')
    check(sum(band(float(r['rail_exit_alpha_deg']))!=band(float(r['compat_angle_deg'])) for r in rows)==6,
          'Wrong count of cases changing bins')
    return len(rows)


def check_standard(folder):
    result,table=analyze(folder/'standard_arm.csv',folder/'standard_x86.csv')
    saved=read(folder,'standard_parity')
    for k in ('same_status','same_events','original_rows_outside','rows_outside','revised_pass',
              'violations','inputs_sha256','identical_outputs'):
        check(result[k]==saved[k],'Parity result mismatch: '+k)
    for a,b in zip(table,records(folder/'standard_parity.csv'),strict=True):
        for k,v in a.items():
            if v is None:
                check(not b[k],'Missing value mismatch')
            elif isinstance(v,float):
                check(abs(v-float(b[k]))<1.e-14,'Numeric delta mismatch')
            else:
                check(str(v)==b[k],'Parity row mismatch')
    for arch in ('arm','x86'):
        full=records(folder/f'standard_{arch}.csv')
        info=read(folder,'standard_'+arch)
        check(info['counts']==Counter(r['status'] for r in full) and
              info['attempted']==info['distinct']==1000 and not info['errors'],'Unexpected failed fixture')
        repeat=read(folder,'retry_'+arch)
        check(repeat['current']['result']['result_sha256']==full[444]['result_sha256'],'Case 444 drift')
        # This replay predates the compatibility free-descent change. Check
        # its actual source and also require a reviewed live kernel.
        prior=folder.parent/'distribution'/'kernel_before_ballistic.py.txt'
        prior_hash=hashlib.sha256(prior.read_bytes().replace(b'\r\n',b'\n')).hexdigest()
        check(prior_hash==repeat['kernel_sha256'],'Case 444 kernel archive drift')
        live=Path(__file__).resolve().parents[1]/'rocket/kernel.py'
        current=hashlib.sha256(live.read_bytes().replace(b'\r\n',b'\n')).hexdigest()
        check(current==read(folder.parent/'distribution','ballistic_'+arch)['kernel_sha256'],
              'Live kernel differs from the ballistic descent checks')
    return result['rows_outside']


def main():
    folder=ARCHIVE.parent/'v2_diagnostics'/'followup'
    original=read(folder/'original','audit')
    current,_=audit()
    check(current['source_changes']==['rocket/kernel.py'],'Unaccounted change in code')
    check({k:v for k,v in current.items() if k!='source_changes'}==original,'Original verdict changed')
    check(current==read(folder,'audit'),'Mismatch in recorded release decision')
    n=check_rates(folder)
    outside=check_standard(folder)
    print(f'Archive consistent. Standard gust cases outside tolerance {outside}/1000. '
          f'Development comparisons {n}. Historical audit remains blocked.')


if __name__=='__main__':
    main()
