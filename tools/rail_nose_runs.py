"""Reuse the archived three-bit runner and checks with isolated four-bit cells in new directories."""
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import os, sys, json
from unittest.mock import patch
from tools import rail_factorial as original
from tools.rail_coefficients import HERE, csvfile, sha, require
from tools.rail_complement import prior
from tools.rail_complement_summary import read
from tools.rail_manifest import runtime
from tools.rail_nose import variant, N_CELLS, SPLIT
from tools.rules_dataset import digest

def trial(job):
    # Keep the original file hash and the original event, state and step checks.
    # Each worker runs just one integration at a time.
    with patch.object(original,'compatibility',variant):
        row=original.run(job)
    cell=job[1]
    require(row['mode']=='DFM_'+cell and row['id']==job[0][0]['id'],'trial key')
    return dict(row,mode='DFMN_'+cell,N=int(cell[3]),jet=int(cell.endswith('+J') or
                     (cell[0]=='0' and not cell.endswith('-J'))))

def env(k):return Path(os.environ[k]).resolve()

def main(phase):
    cells={'main':['1111'],'rest':[s for s in N_CELLS if s!='1111'],'split':SPLIT}[phase]
    ex,old,cache,out=env('EX'),env('OLD'),env('NR')/'runs',env('NOUT')
    previous=prior(old)
    grid=original.load_grid(ex,old)
    records=read(out/'同状态校验.csv')
    require({r['id'] for r in records}==set(grid) and
            max(float(r['n_only_cm_max']) for r in records)<1e-11,'static isolation')
    for k,(b,c,file,m,refhash) in grid.items():
        for code in original.CODES:
            r=previous[k,code]
            require(r['input_hash']==sha(file) and r['reference_hash']==refhash and
                    float(r['ref_north_m'])==b['ref_north_m'] and float(r['ref_east_m'])==b['ref_east_m']
                    and float(r['ref_apogee_m'])==b['ref_apogee_m'],k,'unpaired')
    meta=json.loads((old/'运行记录.json').read_text())
    files=dict(meta['inputs'])
    for path in [HERE/'rail_nose.py',Path(__file__).resolve()]:files[str(path.relative_to(HERE.parent))]=sha(path)
    stamp=digest([files,meta['output_sha256'],sha(out/'同状态校验.csv')])
    batch=dict(source=files,reference=meta['reference'],software=runtime(),experiment_hash=stamp,
               old_sha=meta['output_sha256'],cells=list(cells),cached_OR=True,workers=5)
    for cell in cells:(cache/cell).mkdir(exist_ok=True,parents=True)
    jobs=[(grid[k],cell,cache,stamp) for cell in cells for k in sorted(grid)]
    rows=[]
    with ProcessPoolExecutor(5) as pool:
        for r in pool.map(trial,jobs,chunksize=2):
            rows.append(r)
            if len(rows)%100==0:print(phase,len(rows),len(jobs),flush=True)
    require(len({(r['mode'],r['id']) for r in rows})==len(cells)*200,'coverage')
    batch.update(landed=len(rows),max_step=max(r['rotation_step_fraction'] for r in rows),
                 started=min(r['started_utc'] for r in rows),done=datetime.now(timezone.utc).isoformat())
    table=out/({'main':'四项全开200组','rest':'其余七格1400组','split':'阻尼拆分800组'}[phase]+'.csv')
    csvfile(table,rows)
    batch['table_sha256']=sha(table)
    table.with_suffix('.json').write_text(json.dumps(batch,ensure_ascii=False,indent=2))
    print('done',len(rows),batch['max_step'],flush=True)

if __name__=='__main__':main(sys.argv[1])

