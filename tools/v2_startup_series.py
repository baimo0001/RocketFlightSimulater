"""Time the same packaged GUI launch repeatedly, without altering the OS cache.

The first call in a series is not described as a post-reboot observation
unless an earlier run on the same host and installation predates this boot.
No OS restart or cache manipulation is performed by this tool.
"""
import argparse
import ctypes
import hashlib
import json
from pathlib import Path
import platform
import re
import statistics
import subprocess
import sys
import tempfile
from time import monotonic, time


def boot_time():
    if sys.platform == 'darwin':
        r = subprocess.check_output(['/usr/sbin/sysctl','-n','kern.boottime'],text=True)
        return int(re.search(r'sec = (\d+)',r).group(1))
    if sys.platform == 'win32':
        ticks = ctypes.windll.kernel32.GetTickCount64
        ticks.restype = ctypes.c_uint64
        return int(time()-ticks()/1000)
    raise RuntimeError('Run on the native desktop package target')


def classify(current, previous):
    if previous is None:
        return 'first_in_series_boot_unverified'
    for key in ('host_install_sha256','app_sha256','input_sha256','launcher','method'):
        if current[key]!=previous[key]:
            raise ValueError('Not the same installation and launch method: '+key)
    if current['boot_epoch_s'] <= previous['end_epoch_s']:
        raise ValueError('No intervening system boot')
    return 'first_observed_in_series_after_new_boot'


def measure(launcher, project):
    with tempfile.TemporaryDirectory(prefix='startup-timing-') as scratch:
        target = Path(scratch)/'out'
        args = [*launcher,'--project',str(project),'--smoke-test',str(target),'--smoke-no-screenshots']
        started = monotonic()
        subprocess.run(args,check=True,cwd=scratch,timeout=120)
        if (target/'error.txt').is_file():
            raise RuntimeError((target/'error.txt').read_text(encoding='utf-8'))
        data = json.loads((target/'smoke.json').read_text(encoding='utf-8'))
        elapsed = data['window_ready_at']-started
        if not 0<elapsed<120 or not data['ok'] or data['status']!='landed':
            raise RuntimeError('Desktop smoke test failed')
        return elapsed


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('app',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('--count',type=int,default=6)
    p.add_argument('--after-reboot-of',type=Path)
    args = p.parse_args()
    if args.count<2 or args.output.exists():
        p.error('Need at least two launches and an unused result path')
    previous = (json.loads(args.after_reboot_of.read_text(encoding='utf-8'))
                if args.after_reboot_of else None)
    target = args.app.resolve()
    if sys.platform=='darwin':
        executable = target/'Contents/MacOS/RocketFlightSimulator'
        project = target/'Contents/Resources/examples/教学演示.json'
        launcher = ['/usr/bin/open','-W','-n',str(target),'--args']
    else:
        executable = target
        project = executable.parent/'_internal/examples/教学演示.json'
        launcher = [str(executable)]
    boot = boot_time()
    if previous and boot<=previous['end_epoch_s']:
        raise ValueError('No intervening system boot')
    timings = []
    for i in range(args.count):
        timings.append(measure(launcher,project))
        print(i+1, timings[-1],flush=True)
    # Fingerprint files *after* measurement, to avoid priming them first.
    sha = lambda b: hashlib.sha256(b).hexdigest()
    info = dict(boot_epoch_s=boot,end_epoch_s=time(),os=platform.platform(),arch=platform.machine(),
        launcher='open -W -n' if sys.platform=='darwin' else 'direct exe',
        method='v1 same packaged example to viewable Tk window alpha >= 0.99 including launch overhead',
        app_sha256=sha(executable.read_bytes()),input_sha256=sha(project.read_bytes()),
        host_install_sha256=sha((platform.node()+'\x00'+str(target)).encode()),
        os_verification_separately_measured=False,first_s=timings[0],subsequent_s=timings[1:],
        subsequent_median_s=statistics.median(timings[1:]),maximum_s=max(timings),
        over_3s=sum(v>3 for v in timings))
    info['first_label'] = classify(info,previous)
    args.output.write_text(json.dumps(info,indent=2)+'\n',encoding='utf-8')


if __name__=='__main__':
    main()
