"""Make an offline report from immutable results without evaluating holdout cases."""
import argparse
from base64 import b64encode
import csv
from html import escape
import json
from pathlib import Path

from tools.acceptance_review import metrics,checks,REVIEW
from tools.fit_review import read,KEYS,LABELS,matrix,roc
from tools.validation_design import DEST
from tools.review_features import table

NAMES=('离轨攻角','自由段峰值攻角','超过 10° 时长','超过 20° 时长','横向冲量代理量',
       '离轨速度','离轨风速比','自由段最小裕度','负裕度动压积分','横流开关的高度差',
       '横流开关的落点差','姿态档位的高度差','姿态档位的落点差')


def data(name):
    return json.loads((REVIEW/name).read_text(encoding='utf8'))


def csvrows(path):
    with path.open(encoding='utf8') as f:return list(csv.DictReader(f))


def single_curves():
    rows=read(DEST/'development.csv')
    x=matrix(rows,KEYS)
    curves=[]
    auc={}
    for label in LABELS:
        for j,key in enumerate(KEYS):
            r=roc([row[label] for row in rows],x[:,j])
            auc[label,key]=r['auc']
            curves.extend(dict(label=label,feature=key,**point) for point in r['points'])
    for row in csvrows(DEST/'feature_auc.csv'):
        if abs(float(row['auc'])-auc[row['label'],row['feature']])>1e-10:
            raise ValueError('AUC mismatch')
    table(DEST/'roc_features.csv',curves)
    return auc


def roc_chart(result):
    from matplotlib.figure import Figure
    from matplotlib import rc_context
    curves=csvrows(DEST/'roc_holdout.csv')
    with rc_context({'font.family':'DejaVu Sans','font.size':10,'svg.hashsalt':'rules-v3',
                     'axes.spines.right':False,'axes.spines.top':False,'axes.edgecolor':'#9babb5'}):
        fig=Figure(figsize=(10.5,4.25),layout='constrained')
        for ax,label,title in zip(fig.subplots(1,2),LABELS,['Apogee','2D landing']):
            ax.fill_between([0.,.1],.95,1.,color='#d2efe4',zorder=0)
            ax.plot([0,1],[0,1],ls='--',lw=1,color='#b2bec6')
            for name,color in zip((5,10,20),('#007e78','#284885','#9b71af')):
                tag=label.split('_')[0]+'_'+str(name)
                pts=[r for r in curves if r['target']==tag]
                auc=result['raw'][label]['roc'][tag]['auc']
                ax.plot([float(r['fpr']) for r in pts],[float(r['tpr']) for r in pts],
                        lw=2 if label==tag else 1.4,ls='-' if label==tag else '--',color=color,
                        label=f'{name}%    AUC {auc:.3f}')
            d=result['raw'][label]['warning']
            x,y=d['false_positive_rate'],d['recall']
            ax.scatter(x,y,s=80,edgecolor='white',color='#d55e00',zorder=5,label='Frozen notice')
            ax.annotate(f'({x:.1%}, {y:.0%})',(x,y),xytext=(50,-36),textcoords='offset points',
                        arrowprops=dict(arrowstyle='-',color='#c05b0a'),color='#a44500')
            ax.set(xlim=(-.02,1.01),ylim=(-.02,1.05),xlabel='False positive rate',ylabel='Recall')
            ax.set_title(title+'   /   n = 60',loc='left',fontweight='bold',color='#122e44')
            ax.grid(color='#e8edf0',lw=.7)
            ax.legend(loc='lower right',frameon=False)
        path=DEST/'roc_holdout.svg'
        fig.savefig(path,metadata={'Date':None})
    return path


def embedded(path):
    mime='image/svg+xml' if path.suffix=='.svg' else 'image/png'
    return 'data:'+mime+';base64,'+b64encode(path.read_bytes()).decode('ascii')


def tbl(cols,rows):
    def row(seq,tag='td'):
        return '<tr>'+''.join(f'<{tag}>'+escape(str(item))+f'</{tag}>' for item in seq)+'</tr>'
    return '<div class="scroll"><table><thead>'+row(cols,'th')+'</thead><tbody>'+''.join(row(r) for r in rows)+'</tbody></table></div>'


def num(x):
    return '—' if x is None else f'{x:.2f}'


