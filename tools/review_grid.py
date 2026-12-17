"""Reproduce the six output intervals with an unchanged observation grid."""
from pathlib import Path
import numpy as np

from rocket.calibration import fit_drag_scale
from rocket.project import load_project
from rocket.measurements import read_altimeter
from rocket.thrust_import import read_hx711_curve
from tools.review_features import table

ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/'examples/end_to_end'


def run():
    p=load_project(DATA/'project_A.json')
    p['motor']['curve']=read_hx711_curve(DATA/'hx711_synthetic.csv',segment='1',
                                         zero_force_n=.25,threshold_n=.1)['curve']
    record=read_altimeter(DATA/'altimeter_A.csv')
    rows=[]
    for step in (.05,.1,.25,.5,1.,2.):
        p['solver']['output_step_s']=step
        c=fit_drag_scale(p,record,k_bounds=(.2,3.),method='curve',
                         launch_time_s=2.,altitude_offset_m=100.)['calibration']
        rows.append(dict(step_s=step,k=c['fitted_k'],noise_m=c['height_noise_mad_m'],
                         lower=c['k_ci95'][0],upper=c['k_ci95'][1],combined_std=c['k_std'],
                         **c['k_std_components']))
    return rows


if __name__=='__main__':
    rows=run()
    table(ROOT/'validation/review/grid.csv',rows)
    span=np.ptp([r['k'] for r in rows])
    print('Range',span)
    if span>=1e-4:raise SystemExit(1)
