"""First launch on a separate runner, OS assessment and two full packaged self-checks."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time
import zipfile

from tools.v2_startup_series import boot_time, measure


def verify(command, target):
    start=time.monotonic()
    try:
        proc=subprocess.run(command,capture_output=True,text=True,timeout=120)
    except subprocess.TimeoutExpired:
        return dict(status='timeout',elapsed_s=time.monotonic()-start)
    return dict(status=proc.returncode,elapsed_s=time.monotonic()-start,
                response=(proc.stdout+proc.stderr).replace(str(target),'package').strip()[:320])


def run(archive,out):
    out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='package-check-') as tmp:
        root=Path(tmp)
        if sys.platform=='darwin':
            subprocess.run(['ditto','-x','-k',archive,root],check=True)
            app=root/'RocketFlightSimulator.app'
            binary=app/'Contents/MacOS/RocketFlightSimulator'
            launcher=['/usr/bin/open','-W','-n',str(app),'--args']
            sample=app/'Contents/Resources/examples/教学演示.json'
        elif sys.platform=='win32':
            with zipfile.ZipFile(archive) as bundle:
                bundle.extractall(root)
            binary=root/'RocketFlightSimulator/RocketFlightSimulator.exe'
            launcher=[str(binary)]
            sample=binary.parent/'_internal/examples/教学演示.json'
        else:
            raise RuntimeError('Native desktop OS required')
        data=dict(os=platform.system(),arch=platform.machine(),cores=os.cpu_count(),
                  uptime_s=time.time()-boot_time(),label='first observation on a separate runner')
        data['first_s']=measure(launcher,sample)
        data['subsequent_s']=[measure(launcher,sample) for _ in range(2)]
        if sys.platform=='darwin':
            # Opening an app can write FinderInfo. Verify the untouched ZIP on a fresh extraction.
            clean=root/'verify'
            clean.mkdir()
            subprocess.run(['ditto','-x','-k',archive,clean],check=True)
            start=time.monotonic()
            subprocess.run(['codesign','--verify','--deep','--strict',clean/app.name],check=True)
            data['clean_signature_check_s']=time.monotonic()-start
            subprocess.run(['codesign','--verify','--deep',app],check=True)
            data['assessment']=verify(['spctl','--assess','--type','execute','--verbose=2',app],app)
        else:
            data['assessment']=verify(['powershell','-NoProfile','-Command',
                "(Get-AuthenticodeSignature -LiteralPath '"+str(binary).replace("'","''")+"').Status.ToString()"],binary)
        data['zip_sha256']=hashlib.sha256(archive.read_bytes()).hexdigest()
        print(json.dumps(data),flush=True)
        (out/'launch.json').write_text(json.dumps(data,indent=2)+'\n',encoding='utf8')
        reports=[]
        for n in (1,2):
            path=(out/f'check-{n}.json').resolve()
            run=subprocess.run([binary,'--platform-check','--check-output',path],timeout=1200)
            result=json.loads(path.read_text(encoding='utf8'))
            print(json.dumps(result),flush=True)
            if (run.returncode or not result['passed'] or result['count']!=100
                or result['failures'] or not result['platform']['packaged']):
                raise ValueError('Packaged platform check failed')
            reports.append(result)
        if reports[0]!=reports[1]:
            raise ValueError('Packaged self-check did not reproduce exactly')


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('directory',type=Path)
    p.add_argument('out',type=Path)
    args=p.parse_args()
    bundle,=args.directory.glob('*.zip')
    run(bundle,args.out)
