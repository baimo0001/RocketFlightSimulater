"""Paired time/angle sensitivity of the archived OpenRocket 23.09 comparisons.
Use original properties, listener and binary. Only numerical options and logging differ.
"""
import argparse
import csv
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime,timezone
import json
import math
import os
from pathlib import Path
import subprocess
import numpy as np

from tools.rail_coefficients import HERE,JAR_ID,require,sha,csvfile
from tools.rail_complement import prior
from tools.rail_study import stream_seed
from tools.rail_analysis import main_rows
from tools.rail_manifest import runtime
from tools.rules_dataset import digest

# Direct comparison at native caps. The RK4 stepper bounds its nominal time
# candidate at 1 ms. Use an intermediate level instead of claiming 0.5 ms.
LEVELS={'source':(.002,3.),'angle':(.002,1.),'mid':(.0015,1.),'fine':(.001,1.)}
PILOT=('main_01_04_8','main_03_60_2','main_13_04_8','main_44_60_6')

def java_source():
    original=(HERE/'OpenRocketReference.java').read_text()
    text=original[:original.index('        // Preserve dense early states')]
    def swap(a,b):
        nonlocal text
        require(text.count(a)==1,'runner version',a)
        text=text.replace(a,b)
    swap('options.setTimeStep(.002);','''options.setTimeStep(.002);
        if (!System.getProperty("pass","source").equals("source")) {
            options.setTimeStep(Double.parseDouble(System.getProperty("dt")));
            options.setMaximumStepAngle(Math.toRadians(Double.parseDouble(System.getProperty("da"))));
        }
        final double[] stats=new double[12];''')
    swap('if(diagnostics || railTraceEnd>0)states.put(status.getSimulationTime(),stateVector(status));',
         '''double now=status.getSimulationTime();
                Coordinate axis=status.getRocketOrientationQuaternion().rotateZ();
                double dt=now-stats[4];
                if(dt>0 && status.getDeployedRecoveryDevices().isEmpty()) {
                    if(status.isLaunchRodCleared()) {
                        stats[2]++;
                        stats[3]=Math.max(stats[3],dt);
                        stats[10]+=dt;
                        double dot=stats[5]*axis.x+stats[6]*axis.y+stats[7]*axis.z;
                        stats[8]=Math.max(stats[8],Math.toDegrees(Math.acos(Math.min(1.,Math.max(-1.,dot)))));
                    } else {
                        stats[9]=Math.max(stats[9],dt);
                    }
                }
                stats[4]=now;
                stats[5]=axis.x;stats[6]=axis.y;stats[7]=axis.z;''')
    swap('effectiveRail[0]=status.getEffectiveLaunchRodLength();',
         '''effectiveRail[0]=status.getEffectiveLaunchRodLength();
                SimulationConditions active=status.getSimulationConditions();
                stats[0]=active.getTimeStep();stats[1]=Math.toDegrees(active.getMaximumAngleStep());
                stats[11]=active.getRandomSeed();''')
    text+='''
        int last=branch.getLength()-1;
        double east=branch.getByIndex(FlightDataType.TYPE_POSITION_X,last);
        double north=branch.getByIndex(FlightDataType.TYPE_POSITION_Y,last);
        try(PrintWriter out=new PrintWriter(Files.newBufferedWriter(output.resolve("measures.csv")))) {
            out.println("time_set_s,angle_set_deg,n_free,max_free_s,mean_free_s,max_axis_deg,max_rail_s,seed,t_rail,t_burn,t_peak,t_deploy,t_land,east_m,north_m,apogee_m,v_exit_m_s,n_records");
            Map<String,Double> events=new HashMap<>();
            for (FlightEvent e:branch.getEvents())events.put(e.getType().name(),e.getTime());
            for(double v:new double[]{stats[0],stats[1],stats[2],stats[3],stats[10]/stats[2],stats[8],stats[9],stats[11]})
                out.print(v+",");
            for(String key:new String[]{"LAUNCHROD","BURNOUT","APOGEE","RECOVERY_DEVICE_DEPLOYMENT","GROUND_HIT"})
                out.print(events.getOrDefault(key,Double.NaN)+",");
            out.println(east+","+north+","+data.getMaxAltitude()+","+data.getLaunchRodVelocity()+","+branch.getLength());
        }
    }
}
'''
    return text


def paths(ex,old,jar,cache):
    require(sha(jar)==JAR_ID,'pinned engine')
    prev=prior(old)
    src=cache/'OpenRocketReference.java'
    src.write_text(java_source())
    classes=cache/'classes'
    classes.mkdir(exist_ok=True)
    subprocess.run(['javac','-proc:none','-cp',jar,'-d',classes,src],check=True)
    archive=ex/'archive'
    prior_meta=json.loads((old/'质量与惯量校验.json').read_text())
    require(sha(archive/'manifest.csv')==prior_meta['manifest'],'manifest drift')
    with (archive/'manifest.csv').open() as stream:
        manifest={r['id']:r for r in csv.DictReader(stream) if r['model']=='or'}
    inputs={}
    for r in main_rows():
        if not r['wind_m_s']:continue
        key=r['id']
        m=manifest[key];ref=prev[key,'111']
        f=archive/'inputs'/m['input']
        require(sha(f)==m['input_sha256']==ref['reference_hash'] and m['jar_sha256']==JAR_ID,key)
        require(all(r[n]==float(ref[n]) for n in ['ref_east_m','ref_north_m','ref_apogee_m']),key)
        seed=int(next(s.split('=')[1] for s in f.read_text().splitlines() if s.startswith('simulation_seed=')))
        nr=int(key.split('_')[1])
        require(seed==stream_seed(nr,0,3) and r['seed']==stream_seed(nr,0,1),key,seed,r['seed'])
        inputs[key]=(f,r,ref,seed)
    require(len(inputs)==200,'grid')
    return inputs,classes,dict(jar_sha256=sha(jar),source_sha256=sha(src),manifest_sha256=sha(archive/'manifest.csv'),
                               old_table=sha(old/'全因子1600次.csv'),environment=runtime(jar))


