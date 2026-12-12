# dsi_listen — native DSI access on Audi MIB2-High (MHI2)

Read vehicle data on an MHI2 head unit (QNX 6.5, ARMv7) from a plain QNX process: no Java,
no HMI patching, no vendor SDK. `dsi_listen` speaks the comm framework's wire protocol straight
to the RCC and subscribes to the DSI vehicle services, the same way the stock MMX agents do.

Developed against firmware K3663 (MHI2_ER_AU57x): first in the K3663 emulator, then read-only
on one real car (2026-11-19). Other trains may use other UUIDs or method ids.

## What's in here

| File | Purpose |
|------|---------|
| `dsi_listen.c` | The probe. Connects, subscribes to the attributes you name (or all of them) and prints every message as hex. Can also send one raw call (`-X`/`-P`). The wire protocol is described in its header. |
| `car_test.sh` | Runs the probe on the car over one SSH connection, pulls the logs to `out/<time>-<phase>/` and decodes them. Phases: `passive`, `aux`, `sweep`, `watch` (read-only), `gps`, `carmenu` (call setters, see Safety). |
| `decode_dsi.py` | Decodes `dsi_listen` logs into named updates and values (needs the DSI schema). |
| `sweep_report.py` | After `car_test.sh sweep`: which functions the car has fitted, and every attribute that arrived valid with a real value. |
| `changes_report.py` | After `car_test.sh watch`: every change after the initial dump, with its time ("what changes when I lock / open a door"). |
| `myaudi_dsid.c` | Daemon built on the same protocol. It subscribes 7 services on one connection, folds the updates into one JSON state object and sends it as a JSON line to a local uplink on `127.0.0.1:9099`. `-n` prints the JSON instead. It also has an aux heater (Standheizung) command port. |
| `myaudi_dsid_run.sh` | Its launcher on the car (`/mnt/persist`, flag-file guarded). It expects the `car_sender` uplink of our own project next to it; adapt it to your setup. |
| `gen_tables.py`, `dsi_types.h` | Generate and describe the decode tables `myaudi_dsid` is compiled with (`build/dsi_tables.h`, from the DSI schema). |
| `test/` | Mac/Linux test tools. `fake_rcc.py SWEEP_DIR PORT` replays a recorded sweep as the RCC. `fake_backend.py` and `tls_proxy.py` are an HTTPS stand-in for the uplink. |

## Requirements

- **Root SSH to the head unit.** `car_test.sh` uses the SSH host `mhi2` (an alias in
  `~/.ssh/config`), or set `CAR_HOST=...`. The car's scp only speaks the legacy protocol, so
  always use `scp -O`.
