"""New comparison cohorts. Generate reference inputs independently of residuals."""
import csv
import json
import os
import numpy as np
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from rocket.project import validate_project
from tools.rail_manifest import runtime,sha
from tools.rules_dataset import digest,write_json
from tools.validation_design import recreate,properties,read_reference
from tools.v2_validation import calculate,write_table

SEEDS={'extension':2026121611,'prospective':2026121681}
RAILS=(.4,1.,1.5,3.,6.)


def design(stage):
    counts=Counter()
    rows=[]
    source=recreate(stage,seed=SEEDS[stage])
    for i in range(60):
        group=source[6*i:6*i+6]
        b=group[0]['project']['body']
        cell=(b['nose_shape'],b['fin_count'])
        level=counts[cell]
        counts[cell]+=1
        if stage=='prospective':
            # One independent geometry per discrete cell. Pair both drag models
            # on exactly the same launch and weather, including the OU stream.
            import copy
            from tools.validation_design import LEVELS
            trial=group[(i+level)%len(LEVELS)]
            group=[copy.deepcopy(trial) for _ in range(2)]
            for row,mode in zip(group,('matched','geometry')):
                row['id']=row['configuration']+'_'+mode
                row['drag_mode']=mode
                p=row['project']
                p['name']=row['id']
                row['seed']=int(np.random.SeedSequence([SEEDS[stage],i,47]).generate_state(1)[0])
                p['wind']['seed']=row['seed']
                p['body']['drag_model']='constant' if mode=='matched' else 'geometry'
                p['launch']['rail_length_m']=RAILS[level%5]
        for row in group:
            p=row['project']
            p['attitude']['physics']='openrocket23'
            if stage=='extension' or level>=5:
                body=p['body']
                body.update(transition_position_m=.4,transition_length_m=.1,
                            aft_diameter_m=.85*body['diameter_m'])
            row['geometry']=digest({k:v for k,v in p['body'].items() if k!='drag_model'})
            validate_project(p)
            rows.append(row)
    assert len(counts)==6 and set(counts.values())=={10}
    assert len({x['geometry'] for x in rows})==60
    return rows


def reference(entries,folder,jar,classes,workers=3):
    folder.mkdir(parents=True,exist_ok=True)
    meta=runtime(jar)
    if meta['openrocket']!='23.09':
        raise ValueError('Unexpected OpenRocket build')
    def batch(i):
        chunk=entries[i:i+12]
        lines=[]
        for r in chunk:
            path=folder/r['id']
            path.mkdir(exist_ok=True)
            source=path/'input.properties'
            source.write_text(properties(r)+'rail_trace_end_s=0.001\n')
            lines.append(f'{source}\t{path}')
        listing=folder/f'{i}.txt'
        listing.write_text('\n'.join(lines))
        command=['java','-Xmx384m','-Djava.awt.headless=true','-Dfile.encoding=UTF-8',
                 '-Djava.util.prefs.userRoot='+str(folder/f'prefs-{i}'),'--add-opens=java.base/java.lang=ALL-UNNAMED',
                 '-cp',os.pathsep.join(map(str,(classes,jar))),'OpenRocketReference','--batch',str(listing)]
        with (folder/f'{i}.log').open('w') as f:
            subprocess.run(command,stdout=subprocess.DEVNULL,stderr=f,timeout=480,check=True)
        for r in chunk:
            path=folder/r['id']
            record=read_reference(r,path)
            r['reference']=record['reference']
            r['runtime']=dict(**meta,properties_sha256=sha(path/'input.properties'),checks=record['checks'])
            if (path/'events.csv').exists():
                with (path/'events.csv').open() as f:
                    r['events']={a['event']:float(a['time_s']) for a in csv.DictReader(f)}
        print('reference',i,len(chunk),flush=True)
    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(batch,range(0,len(entries),12)))
    return entries


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    for k in ('folder','jar','classes'):
        parser.add_argument('--'+k,required=True,type=Path)
    args=parser.parse_args()
    frozen=args.folder/'extension.json'
    if not frozen.exists():
        entries=reference(design('extension'),args.folder/'extension_reference',args.jar,args.classes)
        write_json(frozen,entries)
    rows=calculate(json.loads(frozen.read_text()),args.folder/'extension_cache',4)
    write_table(args.folder/'extension.csv',rows)
