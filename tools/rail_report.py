"""Render the 10-configuration study from existing CSVs. No simulation calls."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
from tools.rail_analysis import read,main_rows
from tools.rail_study import STUDY
from tools.rail_phases import PILOTS,PAIRS
from tools.rail_tables import interim,phase_table,windy,worst_replay


def compact(rows):
    return [{k:round(v,8) if isinstance(v,float) else v for k,v in r.items()} for r in rows]


def report(folder, out, root=STUDY):
    interim(out,root)
    phase_table(out,root)
    worst_replay(out,root)
    windy(out,folder,root)
    ids=PILOTS+PAIRS
    phases={r['id']+r['solver']:r for r in compact(read('phases',root)) if r['id'] in ids}
    curves=defaultdict(list)
    for r in read('pilot_curves',root):
        cols=['delta_tilt_deg','delta_alpha_deg','delta_down_v_m_s','delta_down_m',
              'delta_horizontal_speed_m_s','horizontal_pos_gap_m','axis_gap_deg','horizontal_vel_gap_m_s']
        curves[r['id']+r['solver']].append([round(r[k],6) for k in cols])
    base=main_rows(root)
    cf={r['id']:r for r in read('cross',root)}
    dots=[[r['id'],round(r['proxy_deg'],6),round(r['along_pct'],6),round(cf[r['id']]['along_pct'],6)]
          for r in base if r['wind_m_s']]
    metrics=json.loads((root/'diagnosis.json').read_text())
    data=dict(phases=phases,curves=curves,dots=dots,ids=ids,metrics=metrics,
              recovery=compact(read('descent',root)),summary=compact(read('crossflow_summary',root)),
              replay=compact([r for r in read('replay',root) if r['t_s']==2.]),
              scores=compact(read('holdout_auc',root)))
    # Guard the interpretation text, which accompanies this fixed numerical snapshot.
    if len(dots)!=200 or len(curves)!=20 or not all(len(a)==301 for a in curves.values()):
        raise ValueError('Incomplete archive')
    template=Path(__file__).with_suffix('.html').read_text()
    text=template.replace('/*STUDY*/',json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(',',':')))
    exits={r['id']+r['solver']:r['app_exit_s'] for r in base+list(cf.values()) if r['id'] in ids}
    text=text.replace('/*EXITS*/',json.dumps(exits))
    (out/'导轨归因与回放.html').write_text(text,encoding='utf-8')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for k in ('folder','out'):
        parser.add_argument('--'+k,type=Path,required=True)
    report(**vars(parser.parse_args()))
