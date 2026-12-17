"""Offline comparison of mass properties in the archived matched-grid study."""
import argparse
import csv
import gzip
import json
from pathlib import Path
import subprocess

import numpy as np

from rocket.mass import MassModel
from rocket.motor import build_motor
from tools.rail_analysis import main_rows
from tools.rail_coefficients import csvfile, require, sha, JAR_ID, HERE
from tools.rail_comparison import read_trace
from tools.rail_manifest import runtime


def preflight(ex, regs, cache, work, jar):
    work.mkdir(exist_ok=True,parents=True)
    require(sha(jar)==JAR_ID, '23.09 JAR hash')
    arc=ex/'archive'
    stamp=json.loads((cache/'verified.json').read_text())
    require(sha(cache/'cases.json')==stamp['cases_sha256'] and
            sha(arc/'manifest.csv')==stamp['manifest_sha256'], 'archive drift')
    recorded={c['id']:c for c in json.loads((cache/'cases.json').read_text())}
    with (arc/'manifest.csv').open() as f:
        manifest={(r['id'],r['model']):r for r in csv.DictReader(f)}
    jobs=[]
    with (work/'jobs.tsv').open('w') as fp:
        for row in main_rows():
            if not row['wind_m_s']: continue
            key=row['id']
            log=next(ex/k/key for k in ('main','corners') if (ex/k/key).exists())
            ref=manifest[key,'or']
            model=manifest[key,'cross']
            props=arc/'inputs'/ref['input']
            project=arc/'inputs'/model['input']
            require(sha(project)==model['input_sha256'] and
                    sha(props)==ref['input_sha256']==sha(log/'input.properties') and
                    sha(log/'summary.csv')==ref['result_sha256'] and
                    sha(log/'rail.csv')==recorded[key]['rail_sha256'],key,'hash')
            b=read_trace(log,'rail.csv')[:,[0,9]]
            b=b[np.isfinite(b).all(axis=1)]
            with (log/'summary.csv').open() as s:
                initial=next(csv.DictReader(s))
            require(abs(b[0,0]-float(initial['initial_time_s']))<1.e-10,key,'first instant')
            np.savetxt(work/(key+'.t'),b[:,0],fmt='%.17g')
            print(props,work/(key+'.t'),work/(key+'.mass'),work/(key+'.damp'),sep='\t',file=fp)
            jobs.append((key,b,initial,project,recorded[key]['or_exit_s']))
        regslist=[]
        for path in sorted(regs.glob('*/trajectory.csv')):
            props=path.parent/'input.properties'
            key='check_'+path.parent.name
            r=np.genfromtxt(path,delimiter=',',names=True)
            v=np.column_stack([r[k] for k in ['time_s','mass_kg','cg_m','inertia_kg_m2']])
            v=v[np.isfinite(v).all(axis=1)]
            np.savetxt(work/(key+'.t'), v[:,0],fmt='%.17g')
            print(props,work/(key+'.t'),work/(key+'.mass'),sep='\t',file=fp)
            regslist.append((key,v,path))
    require(len(jobs)==200 and regslist, 'coverage')
    tool=HERE/'RailReferenceAudit.java'
    subprocess.run(['javac','-proc:none','-cp',jar,'-d',work,tool],check=True)
    with (work/'static.log').open('w') as f:
        subprocess.run(['java','-Xmx512m','-Djava.awt.headless=true','-Djava.util.prefs.userRoot='+str(work/'prefs'),
                        '--add-opens=java.base/java.lang=ALL-UNNAMED','-cp',str(work)+':'+str(jar),
                        'RailReferenceAudit',work/'jobs.tsv'],stdout=f,stderr=f,check=True)
    return jobs,regslist


def deviations(a,b):
    m,g,i=np.abs(a-b).T
    return dict(mass_abs_kg=m.max(),cg_abs_mm=g.max()*1000,iy_abs_kgm2=i.max(),
                mass_abs_pct=(m/b[:,0]).max()*100,iy_abs_pct=(i/b[:,2]).max()*100)


