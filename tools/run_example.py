"""Run the checked-in synthetic HX711 → calibration → dispersion example."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/'examples/end_to_end'
STEP_TIMEOUT_S=180


def run_example(output,trials=48,workers=2,with_holdout=False,with_diagnostic=False):
    output=output.resolve();output.mkdir(parents=True,exist_ok=True)
    metadata=json.loads((DATA/'metadata.json').read_text(encoding='utf-8'))
    def run(name,arguments):
        result=subprocess.run([sys.executable,str(ROOT/'app.py'),*map(str,arguments)],cwd=ROOT,
                              capture_output=True,text=True,timeout=STEP_TIMEOUT_S)
        (output/f'{name}.log').write_text(result.stdout+'\n'+result.stderr,encoding='utf-8')
        if result.returncode:raise RuntimeError(f'{name}: '+result.stderr[-1500:])
    calibration=output/'calibration';dispersion=output/'dispersion'
    run('calibration',['--project',DATA/'project_A.json','--thrust-csv',DATA/'hx711_synthetic.csv',
        '--thrust-segment','1','--thrust-zero','.25','--thrust-threshold','.1',
        '--calibrate',DATA/'altimeter_A.csv','--time-column','time_s','--altitude-column','altitude_m',
        '--time-unit','s','--altitude-unit','m','--launch-time','2','--altitude-offset','100',
        '--median-window','5','--export',calibration])
    fitted=json.loads((calibration/'result.json').read_text(encoding='utf-8'))
    k=fitted['calibration']['fitted_k']
    if abs(k-metadata['expected_k'])>.01:raise AssertionError(f'Synthetic k recovery failed: {k}')
    if not fitted['project']['motor']['measurement']['raw_samples']:raise AssertionError('Raw thrust provenance missing')
    run('dispersion',['--project',calibration/'project.json','--monte-carlo',trials,'--workers',workers,
                      '--mc-config',DATA/'dispersion.json','--export',dispersion])
    trials_result=json.loads((dispersion/'result.json').read_text(encoding='utf-8'))
    summary=dict(data_kind=metadata['data_kind'],fitted_k=k,expected_k=metadata['expected_k'],
                 k_absolute_difference=abs(k-metadata['expected_k']),
                 calibrated_project='calibration/project.json',overlay='calibration/calibration.png',
                 dispersion_report='dispersion/report.html',
                 trials_completed=trials_result['completed'],valid_landings=trials_result['summary']['counts']['valid_landings'],
                 diagnostic_landings=trials_result['summary']['counts']['invalid_model'],
                 numerical_landings=sum(r['status']=='landed' for r in trials_result['trials']),
                 raw_thrust_points=len(fitted['project']['motor']['measurement']['raw_samples']))
    if trials_result['completed']!=trials or summary['numerical_landings']!=trials:
        raise AssertionError('Synthetic dispersion did not complete numerically; inspect trial errors')
    if summary['valid_landings']/trials < .8 or trials_result['summary']['ellipse'] is None:
        raise AssertionError('Tutorial eligible fraction below 80%; inspect the example inputs and rules')
    summary['valid_fraction']=trials_result['summary']['selection']['valid_fraction_completed']
    summary['valid_ellipse_coverage_all_landings']=trials_result['summary']['selection']['valid_ellipse_coverage_all_landings']
    summary['model_sensitivity']=trials_result['summary']['layers']['error_risk']
    summary['calibration_extrapolations']=sum(
        any(flag.startswith('calibration_extrapolation_') for flag in r['scope_flags']) for r in trials_result['trials'])
    summary['sensitivity_notices']=sum(bool(r['error_flags']) for r in trials_result['trials'])
    if trials>=48:
        # Additional paired example, excluded from historical validation.
        run('risk_demo',['--project',DATA/'risk_demo.json','--monte-carlo',trials,'--workers',workers,
                         '--mc-config',DATA/'risk_dispersion.json','--export',output/'risk_demo'])
        demo=json.loads((output/'risk_demo/result.json').read_text(encoding='utf-8'))['summary']
        summary['risk_example']=dict(report='risk_demo/report.html',layers=demo['layers'])
        if not demo['all_landings']['ellipse'] or not demo['low_risk']['ellipse']:
            raise AssertionError('Missing tutorial prediction regions')
    if with_diagnostic:
        run('diagnostic',['--project',DATA/'diagnostic_project.json','--monte-carlo',trials,'--workers',workers,
                         '--mc-config',DATA/'diagnostic_dispersion.json','--export',output/'diagnostic'])
        diagnostic=json.loads((output/'diagnostic/result.json').read_text(encoding='utf-8'))
        summary['diagnostic_case']=dict(report='diagnostic/report.html',
            numerical_landings=diagnostic['summary']['all_landings']['count'],
            **{k:diagnostic['summary']['counts'][k] for k in ('valid_landings','invalid_model')},
            warned=sum(bool(r['assessment'].get('error_flags') or r['assessment'].get('scope_flags') or r['assessment'].get('launch_flags')) for r in diagnostic['trials']))
        if diagnostic['summary']['all_landings']['count']!=trials or summary['diagnostic_case']['warned']!=trials:
            raise AssertionError('Dedicated diagnostic case no longer demonstrates warning-only numerical landings')
    if with_holdout:
        run('leave_one_out',['--project',DATA/'project_A.json','--leave-one-out',DATA/'leave_one_out.json',
                            '--median-window','5','--export',output/'holdout'])
        summary['holdout']='holdout/leave_one_out.json'
    (output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--trials',type=int,default=48)
    parser.add_argument('--workers',type=int,default=2)
    parser.add_argument('--with-holdout',action='store_true')
    parser.add_argument('--with-diagnostic',action='store_true')
    args=parser.parse_args();print(json.dumps(run_example(args.output,args.trials,args.workers,args.with_holdout,args.with_diagnostic),ensure_ascii=False,indent=2))


if __name__=='__main__':main()
