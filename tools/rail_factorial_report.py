"""Make an offline comparison page and a verification bundle from the cached factorial study."""
import argparse
import csv
import json
import zipfile
from pathlib import Path
import numpy as np

from tools.rail_coefficients import require,csvfile,sha,HERE
from tools.rail_factorial import CODES


def checked_intervals(out,root):
    verify=[]
    for file in sorted((root/'111').glob('*.json')):
        r=json.loads(file.read_text())
        if r['alpha_exit_deg']>=12:continue
        with np.load(file.with_suffix('.npz')) as data:
            y=data['states']
        with np.load(root/'110'/(file.stem+'.npz')) as data:
            z=data['states']
        def powered(a):
            return a[(a[:,0]>=r['t_exit'])&(a[:,0]<=r['t_burnout'])]
        require(np.array_equal(powered(y),powered(z)),r['id'],'boost changed')
        sel=(y[:,0]>=r['t_burnout'])&(y[:,0]<r['t_deploy'])&(y[:,7]>45)&(y[:,8]<.05)
        dt=y[sel,0]-r['t_apogee']
        verify.append(dict(id=r['id'],alpha_exit_deg=r['alpha_exit_deg'],equal_powered_samples=len(powered(y)),
                           before_peak=int(sum(dt<0)),at_or_after_peak=int(sum(dt>=0)),
                           first_rel_peak_s=min(dt) if len(dt) else None,last_rel_peak_s=max(dt) if len(dt) else None))
    require(len(verify)==57 and sum(r['first_rel_peak_s'] is not None for r in verify)==52,'low angle checks')
    csvfile(out/'低攻角低马赫时序核对.csv',verify)


def build(out,root):
    def read(name):
        with (out/(name+'.csv')).open(encoding='utf-8-sig') as stream:
            return list(csv.DictReader(stream))
    checks=json.loads((out/'结果校验.json').read_text())
    require(checks['input_matches']==checks['landing_matches']==checks['path_matches']==1600,'factorial')
    require(checks['repro_m']==checks['repro_height_m']==0.,'repro')
    checked_intervals(out,root)
    rows=read('逐工况八组对照')
    rows=[{k:(v if k in ('config','id') else float(v)) for k,v in r.items()} for r in rows]
    low=[r for r in rows if r['alpha_exit_deg']<12.]
    require(len(low)==57 and all(r['pct_000']>r['baseline_pct'] and abs(r['pct_100'])<abs(r['pct_000'])
            for r in low),'small-angle signs')
    require(all(r['pct_'+on]<r['pct_'+off] for r in low for off,on in zip(CODES[:4],CODES[4:])), 'paired D')
    groups=read('分组与总体')
    require([int(r['joint_within1']) for r in groups if r['mode']=='DFM_111']==[154,57,58,20,19,0,0], 'joint counts')
    require(sum(r['full_vec_pct']>5 for r in rows)==3, 'tail')
    cfg=[]
    for key in sorted(set(r['config'] for r in low)):
        cases=[r for r in low if r['config']==key]
        cfg.append(dict(config=key,n=len(cases),**{f+'signed_pp':np.mean([r['signed_'+f+'_pp'] for r in cases])
                                                 for f in ['D','F','M']}))
    csvfile(out/'低攻角分构型效应.csv',cfg)
    pl=dict(rows=rows,groups=groups,effects=read('因子效应与交互'))
    template=(HERE/'rail_factorial.html').read_text()
    (out/'同状态质量核对与三开关实验.html').write_text(template.replace('__DATA__',json.dumps(pl,ensure_ascii=False,allow_nan=False)))


def package(out):
    files={p.name:p for p in sorted(out.iterdir()) if p.is_file() and p.suffix in ('.html','.png','.csv','.md','.json','.gz')}
    for f in [HERE/'RailReferenceAudit.java',HERE/'rail_mass_audit.py',HERE/'rail_factorial.py',
              HERE/'rail_factorial_summary.py',HERE/'rail_factorial_report.py',HERE/'rail_factorial.html',
              HERE.parent/'tests'/'test_rail_factorial.py']:
        files[str(f.relative_to(HERE.parent))]=f
    with zipfile.ZipFile(out.parent/'三开关实验_数据与代码.zip','w',zipfile.ZIP_DEFLATED,compresslevel=5) as f:
        for name,path in files.items():
            f.write(path,name,compress_type=zipfile.ZIP_STORED if path.suffix in ('.gz','.png') else zipfile.ZIP_DEFLATED)
        f.writestr('SHA256.txt',''.join(sha(p)+'  '+k+'\n' for k,p in files.items()))


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--root',type=Path,required=True)
    p.add_argument('--package',action='store_true')
    opts=p.parse_args()
    build(opts.out,opts.root)
    if opts.package:package(opts.out)

