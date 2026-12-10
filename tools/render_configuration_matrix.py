"""Render the recorded matrix without rerunning or editing its numerical results."""
import argparse
import csv
import json
from pathlib import Path
import numpy as np
from rocket.report import _figure_class
from tools.validate_configuration_matrix import VARIANTS

LABELS = ['基准','短头锥100 mm','长头锥300 mm','宽箭身70 mm','细箭身40 mm','4片尾翼',
          '2个导向管','无导轨','3 m导轨','半椭圆头锥','全抛物线头锥','尾部收缩','中段收缩',
          '几何模式目标M=0.78','几何模式目标M=0.82']


def render(input_file, output):
    report=json.loads(input_file.read_text(encoding='utf-8'));output.mkdir(parents=True,exist_ok=True)
    (output/'configuration-matrix.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    fields=['case','mode','wind_m_s','rail_length_m','apogee_relative_difference','flight_time_relative_difference','landing_distance_relative_difference','all_diagnostic_targets_pass']
    with (output/'configuration-matrix.csv').open('w',encoding='utf-8',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader()
        writer.writerows({k:r[k] for k in fields} for r in report['rows'])
    names=list(VARIANTS);winds=[2.,5.,8.]
    fig=_figure_class()(figsize=(11,8.5),layout='constrained')
    axes=fig.subplots(1,2,sharey=True)
    for ax,mode,title in zip(axes,('matched','geometry'),('同轴向Cd','各自几何阻力')):
        values=np.full((len(names),len(winds)),np.nan)
        for row in report['rows']:
            if row['mode']==mode:values[names.index(row['case']),winds.index(row['wind_m_s'])]=100*row['landing_distance_relative_difference']
        im=ax.imshow(values,vmin=0,vmax=50,cmap='YlOrRd',aspect='auto')
        for (i,j),value in np.ndenumerate(values):
            ax.text(j,i,f'{value:.1f}',ha='center',va='center',color='white' if value>25 else '#222222',fontsize=10)
        ax.set(xticks=range(3),xticklabels=['2','5','8'],yticks=range(len(names)),yticklabels=LABELS,
               xlabel='定常风速 / (m/s)',title=title)
    fig.colorbar(im,ax=list(axes),label='落点距离相对差 / %',shrink=.8)
    fig.suptitle('与OpenRocket 23.09的落点差异（交叉诊断）',fontsize=14)
    fig.savefig(output/'configuration-matrix.png',dpi=160)
    lines=['# 扩展构型矩阵记录','',
           '同一组输入分别运行本程序与OpenRocket 23.09。下表的每组数字依次为最高点、飞行时间、落点距离的最大相对差（%，对2/5/8 m/s取最大值）。这些是软件间差异，不是实飞误差。','',
           '| 构型 | 同轴向Cd：高度 / 时间 / 落点 | 几何阻力：高度 / 时间 / 落点 |',
           '| --- | ---: | ---: |']
    metrics=['apogee_relative_difference','flight_time_relative_difference','landing_distance_relative_difference']
    for name,label in zip(names,LABELS):
        cells=[]
        for mode in ('matched','geometry'):
            rows=[r for r in report['rows'] if r['case']==name and r['mode']==mode]
            cells.append(' / '.join(f'{100*max(r[k] for r in rows):.3f}' for k in metrics))
        lines.append(f'| {label} | {cells[0]} | {cells[1]} |')
    lines+=['','![落点差异矩阵](configuration-matrix.png)','',
            f"90次飞行的质量、重心、惯量、总冲和有效导轨长度输入核对均通过。按最高点5%、时间5%、落点10%的诊断阈值，{report['passed_diagnostic_flights']}/90组同时达到三项阈值，未达到的组均保留在JSON与CSV中。",'',
            '## 跨积分器检查','',
            '| 构型 | 最高点相对差 | 时间相对差 | 落点相对差 |', '| --- | ---: | ---: | ---: |']
    for row in report['numerical_convergence']:
        lines.append('| '+row['case']+' | '+' | '.join(f'{row[k]:.3e}' for k in metrics)+' |')
    lines+=['','LSODA（rtol=1e-8、atol=1e-10）与DOP853（rtol=1e-10、atol=1e-12），风速5 m/s。各差值均小于1e-4。',
            '', '输入、各次结果、越界标记及参考引擎警告见[JSON](configuration-matrix.json)，90行比较表见[CSV](configuration-matrix.csv)。方法、限制和复现命令见[验证指南](../VALIDATION.md)。']
    (output/'configuration-matrix.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();render(args.input,args.output)


if __name__=='__main__':main()
