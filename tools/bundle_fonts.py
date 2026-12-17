"""Generate a relocatable index for Matplotlib's own bundled fonts only."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


def generate(out):
    from matplotlib import font_manager as fm
    with TemporaryDirectory() as tmp:
        path = Path(tmp)/f'fontlist-v{fm.FontManager.__version__}.json'
        fm.json_dump(fm.fontManager, path)
        data = json.loads(path.read_text(encoding='utf8'))
    for key in ('ttflist','afmlist'):
        data[key] = sorted((entry for entry in data[key]
                            if Path(entry['fname']).parts[:1]==('fonts',)
                            and '..' not in Path(entry['fname']).parts),
                           key=lambda entry:entry['fname'])
    if not any(f['name']=='DejaVu Sans' for f in data['ttflist']):
        raise ValueError('Bundled Matplotlib font index is unavailable')
    out.mkdir(exist_ok=True, parents=True)
    target = out/path.name
    target.write_text(json.dumps(data,sort_keys=True)+'\n',encoding='utf8')
    return target


if __name__=='__main__':
    print(generate(Path(sys.argv[1])))