def run_batch(batch,inputs,jar,cache,classes):
    level,n,keys=batch
    dest=cache/level
    dest.mkdir(parents=True,exist_ok=True)
    step,angle=LEVELS[level]
    index=dest/(str(n)+'.tsv')
    index.write_text(''.join(str(inputs[k][0])+'\t'+str(dest/k)+'\n' for k in keys))
    log=dest/(str(n)+'.log')
    with log.open('w') as stderr:
        proc=subprocess.run(['java','-Xmx600m','-XX:ActiveProcessorCount=1','-Djava.awt.headless=true',
            '-Dfile.encoding=UTF-8','-Djava.util.prefs.userRoot='+str(dest/('prefs'+str(n))),
            '--add-opens=java.base/java.lang=ALL-UNNAMED','-Dpass='+level,'-Ddt='+str(step),'-Dda='+str(angle),
            '-cp',os.pathsep.join([str(classes),str(jar)]),'OpenRocketReference','--batch',index],
            stderr=stderr,stdout=subprocess.DEVNULL,timeout=750)
    require(proc.returncode==0,log,log.read_text()[-500:])
    return len(keys)


def measure(cache,key,level,inputs):
    filename=cache/level/key/'measures.csv'
    path,ref,app,seed=inputs[key]
    with filename.open() as f:
        r={k:float(v) for k,v in next(csv.DictReader(f)).items()}
    wanted=LEVELS[level]
    require(all(map(math.isfinite,r.values())) and r['n_free']>10 and r['seed']==seed and
            abs(r['time_set_s']-wanted[0])<1.e-12 and abs(r['angle_set_deg']-wanted[1])<1.e-9 and
            0<r['t_rail']<r['t_burn']<r['t_peak']<r['t_deploy']<r['t_land'],key,level,r)
    dx,dy=r['east_m']-ref['ref_east_m'],r['north_m']-ref['ref_north_m']
    radius=ref['reference_radius_m']
    dist=math.hypot(dx,dy)
    height=ref['ref_apogee_m']
    if level=='source':
        require(dist<1.e-6 and abs(r['apogee_m']-height)<1.e-6,'archive reproduction',key,dist,r['apogee_m']-height)
    wind=math.radians(ref['from_deg'])
    return dict(id=key,level=level,config=key.split('_')[1],rail_m=ref['rail_m'],wind_m_s=ref['wind_m_s'],
                angle_deg=ref['proxy_deg'],old_pass=int(float(app['vector_pct'])<=1 and abs(float(app['height_bias_pct']))<=1),
                **r,ref_move_m=dist,ref_move_pct=100*dist/radius,
                ref_shift_signed_pct=-100*(dx*math.sin(wind)+dy*math.cos(wind))/radius,
                ref_h_change_pct=100*(r['apogee_m']-height)/height,
                ref_exit_delta_ms=1000*(r['t_rail']-ref['ref_exit_s']),
                ref_speed_delta_pct=100*(r['v_exit_m_s']/ref['ref_speed_m_s']-1),
                input_sha=app['reference_hash'],result_sha=sha(filename))


def experiment(ex,old,jar,out,cache,workers,pilot):
    cache.mkdir(exist_ok=True,parents=True)
    inputs,classes,info=paths(ex,old,jar,cache)
    signature=digest([info,LEVELS])
    check=cache/'passed.json'
    if not pilot:
        require(check.exists() and json.loads(check.read_text())['signature']==signature,'pilot not checked')
    keys=list(PILOT) if pilot else list(inputs)
    jj=[]
    for level in LEVELS:
        remaining=[k for k in keys if pilot or k not in PILOT]
        size=4 if pilot else 10
        for n in range(0,len(remaining),size):
            jj.append((level,(-1 if pilot else n),remaining[n:n+size]))
    info.update(signature=signature,levels=LEVELS,started=datetime.now(timezone.utc).isoformat(),script=sha(Path(__file__)))
    done=0
    with ThreadPoolExecutor(workers) as pool:
        tasks=[pool.submit(run_batch,batch,inputs,jar,cache,classes) for batch in jj]
        for task in as_completed(tasks):
            done+=task.result()
            if pilot or done%50<10:print(datetime.now().isoformat(timespec='seconds'),done,'/',len(keys)*len(LEVELS),flush=True)
    data=[measure(cache,k,level,inputs) for k in keys for level in LEVELS]
    info.update(ended=datetime.now(timezone.utc).isoformat(),count=len(data))
    if pilot:
        for r in data:
            print(r['id'],r['level'],*[round(r[q],7) for q in ['max_free_s','max_axis_deg','mean_free_s','ref_move_pct']])
        check.write_text(json.dumps(info,indent=2))
    else:
        csvfile(out/'参考复算逐次.csv',data)
        info['pilot']=json.loads(check.read_text())
        info['results_sha']=sha(out/'参考复算逐次.csv')
        (out/'参考复算环境.json').write_text(json.dumps(info,indent=2))
        print('Verified',len(data))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('ex','old','jar','out','cache'):
        parser.add_argument('--'+key,type=Path,required=True)
    parser.add_argument('--workers',type=int,default=4)
    parser.add_argument('--pilot',action='store_true')
    opt=vars(parser.parse_args())
    experiment(**{k:v.resolve() if isinstance(v,Path) else v for k,v in opt.items()})

