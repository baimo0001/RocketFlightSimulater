"""Offline viewer for event-aligned discrepancies and equal-weight paired scatter."""
import argparse, json
from pathlib import Path
from tools.rail_complement_summary import read
from tools.rail_full_stages import E
from tools.rail_coefficients import require

def write(out):
    data=read(out/'事件与阶段逐组.csv')
    pair={(r['id'],r['F']+r['M']):r for r in read(out/'阻尼等权分歧.csv')}
    rms={r['id']:r for r in read(out/'窗口逐组.csv') if r['source']=='OR' and r['window']=='early'}
    items=[]
    for r in data:
        k=r['id']
        def at(n):return [float(r[e+'_'+n]) for e in E]
        models={}
        for f in ('00','01','10','11'):
            a=pair[k,f]
            models[f]=[float(a[n]) for n in ('original_pct','reference_pct','half_gap_pp','sigma_form_m','original_e_m','original_n_m','reference_e_m','reference_n_m')]
        items.append(dict(key=k[5:],angle=float(r['alpha_exit_deg']),fail=int(r['fail']),flip=int(r['tumble']),
            m=at('cum_m'),dc=at('cum_pp'),inc=at('incr_pp'),v=at('dv_ms'),ap=at('app_s'),ref=at('ref_s'),pair=models,
            rms=[float(rms[k][f+'_rms']) for f in ('m_static_mNm','m_nose_mNm','m_other_mNm','m_damp_mNm')]))
    require(len(items)==200 and sum(a['flip'] for a in items)==8,'selection')
    html=(Path(__file__).with_suffix('.html')).read_text(encoding='utf-8')
    (out/'工况对照.html').write_text(html.replace('__PAYLOAD__',json.dumps(items,allow_nan=False,separators=(',',':'))),encoding='utf-8')
if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--out',type=Path,required=True)
    write(p.parse_args().out)
