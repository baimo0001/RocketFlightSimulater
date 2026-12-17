"""Monitor physical footprint of the actual JSONL command on macOS."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time


def sample(pid, tmp):
    tree = subprocess.check_output(['ps', '-axo', 'pid=,ppid=,%cpu='], text=True)
    stat = [(int(p), int(parent), float(cpu)) for p, parent, cpu in
            (line.split() for line in tree.splitlines())]
    ids = {pid}
    while True:
        children = {p for p, parent, _ in stat if parent in ids}
        if not children - ids:
            break
        ids.update(children)
    tmp.unlink(missing_ok=True)
    cmd = ['footprint', '-f', 'bytes', '-j', str(tmp)]
    for process in sorted(ids):
        cmd.extend(['-p', str(process)])
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=True)
    data = json.loads(tmp.read_text())
    sizes = {p['pid']: p['footprint'] for p in data['processes']}
    if ids != set(sizes) or data['bytes per unit'] != 1:
        raise ValueError('Incomplete physical footprint sample')
    return dict(processes=len(ids), parent_bytes=sizes[pid], total_bytes=sum(sizes.values()),
                cpu_fraction=sum(cpu for p, _, cpu in stat if p in ids)/100/os.cpu_count())


def run(out, count, workers, interval):
    dest = out / f'{count}.jsonl'
    config = out / 'config.json'
    config.write_text(json.dumps(dict(wind_speed_mean_m_s=3., attitude_mode='B')), encoding='utf8')
    cmd = [sys.executable, 'app.py', '--project', 'examples/教学演示.json',
           '--monte-carlo', str(count), '--seed', '12345', '--workers', str(workers),
           '--mc-config', str(config), '--trials-jsonl', str(dest)]
    start = time.monotonic()
    samples = []
    missed = 0
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True) as proc:
        while proc.poll() is None:
            try:
                rec = sample(proc.pid, out / 'footprint.json')
            except (ValueError, subprocess.CalledProcessError, FileNotFoundError, KeyError):
                missed += 1
            else:
                rec.update(t_s=round(time.monotonic()-start, 3),
                           output_bytes=dest.stat().st_size if dest.exists() else 0)
                print(count, rec, flush=True)
                samples.append(rec)
            try:
                proc.wait(interval)
            except subprocess.TimeoutExpired:
                pass
        result = json.loads(proc.stdout.read())
        if proc.returncode or result['completed'] != count or result['errors']:
            raise RuntimeError(result)
    elapsed = time.monotonic()-start
    with dest.open(encoding='utf8') as src:
        n = 0
        for n, line in enumerate(src, 1):
            if json.loads(line)['index'] != n:
                raise RuntimeError('Out of order')
        if n != count:
            raise RuntimeError('Missing records')
    if len(samples) < 2:
        raise RuntimeError('Insufficient footprint samples')
    data = dict(result=result, workers=workers, duration_s=elapsed, interval_s=interval, missed=missed,
                max_bytes=max(r['total_bytes'] for r in samples), samples=samples)
    (out/f'{count}.json').write_text(json.dumps(data, indent=2)+'\n', encoding='utf8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    parser.add_argument('counts', nargs='+', type=int)
    parser.add_argument('--workers', default=5, type=int)
    parser.add_argument('--interval', default=10., type=float)
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    for n in args.counts:
        run(args.output, n, args.workers, args.interval)
