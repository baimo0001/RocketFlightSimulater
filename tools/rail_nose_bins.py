"""Before/after statistics on the SAME observations. Omit poorly defined CP in either variant."""
import csv,gzip,json
import numpy as np
from tools.rail_nose_events import env,require,csvfile,read,sha
from tools.rail_full_compare import BINS

def run():
    out=env('NOUT')
    path=out/'同状态逐点.csv.gz'
    diam={r['id']:json.loads((env('EX')/'archive/inputs'/(r['id']+'_cross.json')).read_text())['body']['diameter_m']
          for r in read(out/'同状态校验.csv')}
    fields=['alpha_deg','cn_or','cn_1110','cn_1111','cm_or','cm_1110','cm_1111','cp_or_m','cp_1110_m','cp_1111_m',
            'delta_cn','delta_cm','delta_cp_cal','near','early','coast','gate','mach']
    def points():
        with gzip.open(path,'rt',encoding='utf-8-sig') as f:
            rd=csv.reader(f)
            h=next(rd)
            take=[h.index(c) for c in fields]
            for r in rd:
                yield [int(r[1]=='OR'),diam[r[0]]]+[float(r[j]) if r[j] else np.nan for j in take]
    array=np.array(list(points()),float)
    require(array.shape==(544417,20),'points')
    bands=[]
    for src in ['OR','APP']:
        selected=array[array[:,0]==int(src=='OR')]
        d=selected[:,1]
        t=dict(zip(fields,selected[:,2:].T))
        ang=t['alpha_deg']
        ok=np.isfinite(t['cp_or_m']+t['cp_1110_m']+t['cp_1111_m'])
        require(np.nanmax(abs(t['delta_cp_cal']-(t['cp_1111_m']-t['cp_or_m'])/d))<1e-8,'cp')
        for col in ('cn','cm'):
            require(np.max(abs(t['delta_'+col]-t[col+'_1111']+t[col+'_or']))<2e-8,'coefficients')
        masks={'all':ang>=0,'early':t['early']==1,'near':t['near']==1,'over90':ang>90,'low':t['mach']<.05,
               'coast_gate':(t['gate']==1)&(t['coast']==1)}
        masks.update({f'{a:g}-{min(180,b):g}':(ang>=a)&(ang<b) for a,b in zip(BINS,BINS[1:])})
        masks.update({name:(ang>=a)&(ang<b) for name,a,b in [('under12',0,12),('12to25',12,25),('25to45',25,45),('45to90',45,90)]})
        for name,m in masks.items():
            if not m.any():continue
            row=dict(source=src,band=name,n=int(m.sum()),cp_both_n=int((m&ok).sum()))
            for mode in ('1110','1111'):
                for c in ('cn','cm','cp'):
                    a=(t[c+'_'+mode]-t[c+'_or'])[m] if c!='cp' else ((t['cp_'+mode+'_m']-t['cp_or_m'])/d)[m&ok]
                    for suffix,pct in [('med',50),('p95',95),('max',100)]:
                        row[c+'_'+mode+'_'+suffix]=np.percentile(abs(a),pct) if len(a) else ''
            bands.append(row)
    csvfile(out/'同状态开关前后分箱.csv',bands)
    for r in bands:
        if r['band'] in ('under12','12to25','25to45','45to90','over90','near','coast_gate','all'):
            print(r['source'],r['band'],r['n'],r['cp_both_n'],*[round(z,6) for c,z in r.items() if c.endswith('p95')])
    f=env('NEW')/'窗口分组.csv'
    require(sha(f)==json.loads((env('NEW')/'清点.json').read_text())['files'][f.name],'old summaries')
    key=lambda r:(r['source'],r['group'],r['window'])
    old={key(r):r for r in read(f)}
    joined=[]
    for r in read(out/'窗口分组.csv'):
        before=old[key(r)]
        keys=['source','group','window','n_points','n_cases']
        require(all(r[k]==before[k] for k in keys),'membership')
        a={k:r[k] for k in keys}
        for name,arr in [('1110',before),('1111',r)]:
            a.update({name+'_'+k:v for k,v in arr.items() if k.endswith('_rms_median')})
        joined.append(a)
    csvfile(out/'窗口对照.csv',joined)

if __name__=='__main__':run()

