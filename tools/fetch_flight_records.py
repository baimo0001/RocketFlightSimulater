"""Download only inventoried RocketPy inputs at the pinned Git revision."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
from urllib.parse import quote
from urllib.request import urlopen
import time

from tools.flight_cards import OUTPUT,ROOT_URL,PIN
from tools.rules_dataset import verify_fingerprint


def matches(path,data,expected):
    if path.endswith('.ipynb'):
        actual=hashlib.sha1(b'blob %d\0'%len(data)+data).hexdigest()
    else:
        actual=hashlib.sha256(data).hexdigest()
    return actual==expected


def manifest():
    doc=json.loads((OUTPUT/'flight_cards.json').read_text(encoding='utf8'))
    verify_fingerprint(doc)
    if doc['commit']!=PIN:raise ValueError('Unexpected revision')
    items={}
    for card in doc['cards']:
        relative=card['source'].split('/blob/'+PIN+'/')[1]
        if not relative.startswith('docs/examples/'):raise ValueError(relative)
        items[relative]=card['notebook_sha1']
        for k,v in card['source_hashes'].items():
            if not k.startswith('data/') or items.setdefault(k,v)!=v:raise ValueError(k)
    return items


def fetch(base,offline=False):
    items=manifest()
    base=base.resolve()
    for key,value in sorted(items.items()):
        relative=PurePosixPath(key)
        target=(base/(relative.name if key.endswith('.ipynb') else key)).resolve()
        if not target.is_relative_to(base):raise ValueError(key)
        if target.exists():
            if not matches(key,target.read_bytes(),value):raise ValueError('Local copy differs: '+key)
            continue
        if offline:raise FileNotFoundError(target)
        for attempt in range(3):
            try:
                with urlopen(ROOT_URL+quote(key),timeout=60) as response:data=response.read()
                if not matches(key,data,value):raise ValueError('Remote fingerprint differs: '+key)
                break
            except OSError:
                if attempt==2:raise
                time.sleep(1+attempt)
        target.parent.mkdir(parents=True,exist_ok=True)
        with target.open('xb') as stream:stream.write(data)
    print('Verified',len(items),'files at',PIN)


if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('--source',type=Path,required=True)
    cli.add_argument('--offline',action='store_true')
    args=cli.parse_args()
    fetch(args.source,args.offline)