- **QNX 6.5 ARMv7 compiler.** `build.sh` uses the Docker image `qnx65-armv7-toolchain:8.5`
  (GCC 8.5, <https://github.com/luka-dev/qnx65-armv7-toolchain>). Use `QNX_IMAGE=...` for
  another image. `./build.sh host` builds Mac/Linux binaries for tests.
- **The DSI schema**: the struct layouts and method ids recovered from the firmware. Not
  included here. Take `dsi_schema.json` from the MLB Evo emulator
  ([mlb-evo/qemu, `tools/mhi2/`](https://github.com/mlb-evo/qemu/tree/main/tools/mhi2)) and put it
  into `schema/`, or set `DSI_SCHEMA_DIR=/path/to/it`.
  - Needed for decoding (`decode_dsi.py`, the reports, the decode step of `car_test.sh`) and to
    build `myaudi_dsid`.
  - `dsi_listen` itself needs nothing: without the schema, `build.sh` builds only it, and you
    get raw hex logs.
  - **K3663 overlay (optional):** a `dsi_schema_k3663.json` next to it is loaded as well. It holds
    the K3663 differences:
    - the `DSICarKombi` method ids;
    - 10 structs whose layout differs, among them `ParkingSystemViewOptions`;
    - 68 structs the shared schema lacks.
  - We recovered our overlay with the emulator's `tools/mhi2/recover_dsi_schema.py` from the CFR
    output of the K3663 `lsd.jxe` (converted with jxe2jar).
  - How much the overlay matters: with the public schema alone, 690 of 716 updates of a K3663
    car sweep decoded the same. The 26 that differ are mostly view options and service-interval
    details. `myaudi_dsid` loses only the daily average mileage.

## Quick start

```sh
./build.sh                       # build/dsi_listen (+ build/myaudi_dsid with the schema)
./car_test.sh passive            # VehicleStates + Comfort + Kombi, 90 s, read-only
./car_test.sh sweep              # every attribute of 11 vehicle services, ~2 min, read-only
python3 sweep_report.py out/<run>
./car_test.sh watch 300          # all 11 services on one connection for 5 min, then the changes
```

`car_test.sh` copies the 8 KB binary to `/tmp` on the car (RAM) and removes its files there
when it's done. By hand:

```sh
scp -O build/dsi_listen mhi2:/tmp/
ssh mhi2 '/tmp/dsi_listen -t 60 529dbcfc-8a30-59cd-9267-87ca78828718 01233b5d-75cd-5163-928f-f10a23ccd2e7'
#           DSICarVehicleStates request uuid / reply uuid, no attrs = every attribute
```

The 11 services with their UUIDs and "subscribe all" method ids are the `SW` table in
`car_test.sh`.

## How the protocol works (short)

- The RCC is `10.0.0.16`. Each comm agent listens on TCP `21000 + agent id`.
  - **On the car, connect to MIBRoot's port 21400**: it creates the stubs of all 11 `DSICar*`
    services.
  - The DSIBridge (21402) and ASIBridge (21401) ports refuse connections on the car. The
    emulator accepts any port.
- Sequence: INIT → ANNOUNCE → SET_FEATURE → CREATE_RRSTUB (request uuid + instance, reply uuid
  + instance, reply stub) → RRSTUB_CREATED → **send PROXY_ALIVE at once** (the C++ side waits
  for it) → `setNotification`.
  - Updates arrive as CALLs to your reply stub on the same connection.
  - Several services can share one connection (`-S`).
- Messages are framed as `[u32 BE length][payload]`. Details are in the header of
  `dsi_listen.c`.
- The `setNotification` method ids differ per interface. "All" / "int[]" pairs:

  | Interface | All / int[] |
  |---|---|
  | VehicleStates | 4 / 5 |
  | CarComfort | 41 / 42 |
  | CarKombi | 33 / 34 |
  | AirCondition | 41 / 42 |
  | Navigation | 174 / 175 |

  With the wrong id, no updates arrive.
- Agent ids 503, 506 and 507 are unused test slots in `/etc/eso/production/framework_tcpip.json`.
  Use them for your own connections.
- `DSINavigation` is not exported over comm (it lives inside the Java HMI). The `gps` phase
  reads positions from the native esoposprovider instead (agent 349, `10.0.0.15:21349`, ASI
  `EsoPosProviderFull`). It was only tried in the emulator, which has no GPS fix, so positions
  are untested.

## What we found on the car (K3663)

- **Ignition off:**
  - almost every attribute arrives with validity `0x82` (invalid);
  - view options say reason 5 ("bus not active") or 2 (KL15);
  - only the VIN, key data, standstill and personalization stay valid.
- **Ignition on** (engine can stay off): real values in all 11 services, e.g.:
  - odometer, range, long-term consumption;
  - service intervals (oil change and inspection, km + days);
  - 4 climate zones (°C = raw / 10 + 10);
  - aux heater state and timers;
  - fitted functions (drive select, suspension level, assist systems).
- **Not available over DSI on that car:**
  - door, lock and window state (Comfort view options say "not provided");
  - lamp state;
  - tyre pressures;
  - ACC (not fitted on that car).
- **Bus sleep** ("bus not active") also happens while the car is unlocked, so it's no lock
  indicator.

## Safety

- `passive`, `aux`, `sweep` and `watch` only subscribe: nothing is set on the car.
- `carmenu` calls `setCarMenuState(true)` and then `false`; `gps` calls the provider's
  `setConfig`. Ask the car's owner first.
- `myaudi_dsid` calls only the aux heater setters, and only if the flag file
  `/mnt/persist/myaudi_aux_control` exists. The heater burns fuel: only with the car outdoors.
- `/tmp` on the car is RAM: don't leave files there. The car's shell has no `awk`, `sed` or
  `ps`; use `pidin` for processes.
- **Logs in `out/` contain the car's VIN** (and positions, for `gps`). Don't share them as they
  are.

## Credits

This builds on other people's open work. Thank you:

- [luka-dev/qnx65-armv7-toolchain](https://github.com/luka-dev/qnx65-armv7-toolchain): the
  Docker QNX 6.5 ARMv7 cross-toolchain (GCC 8.5) that `build.sh` uses. No QNX SDP VM needed.
- [luka-dev/jxe2jar](https://github.com/luka-dev/jxe2jar): converts the firmware's IBM J9 JXE
  (`lsd.jxe`) back into a JAR. The DSI interfaces, UUIDs, method ids and serializers this code
  relies on came from there.
- [mlb-evo/qemu](https://github.com/mlb-evo/qemu) (MLB Evo emulator): the MHI2 emulator. The
  stock agents' wire protocol was first observed there, everything was tested against it before
  it ran on a car, and its `tools/mhi2` provides the DSI schema and `recover_dsi_schema.py`.
- [Vineflower](https://github.com/Vineflower/vineflower): the Java decompiler we used to read
  the converted HMI sources.

## License

MIT, see [LICENSE](LICENSE).
