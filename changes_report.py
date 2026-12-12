#!/usr/bin/env python3
"""List what changed during a `car_test.sh watch` run: "what happens when I lock / open a door".

    changes_report.py OUTDIR [--settle SECS]

Reads OUTDIR/decoded_<Service>.jsonl (decode_dsi.py --json). The first SECS (default 3) after
the subscription are the initial dump of current values; every update after that is a change.
For each change it prints the time since the start, service, update name, validity and the
value (or, for structs, only the fields that differ from the previous value).
The output can contain car data (VIN): keep it in out/ (git-ignored).
"""
import argparse
import json
from pathlib import Path


def flat(v, prefix=''):
    if isinstance(v, dict):
        out = {}
        for k, x in v.items():
            out.update(flat(x, f'{prefix}.{k}' if prefix else k))
        return out
    if isinstance(v, list):
        out = {}
        for i, x in enumerate(v):
            out.update(flat(x, f'{prefix}[{i}]'))
        return out
    return {prefix: v}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('outdir', type=Path)
    ap.add_argument('--settle', type=float, default=3.0)
    a = ap.parse_args()
    rows = []
    t0 = None
    for f in sorted(a.outdir.glob('decoded_*.jsonl')):
        svc = f.stem[len('decoded_'):]
        for line in f.read_text().splitlines():
            if line.startswith('{'):
                u = json.loads(line)
                rows.append((u['t'], svc, u))
                t0 = u['t'] if t0 is None else min(t0, u['t'])
    if not rows:
        print('no updates decoded')
        return
    rows.sort(key=lambda r: r[0])
    last = {}
    n = 0
    for t, svc, u in rows:
        key = (svc, u['update'])
        cur = {'valid': u['valid'], **flat(u['values'])}
        prev = last.get(key)
        last[key] = cur
        if t - t0 < a.settle:
            continue
        if prev is None:
            diff = cur
        else:
            diff = {k: v for k, v in cur.items() if prev.get(k) != v}
            if not diff:
                continue
        n += 1
        shown = ', '.join(f'{k}={v}' for k, v in list(diff.items())[:12])
        print(f'{t - t0:8.1f}s  {svc}.{u["update"]}: {shown}')
    print(f'-- {n} change(s) after the first {a.settle:g} s')


if __name__ == '__main__':
    main()
