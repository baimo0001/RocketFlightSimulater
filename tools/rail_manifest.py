"""Per-run records for comparison studies. Original OR properties are hashed byte for byte."""
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import platform
import subprocess
import sys
import zipfile

import numpy as np
import scipy
from tools.rules_dataset import canonical, write_json


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


@lru_cache(None)
def runtime(jar=None):
    host = platform.platform()
    if sys.platform=='darwin':
        host=' '.join(subprocess.check_output(['sw_vers'],text=True).split())+' '+platform.machine()
    result=dict(os=host,python=platform.python_version(),numpy=np.__version__,scipy=scipy.__version__)
    if jar:
        with zipfile.ZipFile(jar) as z:
            props=z.read('build.properties').decode().splitlines()
        result.update(openrocket=next(v.split('=')[1] for v in props if v.startswith('build.version=')),
                      jar_sha256=sha(jar),jdk=' | '.join(subprocess.check_output(
                          ['java','-version'],stderr=subprocess.STDOUT,text=True).strip().splitlines()),
                      javac=subprocess.check_output(['javac','-version'],stderr=subprocess.STDOUT,text=True).strip())
    return result


def log_input(path,engine,project=None,jar=None):
    file=path/'input.properties' if engine=='or' else path/(engine+'.json')
    if project is not None:file.write_bytes(canonical(project))
    write_json(path/(engine+'-runtime.json'),dict(engine=engine,input_sha256=sha(file),**runtime(jar)))

