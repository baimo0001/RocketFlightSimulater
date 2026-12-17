"""Read the archived matched grid, compare static loads at identical states.
Run from project root with python -m tools.rail_coefficients. No trajectory calls.
"""
import argparse
import csv
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import platform
import subprocess
import numpy as np

from rocket.attitude import rotation_parameters
from rocket.atmosphere import dynamic_viscosity
from rocket.dynamics import FlightDynamics
from rocket.models import build_models
from rocket.motor import build_motor
from tools.rail_analysis import main_rows
from tools.rail_comparison import read_trace, ref_events

WINDOW = 1.5
JAR_ID = "65cc0ab68a536fc33fc02a84c416725523a82745e100356efd9ff890b43bfcd0"
HERE = Path(__file__).resolve().parent
CN_MIN = 0.05
CM_MIN = 0.05
DAMP_MIN = 0.001


def sha(path):
    with path.open('rb') as f:
        h = sha256()
        for b in iter(lambda: f.read(1024*1024), b''):
            h.update(b)
        return h.hexdigest()


def require(ok, *message):
    if not ok:
        raise ValueError(message)


def safe_ratio(num, denom, threshold):
    den = np.asarray(denom)
    return np.divide(num, den, out=np.full_like(den, np.nan, dtype=float),
                     where=np.isfinite(den) & (abs(den) >= threshold))