def audit(ex,regs,cache,work,jar,out):
    out.mkdir(exist_ok=True,parents=True)
    jobs,regslist=preflight(ex,regs,cache,work,jar)
    anchors=[]
    for key,v,path in regslist:
        rr=np.loadtxt(work/(key+'.mass'),delimiter=',')
        require(np.array_equal(rr[:,0],v[:,0]),key,'check time')
        anchors.append(dict(id=key,n=len(v),**deviations(rr[:,1:],v[:,1:]),log_sha=sha(path),
                            props_sha=sha(path.parent/'input.properties')))
    csvfile(out/'完整日志重建校验.csv',anchors)
    print('Legacy full log validation',len(anchors),sum(c['n'] for c in anchors),flush=True)
    print({k:max(c[k] for c in anchors) for k in list(anchors[0])[2:7]},flush=True)
    rows=[]
    with gzip.open(out/'逐时刻质量与惯量.csv.gz','wt',encoding='utf-8-sig',newline='',compresslevel=3) as f:
        w=csv.writer(f,lineterminator='\n')
        w.writerow(['id','t_s','tau_s','or_cg_log_m','or_mass_rebuilt_kg','or_cg_rebuilt_m','or_iy_rebuilt_kgm2',
                    'app_mass_kg','app_cg_m','app_iy_kgm2'])
        for key,b,ini,project,t0 in jobs:
            p=json.loads(project.read_bytes())
            model=MassModel(p,build_motor(p))
            z=np.loadtxt(work/(key+'.mass'),delimiter=',')
            require(np.array_equal(z[:,0],b[:,0]),key,'time')
            rr=z[:,1:]
            app=np.array([model.at(float(t))[:3] for t in b[:,0]])
            log0=np.array([[float(ini['initial_'+k]) for k in ['mass_kg','cg_m','inertia_kg_m2']]])
            window=(b[:,0]>t0+1.e-10)&(b[:,0]<=t0+1.5+1.e-10)
            apply=rr.copy()
            apply[:,1]=b[:,1] # direct CG at each logged instant
            row=dict(id=key,config=key.split('_')[1],n=len(b),n_window=int(window.sum()),first_s=b[0,0],last_s=b[-1,0],
                     **deviations(app,apply),cg_rebuild_log_mm=1000*max(abs(b[:,1]-rr[:,1])))
            for pref,l,r in [('initial_direct',app[:1],log0),('initial_rebuild',rr[:1],log0),
                             ('window',app[window],apply[window])]:
                row.update({pref+'_'+k:v for k,v in deviations(l,r).items()})
            K,center,mid,err=np.loadtxt(work/(key+'.damp'),delimiter=',')
            row.update(or_multiplier=K,or_center_m=center,or_fin_mid_m=mid,or_static_check=err)
            rows.append(row)
            for a,r,ours in zip(b,rr,app):
                w.writerow([key,a[0],a[0]-t0,a[1],*r,*ours])
    csvfile(out/'质量与惯量逐工况.csv',rows)
    def peaks(rs):
        return {k:max(r[k] for r in rs) for k in rs[0] if ('abs_' in k or k in ['cg_rebuild_log_mm','or_static_check'])}
    summary=dict(n=len(rows),states=sum(r['n'] for r in rows),window=sum(r['n_window'] for r in rows),
                 verification_runs=len(anchors),verification_states=sum(c['n'] for c in anchors),
                 archive=peaks(rows),test=peaks(anchors),environment=runtime(jar),
                 manifest=sha(ex/'archive/manifest.csv'),source=sha(HERE/'RailReferenceAudit.java'),
                 source_py=sha(Path(__file__)),grid_sha=sha(out/'质量与惯量逐工况.csv'))
    (out/'质量与惯量校验.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
    print('Main grid',summary['states'],summary['window'],summary['archive'])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ['ex','regs','cache','work','jar','out']:
        parser.add_argument('--'+name,required=True,type=Path)
    audit(**{k:v.resolve() for k,v in vars(parser.parse_args()).items()})

