"""Join reference, feature and prediction records into one B-mode row per case."""
import csv
import io
import json

from tools.rules_dataset import DATA, FEATURES, verify_cases, verify_fingerprint


def read(name):
    return json.loads((DATA / (name + '.json')).read_text(encoding='utf-8'))


def case_table(prospective):
    manifest = read('prospective_inputs' if prospective else 'training_inputs')
    data = read('prospective' if prospective else 'paired')
    evaluation = read('prospective_evaluation' if prospective else 'evaluation')
    rules = read('rules_v2')
    verify_fingerprint(rules)
    verify_cases(data, manifest, 30 if prospective else 90)
    if prospective:
        verify_fingerprint(evaluation)
        if evaluation['rules_sha256'] != rules['sha256']:
            raise ValueError('Prospective predictions use different rules')
    elif rules['dataset_sha256'] != data['sha256']:
        raise ValueError('Training features differ from frozen rules')
    if evaluation['dataset_sha256'] != data['sha256']:
        raise ValueError('Evaluation does not match features')

    indexed = {(r['id'], r['model']): r for r in data['rows'] if r['attitude'] == 'B'}
    predictions = {}
    for model, result in evaluation['models'].items():
        for output in ('apogee', 'landing'):
            label = output + '_label'
            if prospective:
                source = result['outputs'][label]['metrics']['notice']['predictions']
            else:
                source = result[label]['outer_predictions']
            if len(source) != len(manifest['rows']):
                raise ValueError('Incomplete predictions')
            for p in source:
                predictions[p['id'], model, output] = p

    stream = io.StringIO()
    writer = None
    for case in sorted(manifest['rows'], key=lambda r: r['id']):
        identifier = case['id']
        ref = case['reference']
        record = dict(id=identifier, configuration=case['configuration'],
                      evaluation='frozen' if prospective else 'outer_LOCO',
                      drag_mode=case['drag_mode'], wind_m_s=case['wind_m_s'],
                      rail_length_m=case['project']['launch']['rail_length_m'])
        if prospective:
            record['seed'] = case['seed']
        details = dict(openrocket_apogee_m=ref['apogee_m'], openrocket_distance_m=ref['distance_m'])
        for model in ('legacy', 'crossflow'):
            row = indexed[identifier, model]
            for output in ('apogee', 'landing'):
                p = predictions[identifier, model, output]
                if p['label'] != row[output + '_label'] or p['configuration'] != case['configuration']:
                    raise ValueError(f'{identifier}: label or configuration mismatch')
                notice = p['prediction' if prospective else 'notice']
                prefix = f'{model}_{output}_'
                record[prefix + 'result'] = ('T' if notice == p['label'] else 'F') + ('P' if notice else 'N')
                details[prefix + 'label'] = int(p['label'])
                details[prefix + 'notice'] = int(notice)
                details[prefix + 'score'] = p['score']
            for field in (*FEATURES[2:], 'alpha_over_5_all_duration_s', 'lateral_impulse_proxy_all_pa_s',
                          'apogee_m', 'distance_m', 'apogee_relative_error', 'landing_absolute_error_m',
                          'landing_relative_error', 'landing_normalized_error'):
                details[model + '_' + field] = row[field]
        record.update(details)
        if writer is None:
            writer = csv.DictWriter(stream, fieldnames=list(record), lineterminator='\n')
            writer.writeheader()
        writer.writerow(record)
    return stream.getvalue()


def write_tables():
    for name in ('training', 'prospective'):
        content = case_table(name == 'prospective')
        with (DATA / f'{name}_cases.csv').open('w', encoding='utf-8', newline='') as stream:
            stream.write(content)


if __name__ == '__main__':
    write_tables()
