"""CI: regenerate the 90 features, then compare nested LOCO metrics to baseline."""
import argparse
import json
from pathlib import Path
from tools.rules_dataset import DATA, generate, verify_cases, verify_fingerprint
from tools.error_warning_fit import fit_output


def check(data,baseline):
    for model in ('legacy','crossflow'):
        rows=[r for r in data['rows'] if r['model']==model and r['attitude']=='B']
        for label in ('apogee_label','landing_label'):
            _,report=fit_output(rows,label)
            for kind,metrics in report['nested_metrics'].items():
                reference=baseline['models'][model][label]['nested_metrics'][kind]
                # Undefined recall/precision (no positives/predictions) is never a success.
                for key in ('tp','fp','fn','tn'):
                    if not isinstance(metrics[key],int):raise AssertionError('Invalid confusion counts')
                if reference['recall'] is not None and (metrics['recall'] is None or metrics['recall']+1e-12<reference['recall']):
                    raise AssertionError(f'{model}/{label}/{kind}: recall regressed')
                if reference['false_positive_rate'] is not None and (metrics['false_positive_rate'] is None or metrics['false_positive_rate']>reference['false_positive_rate']+1e-12):
                    raise AssertionError(f'{model}/{label}/{kind}: false positives increased')
                if reference['precision'] is not None and (metrics['precision'] is None or metrics['precision']+1e-12<reference['precision']):
                    raise AssertionError(f'{model}/{label}/{kind}: precision regressed')
            print(model,label,'baseline held (not a target-achievement claim)',flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--workers',type=int,default=2)
    parser.add_argument('--output',type=Path,default=Path('validation/generated-rules/paired.json'))
    parser.add_argument('--existing',type=Path)
    args=parser.parse_args()
    manifest=json.loads((DATA/'training_inputs.json').read_text())
    rules=json.loads((DATA/'rules_v2.json').read_text())
    verify_fingerprint(manifest);verify_fingerprint(rules)
    if rules['inputs_sha256']!=manifest['sha256']:raise AssertionError('Inputs differ from the frozen rules')
    data=json.loads(args.existing.read_text()) if args.existing else generate(manifest,args.output,attitudes=('B',),workers=args.workers)
    verify_cases(data,manifest,90)
    baseline=json.loads((DATA/'evaluation.json').read_text())
    if baseline['dataset_sha256'] != rules['dataset_sha256']:
        raise ValueError('Wrong baseline dataset')
    for name,model in rules['models'].items():
        for label,output in model['outputs'].items():
            if baseline['models'][name][label]['nested_metrics'] != output['nested_metrics']:
                raise ValueError(f'{name}/{label}: metrics differ from frozen rules')
    check(data,baseline)


if __name__=='__main__':main()
