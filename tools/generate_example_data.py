"""Generate the public synthetic thrust/altimeter example; no measured flight data."""
import argparse
import copy
import csv
import json
from pathlib import Path
import numpy as np
from rocket.project import default_project
from rocket.pipeline import run_project
from rocket.thrust_import import read_hx711_curve


def generate(directory):
    directory.mkdir(parents=True,exist_ok=True)
    p=default_project();original=p['motor']['curve']
    raw=directory/'hx711_synthetic.csv'
    with raw.open('w',encoding='utf-8',newline='') as stream:
        writer=csv.writer(stream);writer.writerow(['elapsed_ms','segment','force_N'])
        for ms in range(0,3501,10):
            force=.25+float(np.interp(ms*.001-1,[r[0] for r in original],[r[1] for r in original],left=0.,right=0.))
            writer.writerow([ms,'1',f'{force:.8f}'])
    imported=read_hx711_curve(raw,segment='1',zero_force_n=.25,threshold_n=.1)
    with (directory/'thrust_si.csv').open('w',encoding='utf-8',newline='') as stream:
        writer=csv.writer(stream);writer.writerow(['time_s','thrust_n']);writer.writerows(imported['curve'])
    p['motor'].update(mode='curve',curve=imported['curve'])
    p['body'].update(drag_model='geometry',drag_scale=1.)
    p['wind'].update(mode='constant',speed_m_s=0.,gust_enabled=False)
    p['attitude']['mode']='B'
    p['name']='合成示例A';p['notes']='公开合成数据，用于学习导入、标定和散布流程，不是实飞记录。'
    # Keep the public input readable by the released v1.5.0 desktop application.
    p['schema_version']=2
    for key in ('nose_shape','transition_length_m','transition_position_m','aft_diameter_m'):p['body'].pop(key)
    known_k=1.3;manifest=[];truths={}
    for label,seed,payload_delta in [('A',4610,0.),('B',4611,.01)]:
        project=copy.deepcopy(p);project['name']='合成示例'+label
        project['body']['parts'][-1]['mass_kg']+=payload_delta
        (directory/f'project_{label}.json').write_text(json.dumps(project,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        truth=copy.deepcopy(project);truth['body']['drag_scale']=known_k
        result=run_project(truth);flight=result['flight'];samples=flight['samples']
        times=np.arange(0,flight['summary']['flight_time_s']+4.,.05)
        heights=np.interp(times-2.,[r['time_s'] for r in samples],[r['altitude_m'] for r in samples],left=0.,right=0.)
        heights+=100.+np.random.default_rng(seed).normal(0,.08,len(times))
        deployment=next(e['time_s'] for e in flight['events'] if e['event']=='deployment')
        spike=int(np.argmin(abs(times-(deployment+2.+.1))));heights[spike]+=600.
        filename=f'altimeter_{label}.csv'
        with (directory/filename).open('w',encoding='utf-8',newline='') as stream:
            writer=csv.writer(stream);writer.writerow(['time_s','altitude_m'])
            writer.writerows((f'{t:.3f}',f'{h:.6f}') for t,h in zip(times,heights))
        manifest.append(dict(project=f'project_{label}.json',csv=filename,time_column='time_s',altitude_column='altitude_m',
                             time_unit='s',altitude_unit='m',launch_time_s=2.,altitude_offset_m=100.))
        truths[label]=dict(seed=seed,initial_mass_kg=result['analysis']['initial_mass_kg'],
                          apogee_m=flight['summary']['apogee_m'],pressure_spike_time_s=float(times[spike]))
    (directory/'leave_one_out.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    config=dict(trials=48,workers=2,seed=7701,auto_stop=False,attitude_mode='B',
                wind_speed_mean_m_s=3.,wind_speed_std_m_s=.3,wind_direction_mean_deg=0.,wind_direction_std_deg=5.,
                thrust_error_pct=1.,mass_error_pct=.5,density_error_pct=1.,rail_error_deg=.2)
    (directory/'dispersion.json').write_text(json.dumps(config,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    metadata=dict(data_kind='synthetic',license='MIT',expected_k=known_k,altimeter_noise_std_m=.08,
                  single_sample_pressure_spike_m=600.,sensor_ignition_time_s=2.,altitude_offset_m=100.,
                  thrust_import=dict(segment='1',zero_force_n=.25,threshold_n=.1),flights=truths,
                  generator='python -m tools.generate_example_data',
                  scope='Generated with the production solver plus fixed random noise. This is a workflow/self-consistency example, not independent real-flight validation.')
    (directory/'metadata.json').write_text(json.dumps(metadata,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return metadata


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();print(json.dumps(generate(args.output),ensure_ascii=False,indent=2))


if __name__=='__main__':main()
