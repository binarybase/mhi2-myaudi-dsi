#!/usr/bin/env python3
"""Summarise a `car_test.sh sweep` run: what each vehicle service really delivers.

    sweep_report.py OUTDIR [--all]

Reads OUTDIR/dl_<Service>.txt (raw dsi_listen logs) and OUTDIR/decoded_<Service>.jsonl
(decode_dsi.py --json). For every service it prints:
  - connection result (messages, refused stub, ...);
  - view options: which functions the car reports as available (2) or fitted but
    unavailable now (1); state 0 = not provided by this car;
  - every update that arrived VALID with a non-default value (any non-zero number, true,
    non-empty string or list), with its last value. --all also lists valid all-default and
    invalid updates.
The output can contain car data (VIN, positions): keep it in out/ (git-ignored).
"""
import argparse
import json
import re
from pathlib import Path


def nondefault(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    if isinstance(v, str):
        return v != ''
    if isinstance(v, list):
        return any(nondefault(x) for x in v)
    if isinstance(v, dict):
        return any(nondefault(x) for x in v.values())
    return False


def view_states(v, prefix=''):
    """{field: (state, reason)} for every CarViewOption inside a view-options struct."""
    out = {}
    if isinstance(v, dict):
        if set(v) == {'state', 'reason'}:
            out[prefix] = (v['state'], v['reason'])
        else:
            for k, x in v.items():
                out.update(view_states(x, f'{prefix}.{k}' if prefix else k))
    return out


def compact(v, n=200):
    s = json.dumps(v, separators=(',', ':'), default=str)
    return s if len(s) <= n else s[:n] + '...'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('outdir', type=Path)
    ap.add_argument('--all', action='store_true')
    a = ap.parse_args()
    for dec in sorted(a.outdir.glob('decoded_*.jsonl')):
        svc = dec.stem[len('decoded_'):]
        raw = a.outdir / f'dl_{svc}.txt'
        rawt = raw.read_text(errors='replace') if raw.exists() else ''
        nrx = len(re.findall(r' RX ', rawt))
        err = re.search(r'peer closed|STUB_FAILED|REJECT|connect:.*', rawt)
        ups = {}
        for line in dec.read_text().splitlines():
            if not line.startswith('{'):
                continue
            u = json.loads(line)
            e = ups.setdefault(u['update'], {'n': 0, 'valid': 0, 'last': None, 'lastany': None})
            e['n'] += 1
            e['lastany'] = u['values']
            if u['valid'] in (1, 0x81) or u['valid'] is None:
                e['valid'] += 1
                e['last'] = u['values']
        print(f'== {svc}: {nrx} messages, {len(ups)} update types'
              f'{"; " + err.group(0) if err else ""}')
        for name, e in sorted(ups.items()):
            if not 'ViewOption' in name or e['last'] is None:
                continue
            st = {}
            for v in e['last']:
                st.update(view_states(v))
            on = sorted(k for k, (s, r) in st.items() if s == 2)
            one = sorted(f'{k}(r{r})' for k, (s, r) in st.items() if s == 1)
            print(f'   {name}: available {len(on)}, unavailable now {len(one)}, '
                  f'not provided {sum(1 for s, r in st.values() if s == 0)}')
            if on:
                print('      2:', ' '.join(on))
            if one:
                print('      1:', ' '.join(one))
        shown = 0
        for name, e in sorted(ups.items()):
            if 'ViewOption' in name:
                continue
            good = e['last'] is not None and nondefault(e['last'])
            if good or a.all:
                tag = 'DATA ' if good else ('zero ' if e['last'] is not None else 'INVAL')
                val = e['last'] if e['last'] is not None else e['lastany']
                print(f'   {tag} {name} x{e["n"]} (valid {e["valid"]}): {compact(val)}')
                shown += 1
        if not shown:
            print('   (no valid non-default data)')


if __name__ == '__main__':
    main()