def csvfile(path, rows):
    rows = iter(rows)
    first = next(rows)
    with path.open('w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, list(first), lineterminator='\n')
        w.writeheader()
        w.writerow(first)
        w.writerows(rows)


def aligned(path, t0):
    b = read_trace(path, 'rail.csv')
    a = read_trace(path, 'states.csv')
    b = b[(b[:, 0] > t0+1e-10) & (b[:, 0] <= t0+WINDOW+1e-10)]
    idx = np.searchsorted(a[:, 0], b[:, 0])
    require(len(b) and np.all(idx < len(a)) and np.array_equal(a[idx, 0], b[:, 0]), path, 'time')
    a = a[idx]
    gaps = np.diff(np.r_[t0, b[:, 0], t0+WINDOW])
    require(np.all(gaps[:-1] > 0) and gaps.max() < .0021 and np.all(a[:, 13] == 0), path, 'gaps')
    require(np.isfinite(b).all() and np.isfinite(a).all(), path, 'required log fields missing')
    return a, b


def prepare(ex, jar, tmp):
    arc = ex/'archive'
    env = json.loads((arc/'environment.json').read_text())
    require(env['openrocket']=='23.09' and sha(jar)==env['jar_sha256']==JAR_ID, 'JAR')
    with (arc/'manifest.csv').open() as f:
        manifest = {(r['id'], r['model']):r for r in csv.DictReader(f)}
    for k, fname in [('traces', 'traces_100Hz.csv'), ('events', 'events.csv')]:
        require(sha(arc/fname)==env[k+'_sha256'], fname)
    work = []
    with (tmp/'index.tsv').open('w') as index:
        for row in main_rows():
            if row['wind_m_s']==0:
                continue
            key = row['id']
            paths = [ex/f/key for f in ('corners', 'main') if (ex/f/key).is_dir()]
            require(len(paths)==1, key, 'duplicate or missing directory')
            path = paths[0]
            rec = manifest[key, 'or']
            require(rec['jar_sha256']==JAR_ID and row['drag_mode']=='matched', key, 'mode')
            for name, field in [('states.csv','trace'),('events.csv','events'),('input.properties','input')]:
                require(sha(path/name)==rec[field+'_sha256'], key, name)
            files = {}
            for m in ('app','cross','or'):
                r = manifest[key,m]
                files[m] = arc/'inputs'/r['input']
                require(sha(files[m])==r['input_sha256'], key, m)
            require(manifest[key,'app']['input_sha256']==row['input_sha256'], key, 'grid hash')
            p, v = [json.loads(files[m].read_text()) for m in ('app','cross')]
            require(p['attitude']['mode']=='B' and not p['body']['crossflow_enabled']
                    and v['body']['crossflow_enabled'] and p['motor']['mode']=='curve', key, 'B')
            require(dict(v, body=dict(v['body'],crossflow_enabled=False))==p, key, 'non-matched')
            events = ref_events(path)
            t0 = events['LAUNCHROD']
            require(abs(t0-row['ref_exit_s'])<1e-9 and events['RECOVERY_DEVICE_DEPLOYMENT']>t0+WINDOW, key)
            a, b = aligned(path, t0)
            ref = tmp/(key+'.csv')
            dest = tmp/(key+'.parts')
            np.savetxt(ref, b[:, :3], delimiter=',', fmt='%.17g')
            print(files['or'], ref, dest, sep='\t', file=index)
            meta = dict(id=key, config=key.split('_')[1], rail_m=row['rail_m'], wind_m_s=row['wind_m_s'],
                        exit_proxy_deg=row['proxy_deg'], or_exit_s=t0, or_burnout_s=events['BURNOUT'],
                        n=len(b), first_s=b[0,0]-t0, last_s=b[-1,0]-t0,
                        rail_sha256=sha(path/'rail.csv'), states_sha256=rec['trace_sha256'],
                        events_sha256=rec['events_sha256'], or_input=rec['input_sha256'],
                        base_input=manifest[key,'app']['input_sha256'], cross_input=manifest[key,'cross']['input_sha256'])
            work.append((meta, p, v, a, b, dest))
    require(len(work)==200, 'windy grid')
    return work, env


def static_parts(jar, tmp):
    subprocess.run(['javac', '-proc:none', '-cp', jar, '-d', tmp, HERE/'RailStaticCoefficients.java'], check=True)
    with (tmp/'java.log').open('w') as f:
        subprocess.run(['java','-Xmx512m','-Djava.awt.headless=true','-Djava.util.prefs.userRoot='+str(tmp/'prefs'),
                        '--add-opens=java.base/java.lang=ALL-UNNAMED','-cp',os.pathsep.join(map(str,(tmp,jar))),
                        'RailStaticCoefficients',tmp/'index.tsv'], stdout=f, stderr=f, check=True)


def input_projection(a, wind):
    velocity = a[:, 4:7] - wind
    axis = a[:, 7:10]
    axis = axis/np.linalg.norm(axis, axis=1)[:,None]
    direction = np.cross(axis, velocity)
    perp = np.linalg.norm(direction, axis=1)
    rate = np.einsum('ij,ij->i', direction, a[:,10:13])/np.maximum(perp, 1.e-15)
    alpha = np.arctan2(perp, (axis*velocity).sum(axis=1))
    return np.linalg.norm(velocity,axis=1), alpha, perp, rate


def moment_and_damping(fd, t, mach, alpha, speed, q, temp, cg, pitch_rate, burnout):
    s = fd.p['attitude']
    b = fd.p['body']
    d = b['diameter_m']
    nozzle = fd.p['motor']['nozzle_position_m']
    if nozzle is None:
        nozzle = b['length_m']
    rho = 2*q/speed**2
    re = rho * speed * b['length_m']/dynamic_viscosity(temp)
    coeff = fd.aero.coeffs(mach, re, alpha, powered=t<burnout)
    _, cn, pitch = fd.angular.load(alpha, coeff.axial, cg)
    comps = fd.models.aerodynamics.normal_components(mach, re, alpha)
    mass = fd.mass.at(t)
    args = (q,fd.area,speed,comps,cg,mass.inertia_kg_m2,mass.mass_flow_kg_s,
            nozzle,s['pitch_damping_factor'])
    full = rotation_parameters(*args,s['jet_damping_factor']).damping_nms_rad
    aero = rotation_parameters(*args,0.).damping_nms_rad
    norm = pitch_rate/(q*fd.area*d)
    return cn, pitch/d, aero*norm, full*norm, mass.cg_m


def compare(meta, p, v, a, b, dest):
    key = meta['id']
    t, alpha, mach, pressure, cn, cd, net, _, cp, cg, temp, sound, *_, damp = b.T
    z = np.loadtxt(dest, delimiter=',',skiprows=1)
    require(np.array_equal(t,z[:,0]), key, 'Java alignment')
    _, cn2, cp2, cm_tip, nose, xn, tube, xt, fin, xf = z.T
    d = p['body']['diameter_m']
    common = (0.,0.,1.)
    fds = [FlightDynamics(u,build_motor(u),{},build_models(u),common,{}) for u in (p,v)]
    base, cross = fds
    require(base.angular and cross.angular and base.angular.force==0 and cross.angular.force>0, key)
    require(np.allclose(cd,p['body']['drag_coefficient'],atol=1e-9,rtol=0),key,'drag')
    wind = base.models.wind.velocity(0., (0.,0.,0.))
    vcheck, acheck, perp, rate = input_projection(a,wind)
    speed = mach*sound
    q = .5*pressure/(287.053*temp)*speed**2
    static = cm_tip-cn2*cg/d
    noise = net+damp-static
    log_closure = net+damp-cn*(cp-cg)/d
    t0, tb = meta['or_exit_s'],meta['or_burnout_s']
    dt = np.diff(np.r_[t0, (t[:-1]+t[1:])/2, t0+WINDOW])
    require(abs(dt.sum()-WINDOW)<1.e-10 and dt.min()>0, key, 'quadrature')
    ang = np.degrees(alpha)
    out = dict(time_s=t,tau_s=t-t0,weight_s=dt,powered=(t<tb)*1.,alpha_deg=ang,mach=mach,
               q_pa=q,air_m_s=speed,diameter_m=np.full(len(t),d),pitch_rate_rad_s=rate,
               transverse_m_s=perp,or_cg_m=cg,or_cp_log_m=cp,or_cn=cn,or_cm_log=net,
               or_damp=damp,or_cm_log_plus_damp=net+damp,or_cm_static=static,
               or_cm_log_resid=noise,or_cp_closure=log_closure,
               or_cp_eff_m=cg+d*safe_ratio(static,cn,CN_MIN),
               or_fin_cn=fin,or_fin_cp_m=xf,or_fin_cm=fin*(xf-cg)/d,
               or_body_cn=nose+tube,or_body_cm=(nose*(xn-cg)+tube*(xt-cg))/d,
               or_nose_cn=nose,or_tube_cn=tube,or_nose_cp_m=xn,or_tube_cp_m=xt)
    # Same logged time, Mach, dynamic pressure, CG, angle and pitch-plane rate.
    for name,fd in zip(('base','cross'),fds):
        values = np.array([moment_and_damping(fd,*map(float,args),tb)
                          for args in zip(t,mach,alpha,speed,q,temp,cg,rate)]).T
        normal, moment, daero, dtotal, masscg = values
        out[name+'_cn']=normal
        out[name+'_cm_static']=moment
        out[name+'_cp_eff_m']=cg+d*safe_ratio(moment,normal,CN_MIN)
        out[name+'_cm_net']=moment-dtotal
        if name=='base':
            out.update(app_cg_m=masscg, app_damp_aero=daero, app_damp_total=dtotal, app_damp_jet=dtotal-daero)
        else:
            require(np.array_equal(dtotal,out['app_damp_total']) and np.array_equal(daero,out['app_damp_aero'])
                    and np.array_equal(masscg,out['app_cg_m']), key, 'damping or CG changed')
    # Read the existing B equations by component. The fin part is shared.
    fac = np.sin(alpha)*np.cos(alpha)
    (ng, nx), (fg, fx) = base.aero.components
    out.update(app_fin_cn=fg*fac, app_fin_cp_m=np.full_like(t,fx),
               app_fin_cm=fg*fac*(fx-cg)/d, base_body_cn=ng*fac, base_body_cm=ng*fac*(nx-cg)/d)
    out.update(cross_body_cn=out['cross_cn']-fg*fac, cross_body_cm=out['cross_cm_static']-out['app_fin_cm'])
    require(np.allclose(out['base_cm_static'],out['base_body_cm']+out['app_fin_cm'],atol=1e-11,rtol=0), key)
    require(np.allclose(out['base_cn'],(ng+fg)*fac,atol=1e-11,rtol=0),key)
    out['cross_body_cp_m']=cg+d*safe_ratio(out['cross_body_cm'],out['cross_body_cn'],CN_MIN)
    out['or_body_cp_m']=cg+d*safe_ratio(out['or_body_cm'],out['or_body_cn'],CN_MIN)
    # Separate the side-area contribution from the potential nose term.
    # Read geometry from the pinned library, then verify against actual part totals.
    area, center, front = np.loadtxt(str(dest)+'.geometry', delimiter=',')
    ref_scale = 1.1*area/base.area
    gate = np.where((mach<.05)&(ang>45.),(mach/.05)**2,1.)
    side_cn = ref_scale*gate*np.sin(alpha)**2
    side_cm = side_cn*(center-cg)/d
    nose_pot_cn = 2*np.sin(alpha)
    nose_pot_cm = nose_pot_cn*(front-cg)/d
    out.update(or_lift_cn=side_cn,or_lift_cm=side_cm,
               cross_lift_cn=out['cross_cn']-out['base_cn'],
               cross_lift_cm=out['cross_cm_static']-out['base_cm_static'],
               or_nose_potential_cn=nose_pot_cn,or_nose_potential_cm=nose_pot_cm,
               or_lift_factor=gate)
    meta.update(shape=p['body']['nose_shape'],or_side_scale=ref_scale,app_side_scale=cross.angular.force,
                side_scale_pct=100*(cross.angular.force/ref_scale-1),
                or_side_x_m=center,app_side_x_m=cross.angular.center,
                side_x_diff_mm=1000*(cross.angular.center-center),
                fin_x_diff_mm=1000*(fx-xf[0]),
                body_cn_check=max(abs(nose_pot_cn+side_cn-out['or_body_cn'])),
                body_cm_check=max(abs(nose_pot_cm+side_cm-out['or_body_cm'])))
    # All OR comparisons are against archived totals, not assumed geometric equality.
    meta.update(diameter_m=d, cn_check=max(abs(cn2-cn)),cp_check_m=max(abs(cp2-cp)),
                cn_sum_check=max(abs(nose+tube+fin-cn)),cm_sum_check=max(abs(out['or_body_cm']+out['or_fin_cm']-static)),
                cm_check=max(abs(noise)),cg_diff_mm=max(abs(out['app_cg_m']-cg))*1e3,
                rate_sign_bad=int(np.sum((abs(damp)>1.e-9)&(perp>=.001)&(rate*damp<0))),
                max_alpha_diff_deg=max(abs(ang-np.degrees(acheck))),
                max_speed_diff_m_s=max(abs(speed-vcheck)),max_alpha_deg=max(ang))
    return out


def extract(ex,jar,tmp):
    tmp.mkdir(exist_ok=True, parents=True)
    work,env = prepare(ex,jar,tmp)
    print('Checked grid, hashes and time alignment',flush=True)
    static_parts(jar,tmp)
    print('Read static component coefficients',flush=True)
    blocks = []
    cases = []
    for args in work:
        blocks.append(compare(*args))
        cases.append(args[0])
    cols = {name:np.concatenate([b[name] for b in blocks]) for name in blocks[0]}
    cols['case_idx'] = np.repeat(np.arange(len(cases)), [c['n'] for c in cases])
    (tmp/'cases.json').write_text(json.dumps(cases, indent=2))
    np.savez(tmp/'all.npz',**cols)
    print(len(cols['case_idx']), {k:max(c[k] for c in cases) for k in list(cases[0])[16:]})
    for k,limit in [('cn_check',1.e-7),('cp_check_m',1.e-6),('cn_sum_check',1.e-7),
                    ('cm_sum_check',1.e-9),('cm_check',.0005001),('body_cn_check',1.e-7),('body_cm_check',1.e-6)]:
        require(max(c[k] for c in cases)<limit,k)
    (tmp/'verified.json').write_text(json.dumps(dict(
        os=platform.platform(), python=platform.python_version(), numpy=np.__version__,
        jdk=subprocess.check_output(['java','-version'],stderr=subprocess.STDOUT,text=True),
        archive=env, manifest_sha256=sha(ex/'archive'/'manifest.csv'),
        data_sha256=sha(tmp/'all.npz'), cases_sha256=sha(tmp/'cases.json'),
        sources={str(f.relative_to(HERE.parent)):sha(f) for f in [HERE/'rail_coefficients.py',
        HERE/'RailStaticCoefficients.java',*[HERE.parent/'rocket'/(n+'.py') for n in
        ('attitude','crossflow','dynamics','models','aerodynamics','geometry','mass','motor','wind')]]}
    ),indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for k in ('experiment','jar','work'):
        parser.add_argument('--'+k,type=Path,required=True)
    args=parser.parse_args()
    extract(args.experiment.resolve(),args.jar.resolve(),args.work.resolve())

