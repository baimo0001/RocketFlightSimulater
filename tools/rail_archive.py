"""Rebuild event records, 100 Hz traces and reproducibility manifest from cached runs."""
import argparse
from copy import deepcopy
import csv
import math
from pathlib import Path

import numpy as np
from rocket.aerodynamics import stability_coefficients
from tools.rail_analysis import read, main_rows
from tools.rail_comparison import ref_events
from tools.rail_manifest import runtime, sha
from tools.rail_phases import states,GRID,EVENTS,interp
from tools.rail_study import STUDY,cases,stage_of,study_properties
from tools.review_features import table
from tools.rules_dataset import canonical,write_json

HEADER = ['id','model','event','t_s','state_t_s','since_exit_s','east_m','north_m','height_m',
          've_m_s','vn_m_s','vu_m_s','axis_e','axis_n','axis_up','tilt_deg','alpha_deg',
          'q_pa','mach','normal_n','pitch_moment_nm','cp_m','cg_m','static_margin_cal',
          'aero_lead_s','speed_ground_m_s']


def data(e,path,engine):
    a=states(path,engine)
    b=a['raw']
    t=a['time']
    diameter=e['project']['body']['diameter_m']
    area=math.pi*diameter**2/4
    lead=np.zeros(len(t))
    if engine=='or':
        # Use engine air properties. At launch-rod release OR reports missing
        # free-flight coefficients. Keep a separate one-sided time offset.
        pressure,temp,sound,mach,cg=[interp(b,t,k) for k in (3,10,11,2,9)]
        q=.5*pressure/(287.053*temp)*(sound*mach)**2
        fn,cm,cp=[interp(b,t,k) for k in (4,6,8)]
        first=np.flatnonzero((b[:,0]>t[0])&np.isfinite(b[:,4])&np.isfinite(b[:,8]))[0]
        for i in (0,len(GRID)):
            lead[i]=b[first,0]-t[i]
            if not 0.<lead[i]<=.0021: raise ValueError(('Missing aero data',path,lead[i]))
            fn[i],cm[i],cp[i]=b[first,[4,6,8]]
        fn=fn*q*area
        moment=cm*q*area*diameter
    else:
        fn,moment,q,mach,cg=[interp(b,t,k) for k in (11,12,14,15,16)]
        cp=np.full(len(t),stability_coefficients(e['project']['body'])[1])
    values=np.column_stack((t,t,t-t[0],a['pos'],a['vel'],a['axis'],a['tilt'],a['alpha'],
                            q,mach,fn,moment,cp,cg,(cp-cg)/diameter,lead,np.linalg.norm(a['vel'],axis=1)))
    values[-5:,0]=a['events']
    # Neither program models post-deployment attitude dynamics.
    values[-1,9:14]=np.nan
    values[-1,16:19]=np.nan
    values[-1,20]=np.nan
    if not np.isfinite(values[:len(GRID)]).all():
        raise ValueError(('Incomplete trace',e['id'],engine,np.where(~np.isfinite(values[:len(GRID)]))[1][:10]))
    if engine=='or' and 'TUMBLE' in ref_events(path):
        values[-2,9:14]=np.nan
    return values


def export(folder,out,jar,root=STUDY):
    out.mkdir(exist_ok=True,parents=True)
    inputs=out/'inputs'
    inputs.mkdir(exist_ok=True)
    metadata=runtime(jar)
    records=[]
    sim={r['id']:r for r in main_rows(root)+read('slices',root)+read('repeat',root)}
    cf={r['id']:r for r in read('cross',root)}
    with (out/'events.csv').open('w',newline='') as events,(out/'traces_100Hz.csv').open('w',newline='') as traces:
        maps=[csv.writer(f,lineterminator='\n') for f in (events,traces)]
        for writer in maps:writer.writerow(HEADER)
        for n,e in enumerate(cases('repeat')+cases('grid'),1):
            name=e['id']
            path=folder/stage_of(e)/name
            if (path/'input.properties').read_text()!=study_properties(e):
                raise ValueError(('Changed reference properties',name))
            tumble=ref_events(path).get('TUMBLE')
            for engine in (('or','app','cross') if name in cf else ('or','app')):
                file=inputs/(name+'_'+engine+('.properties' if engine=='or' else '.json'))
                if engine=='or':
                    file.write_bytes((path/'input.properties').read_bytes())
                    result_sha=sha(path/'summary.csv')
                    trace_sha=sha(path/'states.csv')
                    event_sha=sha(path/'events.csv')
                else:
                    p=deepcopy(e['project'])
                    p['body']['crossflow_enabled']=engine=='cross'
                    p['solver']['output_step_s']=.01
                    file.write_bytes(canonical(p))
                    if sha(file)!=(cf if engine=='cross' else sim)[name]['input_sha256']:
                        raise ValueError(('Changed project',name,engine))
                    result_sha=sha(path/(engine+'.npy'))
                    trace_sha=result_sha
                    event_sha=sha(path/(engine+'-events.json'))
                sidecar=path/(engine+'-runtime.json')
                runmeta=dict(metadata)
                if sidecar.exists():
                    saved=json.loads(sidecar.read_text())
                    if saved['input_sha256']!=sha(file):
                        raise ValueError(('Hash mismatch',name,engine))
                    runmeta.update({k:saved[k] for k in metadata if k in saved})
                records.append(dict(id=name,model=engine,kind=e['kind'],source=e['source'],
                                    input=file.name,input_sha256=sha(file),result_sha256=result_sha,
                                    or_tumble_s=tumble if engine=='or' else None,
                                    trace_sha256=trace_sha,events_sha256=event_sha,
                                    metadata_source='run' if sidecar.exists() else 'post_run_same_session',**runmeta))
                matrix=data(e,path,engine)
                for j,row in enumerate(matrix):
                    event=j>=len(GRID)
                    tag=EVENTS[j-len(GRID)] if event else ''
                    maps[0 if event else 1].writerow([name,engine,tag]+[
                        format(x,'.12g') if math.isfinite(x) else '' for x in row])
            if n%40==0:print('checked',n,flush=True)
    if len(records)!=890:raise ValueError(len(records))
    table(out/'manifest.csv',records)
    write_json(out/'environment.json',dict(**metadata,trajectories=len(records),
                 columns=HEADER,events=5*len(records),samples=len(GRID)*len(records),
                 events_sha256=sha(out/'events.csv'),traces_sha256=sha(out/'traces_100Hz.csv')))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for k in ('folder','out','jar'):parser.add_argument('--'+k,type=Path,required=True)
    export(**vars(parser.parse_args()))
