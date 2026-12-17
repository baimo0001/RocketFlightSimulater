"""Paired static evaluations on stored OpenRocket and DFM_111 states. No flight solver calls."""
import argparse
import json
import math
from pathlib import Path
import numpy as np
from tools.rail_full_stages import archived
from tools.rail_factorial import load_grid
from tools.rail_complement import prior
from tools.rail_complement_summary import read
from tools.rail_coefficients import static_parts,sha,require,csvfile,JAR_ID
from tools.rail_comparison import ref_events,read_trace

def reference(root,tag):
    ev=ref_events(root)
    a=read_trace(root,'states.csv')
    b=read_trace(root,'rail.csv')
    end=min(ev.get('TUMBLE',math.inf),ev['RECOVERY_DEVICE_DEPLOYMENT'])
    z=(b[:,0]>ev['LAUNCHROD']+1e-10)&(b[:,0]<ev['RECOVERY_DEVICE_DEPLOYMENT']-1.e-10)&(b[:,0]<=end+1e-10)
    b=b[z]
    ok=np.isfinite(b).all(axis=1)
    require(np.all(ok) or np.all(b[~ok,0]>=end-1.e-8),tag,'nonfinite',b[~ok][:2])
    b=b[ok]
    i=np.searchsorted(a[:,0],b[:,0])
    require(np.array_equal(a[i,0],b[:,0]) and np.isfinite(a[i]).all(),tag,'state log')
    require(np.all(np.diff(b[:,0])>0),tag,'time order')
    return ev,a[i],b

def select_sources(ex,cq,fd,old,out,work,jar,extra=None):
    require(sha(jar)==JAR_ID,'pinned reference')
    data=prior(old)
    cases=load_grid(ex,old)
    stages={r['id']:r for r in read(out/'事件与阶段逐组.csv')}
    diag=ex/'crossflow-phases/or'
    extended={r['id']:r for r in read(diag/'diagnostic_manifest.csv')}
    orig={r['id']:r for r in json.loads((cq/'cases.json').read_text())}
    require(len(extended)==20 and sha(cq/'cases.json')==json.loads((cq/'verified.json').read_text())['cases_sha256'],'manifest')
    rows=[]
    with (work/'index.tsv').open('w') as job:
        for k,(base,cross,proj,ratio,h) in cases.items():
            rec=data[k,'111']
            stage=stages[k]
            dr=archived(ex,k)
            props=dr/'input.properties'
            ref=orig[k]
            for nm,ch in [('events.csv','events_sha256'),('rail.csv','rail_sha256'),('states.csv','states_sha256'),('input.properties','or_input')]:
                require(sha(dr/nm)==ref[ch],k,nm)
            require(sha(props)==h and sha(proj)==rec['input_hash'],k,'identity')
            ev,a,b=reference(dr,k)
            n0=len(b)
            used='events'
            root=dr
            shift=0.
            if k in extended or extra is not None:
                if k in extended:
                    root=diag/k
                    used='archive20'
                    require(extended[k]['states_sha256']==sha(root/'states.csv') and extended[k]['original_sha256']==h,k,'ext hash')
                else:
                    root=extra/k
                    used='extra'
                body=(root/'input.properties').read_bytes()
                require(body.replace(b'rail_trace_end_s=180.0\n',b'rail_trace_end_s=4.0\n')==props.read_bytes(),k,'diagnostics')
                e2,a2,b2=reference(root,k)
                require(set(ev)==set(e2) and max(abs(v-e2[j]) for j,v in ev.items())<1.e-6,k,'events')
                with (root/'summary.csv').open() as f:s=next(csv.DictReader(f))
                shift=math.hypot(*[float(s[x])-float(rec['ref_'+x]) for x in ('east_m','north_m')])
                require(shift<1.e-6 and abs(float(s['apogee_m'])-float(rec['ref_apogee_m']))<1e-6,k,'endpoints')
                u=np.searchsorted(b2[:,0],b[:,0]-1.e-8)
                require(np.max(abs(b2[u,0]-b[:,0]))<1.e-8 and np.max(abs(a2[u]-a))<1.e-5 and np.max(abs(b2[u]-b))<1.e-4,k,'overlap')
                require(max(np.diff(b2[:,0]))<.00201,k,'dense coverage')
                a,b=a2,b2
            tr=fd/'runs/111'/(k+'.npz')
            require(sha(tr)==rec['path_hash']==stage['app_sha'],k,'software archive')
            with np.load(tr) as f:
                app=f['states']
                require(list(f['fields'][7:])==['alpha_deg','mach','cn','pitch_moment_nm','dynamic_pressure_pa'],k)
            times=[float(rec['t_'+c]) for c in ['exit','burnout','apogee','deploy']]
            app=app[(app[:,0]>times[0]+1e-10)&(app[:,0]<times[3]-1e-10)]
            require(np.isfinite(app).all() and np.max(np.diff(app[:,0]))<=.0100001,k,'app')
            early=np.sum(b[:,0]<=ev['LAUNCHROD']+1.5+1.e-10)
            require(early==ref['n'],k,'early count',early)
            datafile=work/(k+'.samples')
            np.savetxt(datafile,np.vstack([b[:,:3],np.column_stack([app[:,0],np.radians(app[:,7]),app[:,8]])]),delimiter=',',fmt='%.17g')
            parts=work/(k+'.parts')
            print(props,datafile,parts,sep='\t',file=job)
            np.savez(work/(k+'.npz'),a=a,b=b,app=app,times=times)
            rows.append(dict(id=k,config=k.split('_')[1],exit_deg=base['proxy_deg'],fail=int(stage['fail']),
                             tumble=int(stage['tumble']),or_source=used,or_records=len(b),orig_records=n0,app_records=len(app),
                             early_records=early,exit_s=ev['LAUNCHROD'],burn_s=ev['BURNOUT'],peak_s=ev['APOGEE'],
                             deploy_s=ev['RECOVERY_DEVICE_DEPLOYMENT'],end_s=min(ev['RECOVERY_DEVICE_DEPLOYMENT'],ev.get('TUMBLE',math.inf)),
                             delta_m=shift,or_hash=h,or_states_sha=sha(root/'states.csv'),or_rail_sha=sha(root/'rail.csv'),
                             app_sha=sha(tr),project_sha=sha(proj),ratio=ratio,gate_app_old=int(rec['gate_coast_n'])))
    csvfile(work/'sources.csv',rows)
    print('read',len(rows),sum(r['early_records'] for r in rows),sum(r['or_records'] for r in rows),
          sum(r['app_records'] for r in rows),flush=True)
    static_parts(jar,work)
    print('static components evaluated',flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for n in ('ex','cq','fd','old','out','work','jar','extra'):
        parser.add_argument('--'+n,type=Path,required=n!='extra')
    args=vars(parser.parse_args())
    args['work'].mkdir(exist_ok=True,parents=True)
    select_sources(**args)

