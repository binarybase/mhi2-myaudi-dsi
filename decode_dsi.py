#!/usr/bin/env python3
"""Decode dsi_listen logs into named DSI updates.

    decode_dsi.py SERVICE LOG [--schema-dir DIR] [--json]

SERVICE is the DSI interface name as in the emulator schema (DSICarVehicleStates,
DSICarComfort, DSICarKombi, DSINavigation, ...). The schema is the one the K3663 emulator
recovered from the firmware (tools/mhi2/dsi_schema.json + dsi_schema_k3663.json overlay).
It is read at run time from the emulator tree and never copied into this repository.

Only messages addressed to dsi_listen's reply stub (0x1001) are decoded. The last Int32 of
every update is the DSI validity flag: 0x81 (Java) / 1 (native) = valid; other values mean the
provider has no valid data (e.g. not delivered by the vehicle).
"""
import argparse
import json
import os
import re
import struct
import sys
from pathlib import Path

DEFAULT_SCHEMA_DIR = Path(os.environ.get('DSI_SCHEMA_DIR') or Path(__file__).resolve().parent / 'schema')
FORMATS = {'Int8': 'b', 'UInt8': 'B', 'Int16': 'h', 'UInt16': 'H', 'Int32': 'i', 'UInt32': 'I',
           'Int64': 'q', 'UInt64': 'Q', 'Float': 'f', 'Double': 'd', 'Bool': '?', 'Enum': 'i'}
REPLY_STUB = 0x1001


class Reader:
    def __init__(self, data):
        self.data, self.pos = data, 0

    def take(self, n):
        if self.pos + n > len(self.data):
            raise ValueError('truncated')
        v = self.data[self.pos:self.pos + n]
        self.pos += n
        return v


def load_schema(d):
    s = json.loads((d / 'dsi_schema.json').read_text())
    k = d / 'dsi_schema_k3663.json'
    if k.is_file():
        o = json.loads(k.read_text())
        s['services'].update(o['services'])
        s['structs'].update(o['structs'])
    return s


# ASI navigation.esoposproviderfull (native esoposprovider, MMX agent 349). Not in the
# emulator's DSI schema; layouts from the K3663 Java serializers (sConfig/sPosition/sMapPosition).
ESOPOS = {
    'service': {'replies': {
        '19': {'name': 'updateASIVersion', 'types': ['OptionalString', 'Bool']},
        '21': {'name': 'updateState', 'types': ['Bool', 'OptionalsConfig', 'Int32']},
        '25': {'name': 'updatePosition',
               'types': ['OptionalStringVarArray', 'OptionalsMapPosition', 'OptionalsPositionVarArray']}}},
    'structs': {
        'sConfig': [['updatePeriod', 'Int32'], ['predLength', 'Int8'], ['predDuration', 'Int32'],
                    ['coordinateSystem', 'Enum'], ['deadrecEnabled', 'Enum'], ['mapMatchingEnabled', 'Enum'],
                    ['nmeaPosEnabled', 'Enum'], ['structPosEnabled', 'Enum']],
        'sPosition': [['timeStamp', 'Int32'], ['utcTimestamp', 'Int64'], ['latitude', 'Double'],
                      ['longitude', 'Double'], ['mercatorX', 'Double'], ['mercatorY', 'Double'],
                      ['heading', 'Int16'], ['bearing', 'Int16']],
        'sMapPosition': [['position', 'OptionalsPosition'], ['horzStdDev', 'Float'], ['headingStdDev', 'Float'],
                         ['altitude', 'Float'], ['velocity', 'Float'], ['velocityStdDev', 'Float'],
                         ['odometer', 'UInt32'], ['isOnMap', 'Enum'], ['isOnRoad', 'Enum'],
                         ['isInTunnel', 'Enum'], ['streetName', 'OptionalString'],
                         ['numSatInView', 'UInt8'], ['numSatInUse', 'UInt8']]}}


def decode(schema, kind, r):
    if kind.startswith('Optional'):
        kind = kind[8:]
        if r.take(1) != b'\0':
            return None
        if kind.endswith('VarArray'):
            n = struct.unpack('!I', r.take(4))[0]
            if n > 4096:
                raise ValueError('oversized array')
            el = kind[:-8]
            if el not in FORMATS:
                el = 'Optional' + el
            return [decode(schema, el, r) for _ in range(n)]
        if kind == 'String':
            r.take(1)
            n = struct.unpack('!H', r.take(2))[0]
            return r.take(n).decode('utf-8', 'replace')
        return {f: decode(schema, t, r) for f, t in schema['structs'][kind]}
    if kind not in FORMATS:   # a plain (non-optional) struct
        return {f: decode(schema, t, r) for f, t in schema['structs'][kind]}
    return struct.unpack('!' + FORMATS[kind], r.take(struct.calcsize(FORMATS[kind])))[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('service')
    ap.add_argument('log')
    ap.add_argument('--schema-dir', type=Path, default=DEFAULT_SCHEMA_DIR)
    ap.add_argument('--json', action='store_true', help='one JSON object per update')
    ap.add_argument('--stub', type=lambda x: int(x, 0), default=REPLY_STUB,
                    help='reply stub to decode (dsi_listen -S: 0x1001 + service index)')
    a = ap.parse_args()
    schema = load_schema(a.schema_dir)
    if a.service == 'EsoPosProviderFull':
        schema['structs'].update(ESOPOS['structs'])
        svc = ESOPOS['service']
    else:
        svc = schema['services'][a.service]
    replies = {int(k): v for k, v in svc['replies'].items()}
    line_re = re.compile(r'^\s*([\d.]+) RX len=\d+ ([0-9a-f]+)')
    for line in open(a.log, errors='replace'):
        m = line_re.match(line)
        if not m:
            continue
        t, raw = float(m.group(1)), bytes.fromhex(m.group(2))
        if len(raw) < 5 or raw[0] != 6 or struct.unpack_from('!H', raw, 1)[0] != a.stub:
            continue
        mid = struct.unpack_from('!H', raw, 3)[0]
        spec = replies.get(mid)
        if not spec:
            print(f'{t:9.3f} method {mid}: unknown ({raw[5:].hex()})')
            continue
        r = Reader(raw[5:])
        try:
            vals = [decode(schema, ty, r) for ty in spec['types']]
        except (ValueError, KeyError, struct.error) as e:
            print(f'{t:9.3f} {spec["name"]}: decode error {e!r} ({raw[5:].hex()})')
            continue
        valid = vals[-1] if spec['types'] and spec['types'][-1] == 'Int32' else None
        out = {'t': t, 'update': spec['name'], 'values': vals[:-1] if valid is not None else vals,
               'valid': valid}
        if a.json:
            print(json.dumps(out, default=str))
        else:
            flag = '' if valid is None else (' VALID' if valid in (1, 0x81) else f' INVALID(0x{valid & 0xffffffff:x})')
            print(f'{t:9.3f} {spec["name"]}{flag}: {json.dumps(out["values"], default=str)}')


if __name__ == '__main__':
    main()
