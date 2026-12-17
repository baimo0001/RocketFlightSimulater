"""Check the separate stepper after the TUMBLE event for the affected configuration."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import csv
import subprocess
import math
from tools.rail_reference_steps import LEVELS,java_source,run_batch,require,sha,JAR_ID,csvfile


def trace_source():
    s=java_source()
    s=s.replace('v_exit_m_s,n_records"', 'v_exit_m_s,n_records,t_tumble_s,pre_dt_s,post_dt_s"')
    s=s.replace('            out.println(east+', '''            double release=events.get("LAUNCHROD"),deploy=events.get("RECOVERY_DEVICE_DEPLOYMENT");
            double flip=events.getOrDefault("TUMBLE",Double.NaN);
            double before=0.,after=0.;
            for (int i=1;i<branch.getLength();i++) {
                double a=branch.getByIndex(FlightDataType.TYPE_TIME,i-1);
                double b=branch.getByIndex(FlightDataType.TYPE_TIME,i);
                if(a<release || b>deploy)continue;
                if(!Double.isFinite(flip)||a<flip)before=Math.max(before,b-a);
                else after=Math.max(after,b-a);
            }
            out.println(east+''')
    return s.replace('","+branch.getLength());','","+branch.getLength()+","+flip+","+before+","+after);')


def read(f):
    with f.open() as stream:return {k:float(v) for k,v in next(csv.DictReader(stream)).items()}


def check(ex,jar,cache,main,out):
    require(sha(jar)==JAR_ID,'version')
    cache.mkdir(parents=True,exist_ok=True)
    classes=cache/'classes'
    classes.mkdir(exist_ok=True)
    src=cache/'OpenRocketReference.java'
    src.write_text(trace_source())
    subprocess.run(['javac','-proc:none','-cp',jar,'-d',classes,src],check=True)
    props=ex/'archive'/'inputs'
    inputs={f.name.split('_or.')[0]:(f,) for f in props.glob('main_54_*_or.properties')
            if (main/'source'/f.name.split('_or.')[0]).exists()}
    require(len(inputs)==20,'sample')
    missing=[lv for lv in LEVELS if not all((cache/lv/k/'measures.csv').exists() for k in inputs)]
    with ThreadPoolExecutor(2) as pool:
        tasks=[pool.submit(run_batch,(level,0,sorted(inputs)),inputs,jar,cache,classes) for level in missing]
        for task in tasks:print('verified simulation count',task.result(),flush=True)
    rows=[]
    for level,(target,_) in LEVELS.items():
        for key in sorted(inputs):
            path=Path(level)/key/'measures.csv'
            r=read(cache/path)
            orig=read(main/path)
            shift=math.hypot(r['east_m']-orig['east_m'],r['north_m']-orig['north_m'])
            require(shift<1.e-6 and abs(r['apogee_m']-orig['apogee_m'])<1.e-6,key,'repeat')
            flip=math.isfinite(r['t_tumble_s'])
            require(r['pre_dt_s']<target+1.e-8 and (r['max_free_s']<=target+1.e-8 or flip),'non-RK4',key,r)
            if flip:require(r['t_tumble_s']>=r['t_peak']-1e-9,key,'early')
            rows.append(dict(id=key,level=level,flip=int(flip),t_apo_s=r['t_peak'],t_flip_s=r['t_tumble_s'] if flip else None,
                    dt_max_rk_s=r['pre_dt_s'],dt_max_after_tumble_s=r['post_dt_s'],repeat_diff_m=shift,
                    input_sha=sha(inputs[key][0]),log_sha=sha(cache/path)))
    csvfile(out/'翻滚事件与步长复查.csv',rows)
    print('by variant',[(k,sum(x['flip'] for x in rows if x['level']==k)) for k in LEVELS])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for k in ('ex','jar','cache','main','out'):parser.add_argument('--'+k,type=Path,required=True)
    check(**{k:p.resolve() for k,p in vars(parser.parse_args()).items()})

