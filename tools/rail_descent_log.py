"""Diagnostic export for the 20 archived cases. Never updates the reference tables."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import json
import os
from pathlib import Path
import subprocess

from tools.rail_manifest import sha,log_input
from tools.rail_study import cases,stage_of
from tools.review_features import table


def selected():
    return [e for e in cases('grid') if e['kind']=='main' and
            (e['project']['launch']['rail_length_m'],e['project']['wind']['speed_m_s']) in ((.4,8.),(6.,6.))]


def collect(archive,folder,jar,classes):
    folder=folder.resolve()
    folder.mkdir(parents=True,exist_ok=True)
    metadata=json.loads((archive/'environment.json').read_text())
    if sha(jar)!=metadata['jar_sha256']:
        raise ValueError('Wrong OpenRocket build')
    with (archive/'manifest.csv').open() as stream:
        sources={r['id']:r for r in csv.DictReader(stream) if r['model']=='or'}
    entries=selected()
    if len(entries)!=20:raise ValueError('Incomplete diagnostics')
    def batch(i):
        paths=[]
        for e in entries[i:i+5]:
            key=e['id']
            source=archive/'inputs'/sources[key]['input']
            if sha(source)!=sources[key]['input_sha256']:
                raise ValueError(key)
            path=folder/key
            path.mkdir(exist_ok=True)
            props=path/'input.properties'
            raw=source.read_bytes()
            if raw.count(b'rail_trace_end_s=4.0\n')!=1:raise ValueError('No trace property')
            props.write_bytes(raw.replace(b'rail_trace_end_s=4.0\n',b'rail_trace_end_s=180.0\n'))
            log_input(path,'or',jar=jar)
            paths.append(f'{props}\t{path}')
        index=folder/f'{i}.txt'
        index.write_text('\n'.join(paths))
        args=['java','-Xmx512m','-Djava.awt.headless=true','-Dfile.encoding=UTF-8',
              '-Djava.util.prefs.userRoot='+str(folder/f'prefs-{i}'),'--add-opens=java.base/java.lang=ALL-UNNAMED',
              '-cp',os.pathsep.join(map(str,(classes,jar))),'OpenRocketReference','--batch',str(index)]
        with (folder/f'{i}.log').open('w') as log:
            subprocess.run(args,stdout=subprocess.DEVNULL,stderr=log,timeout=360,check=True)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(batch,range(0,len(entries),5)))
    records=[]
    for e in entries:
        key=e['id']
        path=folder/key
        orig=archive.parent/stage_of(e)/key
        with (path/'summary.csv').open() as f,(orig/'summary.csv').open() as g:
            a,b=next(csv.DictReader(f)),next(csv.DictReader(g))
        dx=float(a['east_m'])-float(b['east_m'])
        dy=float(a['north_m'])-float(b['north_m'])
        dh=float(a['apogee_m'])-float(b['apogee_m'])
        records.append(dict(id=key,original_sha256=sources[key]['input_sha256'],
                            delta_m=(dx**2+dy**2)**.5,delta_h_m=dh,states_sha256=sha(path/'states.csv'),
                            **json.loads((path/'or-runtime.json').read_text())))
    table(folder/'diagnostic_manifest.csv',records)
    print(len(records),max(r['delta_m'] for r in records),max(abs(r['delta_h_m']) for r in records))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for k in ('archive','folder','jar','classes'):parser.add_argument('--'+k,type=Path,required=True)
    collect(**vars(parser.parse_args()))