def document(path,example=None):
    a=single_curves()
    m=metrics()
    graphic=roc_chart(m)
    cards=data('flight_cards.json')['cards']
    stats=data('statistics.json')
    pairs=data('coefficient_metrics.json')
    grid=csvrows(REVIEW/'grid.csv')
    result=checks()
    blocks=['''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>RocketFlightSimulator · 模型与预警验收</title>
<style>
*{box-sizing:border-box}body{margin:0;color:#20374a;background:#f4f6f6;font:16px/1.8 system-ui,"PingFang SC","Microsoft YaHei",sans-serif}
main{max-width:1050px;padding:0 4.6% 48px;margin:auto;background:#fff}
header{background:#11334b;color:#f8fcff;margin:0 -5.1% 30px;padding:42px 5% 36px}
header p{color:#d2e5ee;max-width:53em;margin:0}header small{color:#8bdbcc;letter-spacing:.09em}h1{font-size:clamp(26px,3.7vw,37px);margin:9px 0 14px;line-height:1.4}
h2{font-size:23px;margin:38px 0 14px;border-top:2px solid #c1d4db;padding-top:20px;break-after:avoid}
h3{font-size:18px;margin:24px 0 6px}p{margin:10px 0 16px}section{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:14px}
section div{border-top:4px solid #168783;padding:14px 14px 12px;background:#f0f8f6;font-size:14px}
section b{display:block;font-size:28px;line-height:1.4}.warn{color:#9b430b;background:#fff4e8;border-color:#dc7b34}
img{display:block;width:100%;height:auto;margin:20px auto 12px}a{color:#086d79}table{font-size:14px;border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
thead{color:#f0f7f9;background:#23455a}th,td{padding:8px 11px;border-bottom:1px solid #dee6e9;text-align:right;vertical-align:top;white-space:nowrap}
td:first-child,th:first-child{text-align:left}tr:nth-child(even) td{background:#f3f7f8}.cards td:last-child{white-space:normal;text-align:left;min-width:260px}
.scroll{overflow-x:auto;margin:12px 0 20px}small,figcaption{color:#536b7b;font-size:14px;line-height:1.65}
aside{padding:14px 17px;background:#fff4e8;border-left:4px solid #dc7b34;margin:18px 0 22px}
code{overflow-wrap:anywhere;font-size:13px}tr,img,aside{break-inside:avoid}
@media(max-width:520px){body{font-size:15px}main{padding:0 4% 28px}header{margin:0 -4.3% 22px}section{gap:8px}section div{padding:9px}}
@media print{main{padding:0}body{font-size:11pt}.scroll{overflow:visible}table{font-size:9pt}td,th{white-space:normal;padding:4px}header{margin:0;color:#163148;background:#fff}header p,header small{color:#28485c}*{print-color-adjust:exact}}
</style><main><header><small>ROCKETFLIGHTSIMULATOR　/　研究分支　·　未发布</small>
<h1>模型与误差预警验收</h1>
<p>新模型以 60 个构型、360 组工况开发。阈值冻结后，另用 60 个新构型各评估一次。最高点的点估计达到目标，二维落点误报率仍偏高。横流保持关闭。</p></header>
<section><div>可评估工况<b>58 / 60</b>2 组超出训练范围</div>
<div>最高点误报率<b>4.65%</b>召回 15 / 15</div>
<div class="warn">二维落点误报率<b>14.29%</b>召回 30 / 30</div>
<div class="warn">留一椭圆独立覆盖率<b>96.51%</b>要求 94.5% 至 95.5%</div></section>
<h2>01　独立验证中命中了哪些差异</h2>
<p>最高点以相对差超过 5% 标记。落点以水平位移向量之差超过 5 m 和参考水平距离的 10% 中较大者标记。范围、安全和标定提示单列。下表只计算冻结的提示阈值，误报分母为参考未超差数。</p>''']
    def rate(d,key):
        n=d['tp'] if key=='recall' else d['fp']
        denom=n+(d['fn'] if key=='recall' else d['tn'])
        return f'{n}/{denom} · {d[key]:.2%}'
    pre=[]
    for mode,name in [('assessed_only','可评估 58'),('operational','全体 60')]:
        for key,title in zip(LABELS,('最高点','二维落点')):
            row=m[mode][key]['warning']
            for metric,kind in [('recall','召回'),('false_positive_rate','误报')]:
                span=lambda z:' – '.join(f'{v:.2%}' for v in z)
                pre.append([name,title,kind,rate(row,metric),span(row[metric+'_wilson95']),
                            span(row['clustered'][metric]['interval95'])])
    blocks.append(tbl(['样本','输出','指标','计数与比率','Wilson 95%','构型自助法 95%'],pre))
    blocks.extend(['''<p>全体口径把未评估记为未发警报，两组恰好都未超差。构型自助法重复 2,000 次，全命中时重抽无法产生漏报，区间会退化。Wilson 下限分别为 79.61% 和 88.65%，尚不能断言总体召回率达到 95%。</p>''',
        '<img alt="独立集两输出三种标签的 ROC 曲线" src="'+embedded(graphic)+'">',
        '''<figcaption>曲线使用 60 组原始分数，含两组超范围样本，仅用于诊断。橙点是冻结提示阈值。浅绿区域表示误报不高于 10% 且召回至少 95% 的区域，验收要求误报严格低于 10%。</figcaption>
<aside>落点提示保留 0.170620。预先冻结的另一个工作点 0.465095 只有 28/30 召回，误报 2/28。没有用前瞻数据反选阈值。较高等级的落点预警精度为 29/32，最高点为 15/17，后者维持提示。两级都不剔除落点。</aside>
<h3>单特征区分能力</h3><p>以下 AUC 只来自开发集。横流开关造成的对应输出差异在两列中都具有较高区分能力。分数只表达与 OpenRocket 的差异。</p>'''])
    blocks.append(tbl(['开发特征','最高点 AUC','落点 AUC'],[[name,*[f'{a[label,key]:.4f}' for label in LABELS]]
        for name,key in zip(NAMES,KEYS,strict=True)]))
    blocks.append('''<h2>02　事件、标定与散布</h2>
<p>6 组无导轨工况通过起飞及事件时序检查。两类高度部署的额外延时从 0 s 改为 2 s 后，时刻分别后移 2 s。预览与积分共用环境。高级参数逐项覆盖，按变量名派生随机流。窗口 525、检查间隔 50 时，实际跨度为 550。</p>''')
    blocks.append(tbl(['输出步长 / s','曲线法 k','综合标准差','95% 区间'],[
        [r['step_s'],r['k'],f"{float(r['combined_std']):.5f}",f"{float(r['lower']):.5f} – {float(r['upper']):.5f}"] for r in grid]))
    blocks.append('''<p>标定用观测时刻的分段稠密输出。综合标准差用 2,048 次局部二次响应抽样，忽略交互项，固定对齐。下面是独立的测量噪声试验，固定其余输入，通过缓存的飞行响应曲线反演，不能据此推断多源联合区间的覆盖率。</p>''')
    blocks.append(tbl(['输入噪声 / m','平均估计 / m','相对偏差','覆盖次数','覆盖率','抛物线对照'],
        [[r['sigma_m'],f"{r['mean_estimate_m']:.5f}",f"{r['relative_bias']:.2%}",str(r['hits'])+'/500',
          f"{r['coverage']:.1%}",f"{z['coverage']:.1%}"] for r,z in zip(stats['noise'],stats['parabolic_control'])]))
    blocks.append('''<p>四档飞行曲线试验均在 93% 至 97% 内。理想抛物线对照中，0.08 m 的覆盖率为 97.6%，超出上限。</p>
<h3>独立二维正态样本的预测覆盖</h3><p>每轮用 48 个点拟合、512 个新点检验。下表的标准误按 4,096 轮覆盖率计算。留一方案取第 47 个顺序统计量，仍偏保守。</p>''')
    blocks.append(tbl(['方法','覆盖率','均值标准误','结论'],[[name,f"{s['coverage']:.3%}",f"{s['se']:.3%}",'通过' if s['accepted'] else '未通过']
        for name,s in zip(['留一距离','高斯 F','拆分保形'],[stats['ellipse'][k] for k in ('loo','gaussian','split')])]))
    if example:
        demo=json.loads((example/'risk_demo/result.json').read_text(encoding='utf8'))['summary']['layers']
        risk=demo['error_risk']
        blocks.append('<h3>报告中的两类样本</h3><img alt="全部落点和低风险子集椭圆" src="'+embedded(example/'risk_demo/dispersion_scatter.png')+'">')
        blocks.append(f"""<figcaption>合成展示例有 {demo['numerical']} 个数值落点，低风险 {risk['low']} 个，高风险 {risk['high']} 个，未评估 {risk['unassessed']} 个。该构型来自开发集，不计入独立成绩。原标定示例 48 个落点全部未评估，不绘制虚构的低风险椭圆。</figcaption>""")
    blocks.append('''<h2>03　横流采用检验</h2><p>沿用已看过的两批历史输入。表中每格为归一化二维误差的中位数与第 95 百分位。最后一列统计文献系数 1.1 相对关闭横流变差超过 1 个百分点的工况。</p>''')
    pp=[]
    for name,k in [('90 组 · B','training_B'),('30 组 · B','prospective_B'),('90 组 · A','training_A'),('30 组 · A','prospective_A')]:
        d=pairs[k]['vector']
        pp.append([name,*[f"{d[v]['median']:.2f} / {d[v]['p95']:.2f}" for v in ('base','both','galejs_upper')],d['both']['worse_by_over_1pp']])
    blocks.append(tbl(['历史组','关闭 / %','K = 1.1 / %','K = 1.5 / %','退化数'],pp))
    blocks.append('''<p>38 组退化案例做了时序对照，姿态和气动量差异早于横向位置差异。参考侧部分量由导出系数重建，阻尼口径仍不同。系数上界仅用于敏感性分析。未达到采用条件，版本保留 1.6.0。</p>
<h2>04　公开实飞证据</h2>
<p>17 份记录中，12 份复算上升段，1 份只支持摘要复算，4 份缺适配模型。已复算的 13 份均超出训练范围。没有可同时提供确认落点与匹配实测风、用于概率检验的记录。</p><div class="cards">''')
    blocks.append(tbl(['记录','类型','参考 / m','复算 / m','差异','限制'],[
        [c['name'],{'ascent':'上升','summary':'摘要','inventory':'缺条件'}[c['kind']],num(c['observed_m']),num(c['predicted_m']),
         (num(c['signed_error_pct'])+'%') if 'signed_error_pct' in c else '—',c['limitation'].replace('Different propulsion model','动力模型缺少适配器')]
        for c in cards]))
    blocks.append('''</div><h3>Valetudo 的公开摘要距离为 350.9 m</h3>
<p>以示例中启用的无风条件和 1 s 延时为基线。表内的 1 m/s 是未启用的参数，延时上下移 0.5 s 是敏感性试验，均无现场测量佐证。</p>''')
    blocks.append(tbl(['假设风速 / (m/s)','延时 / s','距离 / m','相对差'],[[r['speed_m_s'],r['delay_s'],num(float(r['distance_m'])),num(float(r['signed_error_pct']))+'%'] for r in csvrows(REVIEW/'valetudo_sensitivity.csv')]))
    blocks.append('''<p>Prometheus 定位记录有落地事件，水平距离中位数 1,172 m。遥测时间为 2022 年，已增加当日 GFS 历史预报复算，保留示例错年气象对照。Valkyrie 采用 2025 年发射日预报，假设当地 12 时，前后各移动两小时，复算最高点在 2206.16 至 2212.36 m 之间。Valetudo 缺原始轨迹。现有信息不能将两者的差异归于某个模型项。</p>
<h2>复现与来源</h2><p>源码包内的 <code>docs/REVIEW_V3.md</code> 列出测试命令和数据指纹。<code>python -m tools.acceptance_review</code> 会独立列出尚未达到的研究目标。当前检查中仍有 '''+str(sum(not x for x in result.values()))+''' 项未通过，含不同数据分组及对照。</p>
<p><a href="https://docs.rocketpy.org/en/latest/examples/index.html">RocketPy 实飞示例</a> · <a href="https://github.com/RocketPy-Team/RocketPy/tree/d703905101a7019ef54cc455af28d2dcff6b5dc2/docs/examples">固定版本记录</a> · <a href="https://open-meteo.com/en/docs/historical-forecast-api">NCEP GFS 历史预报</a> · <a href="https://open-meteo.com/en/docs/historical-weather-api">ERA5 再分析</a> · <a href="https://openrocket.sourceforge.net/techdoc.pdf">Niskanen §3.2.1</a> · <a href="https://apogeerockets.com/education/downloads/Newsletter470_Large.pdf#page=2">Galejs 原文再版</a></p>''')
    blocks.append('<small>规则 SHA-256　<code>'+m['sha256_rules']+'</code></small></main></html>')
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(''.join(blocks),encoding='utf8')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--example',type=Path)
    args=parser.parse_args()
    document(args.output,args.example)
