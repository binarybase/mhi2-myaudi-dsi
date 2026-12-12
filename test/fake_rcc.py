#!/usr/bin/env python3
"""Fake RCC for host tests of myaudi_dsid: replays the update messages recorded by a car sweep.

    fake_rcc.py SWEEP_DIR PORT

For every CREATE_RRSTUB it answers RRSTUB_CREATED; on the first CALL to that stub (the
subscription) it sends every recorded RX CALL of that service, with the reply stub rewritten
to the one the client asked for. Service = request uuid, mapped via car_test.sh's SW table.
"""
import re, socket, struct, sys, threading
from pathlib import Path

SW = {
    '529dbcfc8a3059cd926787ca78828718': 'DSICarVehicleStates',
    'b42dbadfa9fa5690a989ecb909b18555': 'DSIGeneralVehicleStates',
    '2134aec9b3865e87ba1a0c71e46a44b4': 'DSICarKombi',
    '549029d4de8f5ceca6b0782619f5452c': 'DSICarComfort',
    '306b3d3dc83e51c7938dadf19a205555': 'DSICarLight',
    '5bd0c4d176015 9a2a47a293eb5eb76b8'.replace(' ', ''): 'DSICarAirCondition',
    'b884116576a05918912709550decc09b': 'DSICarAuxHeaterCooler',
    '84b9518c66ec58f18efbea1c6a621692': 'DSICarParkingSystem',
    '976ded3143475c8ab0f74d6039c98f40': 'DSICarSeat',
    '4d02fcd4b3475758a4c006e09196b2fb': 'DSICarDriverAssistance',
    '010d0ce424cd5a82a7ce9fcd09b9535a': 'DSICarDrivingCharacteristics',
}
D = Path(sys.argv[1])
LINE = re.compile(r'^\s*[\d.]+ RX len=\d+ (06[0-9a-f]+)')


def recorded(svc):
    p = D / f'dl_{svc}.txt'
    if not p.exists():
        return []
    return [bytes.fromhex(m.group(1)) for m in map(LINE.match, p.read_text().splitlines()) if m]


def send(c, m):
    c.sendall(struct.pack('!I', len(m)) + m)


def recv(c):
    h = b''
    while len(h) < 4:
        x = c.recv(4 - len(h))
        if not x:
            return None
        h += x
    n = struct.unpack('!I', h)[0]
    b = b''
    while len(b) < n:
        x = c.recv(n - len(b))
        if not x:
            return None
        b += x
    return b


def serve(c):
    stubs, sent, nxt = {}, set(), 0x2000
    while True:
        m = recv(c)
        if m is None:
            return
        if m[0] == 0:                      # INIT
            send(c, bytes([1, 1, 0x01, 0x90, 0, 1]))
        elif m[0] == 12:                   # CREATE_RRSTUB
            proxy = m[3:5]
            svc = SW.get(m[5:21].hex(), '?')
            reply_stub = m[-2:]
            stubs[nxt] = (svc, reply_stub)
            send(c, bytes([13]) + proxy + struct.pack('!H', nxt) + b'\0\0')
            print('stub', svc, hex(nxt), 'reply', reply_stub.hex(), flush=True)
            nxt += 1
        elif m[0] == 6:                    # CALL: subscription -> replay once
            stub = struct.unpack_from('!H', m, 1)[0]
            if stub in stubs and stub in sent:
                print('SETTER', stubs[stub][0], 'method', struct.unpack_from('!H', m, 3)[0], 'args', m[5:].hex(), flush=True)
            if stub in stubs and stub not in sent:
                sent.add(stub)
                svc, rs = stubs[stub]
                msgs = recorded(svc)
                for r in msgs:
                    send(c, bytes([6]) + rs + r[3:])
                print('replayed', len(msgs), 'for', svc, flush=True)


s = socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(('127.0.0.1', int(sys.argv[2])))
s.listen(4)
while True:
    c, _ = s.accept()
    threading.Thread(target=serve, args=(c,), daemon=True).start()
