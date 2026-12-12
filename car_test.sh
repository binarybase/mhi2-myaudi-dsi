#!/bin/bash
# Car test for dsi_listen: which vehicle data does the RCC send to a native consumer?
#
#   ./car_test.sh passive [secs]   subscribe only (default 90 s). Nothing is set on the car.
#   ./car_test.sh gps [secs]       positions from the native esoposprovider (MMX agent 349) via
#                                  ASI EsoPosProviderFull: setConfig (per connection, the config
#                                  arc.ot.gps uses) + setNotification(). No setActive.
#   ./car_test.sh carmenu [secs]   also setCarMenuState(true) on our own connection, then
#                                  setCarMenuState(false) at the end. The HMI sends the same
#                                  call itself whenever the car menu opens/closes. OWNER'S OK FIRST.
#   ./car_test.sh aux [secs]       aux heater (DSICarAuxHeaterCooler): subscribe only (default 60 s):
#                                  view options, state, on/off, remaining/running time, mode,
#                                  active timer, error reasons. Nothing is set on the car.
#   ./car_test.sh watch [secs]     all 11 services on ONE connection for secs (default 300), streamed
#                                  live to the Mac (survives the car going to sleep); then lists every
#                                  change after the first 3 s with its time. For "what changes when
#                                  I lock / open a door". Nothing is set on the car.
#   ./car_test.sh sweep [secs]     every attribute of all 11 vehicle services the car offers
#                                  (setNotification() = "all", nothing else; default 30 s per
#                                  service, three at a time, ~2 min). sweep_report.py then lists
#                                  what the car really delivers to a background consumer.
#
# Runs over ONE ssh master connection (the car's sshd is started per connection by inetd; a
# burst of new connections trips its loop guard). Copies the 8 KB binary to /tmp (RAM), runs
# three consumers in parallel against the RCC (10.0.0.16:$RCC_PORT, see below), pulls the logs to
# out/<time>-<phase>/ and decodes them with decode_dsi.py. Removes its files from the car.
# Agent ids 503/506/507 are the unused test slots of /etc/eso/production/framework_tcpip.json.
set -euo pipefail
cd "$(dirname "$0")"
PHASE="${1:-passive}"; SECS="${2:-90}"
case "$PHASE" in passive|carmenu|gps|aux|sweep|watch) ;; *) echo "usage: $0 passive|gps|carmenu|aux|sweep|watch [secs]"; exit 2;; esac
[ "$PHASE" = aux ] && [ -z "${2:-}" ] && SECS=60
[ "$PHASE" = sweep ] && [ -z "${2:-}" ] && SECS=30
[ "$PHASE" = watch ] && [ -z "${2:-}" ] && SECS=300
HOST="${CAR_HOST:-mhi2}"   # ssh host (alias) of the head unit
# The car serves every RCC agent through MIBRoot's port 21400; 21401/21402 refuse connections
# there (2026-11-19). The emulator's RCC model takes any port: use RCC_PORT=21402 there.
RCC_PORT="${RCC_PORT:-21400}"
SOCK="/tmp/dsi-car-test-$$.sock"
OUT="out/$(date +%Y%m%d-%H%M%S)-$PHASE"; mkdir -p "$OUT"
[ -f build/dsi_listen ] || ./build.sh

ssh -fN -M -S "$SOCK" -o ControlPersist=600 "$HOST"
trap 'ssh -n -S "$SOCK" "$HOST" "rm -f /tmp/dsi_listen /tmp/dl_vs.txt /tmp/dl_cc.txt /tmp/dl_kb.txt /tmp/dl_gps.txt /tmp/dl_aux.txt /tmp/dl_sw_*.txt" >/dev/null 2>&1; ssh -n -S "$SOCK" -O exit "$HOST" >/dev/null 2>&1' EXIT
scp -O -o ControlPath="$SOCK" build/dsi_listen "$HOST:/tmp/dsi_listen"
ssh -n -S "$SOCK" "$HOST" "chmod 755 /tmp/dsi_listen"

# name, request uuid, reply uuid, setNotification() method id (K3663 lsd.jxe comm stubs)
SW="DSICarVehicleStates 529dbcfc-8a30-59cd-9267-87ca78828718 01233b5d-75cd-5163-928f-f10a23ccd2e7 4
DSIGeneralVehicleStates b42dbadf-a9fa-5690-a989-ecb909b18555 be2f0709-0d19-5602-8c96-36664db9baa5 4
DSICarKombi 2134aec9-b386-5e87-ba1a-0c71e46a44b4 410c0a95-ec80-5576-a934-6bb9b4f8e057 33
DSICarComfort 549029d4-de8f-5cec-a6b0-782619f5452c 2e8af354-835e-5d86-ab41-fa96126e848b 41
DSICarLight 306b3d3d-c83e-51c7-938d-adf19a205555 6fd298cf-7a4c-5cc0-9482-6d593f42abf7 26
DSICarAirCondition 5bd0c4d1-7601-59a2-a47a-293eb5eb76b8 c791e146-d96d-50ac-96cd-5519a0a20ef4 41
DSICarAuxHeaterCooler b8841165-76a0-5918-9127-09550decc09b 2c84d2cf-fe11-563b-afb2-bf49ce13acf7 15
DSICarParkingSystem 84b9518c-66ec-58f1-8efb-ea1c6a621692 25fd9fa4-e912-5fdd-a328-629d65736e4c 12
DSICarSeat 976ded31-4347-5c8a-b0f7-4d6039c98f40 21b97a0b-812b-5d11-a709-028b7bf33cd2 7
DSICarDriverAssistance 4d02fcd4-b347-5758-a4c0-06e09196b2fb 1b8b4cb5-341f-5615-b7d8-31e37f3889c7 34
DSICarDrivingCharacteristics 010d0ce4-24cd-5a82-a7ce-9fcd09b9535a d04dc275-b36e-5ae6-935e-37ff4b68bfa3 23"
if [ "$PHASE" = watch ]; then
    SARGS=""
    while read -r NAME REQ REP ALL; do SARGS="$SARGS -S $REQ,$REP,$ALL"; done <<< "$SW"
    echo "$(date +%H:%M:%S) watching all 11 services for ${SECS}s -> $OUT/dl_all.txt"
    ssh -n -S "$SOCK" "$HOST" "/tmp/dsi_listen -p $RCC_PORT -t $SECS -a 503 $SARGS" > "$OUT/dl_all.txt" 2>&1 || true
    k=0
    while read -r NAME REQ REP ALL; do
        python3 decode_dsi.py --json --stub $((0x1001 + k)) "$NAME" "$OUT/dl_all.txt" > "$OUT/decoded_$NAME.jsonl"
        k=$((k + 1))
    done <<< "$SW"
    python3 changes_report.py "$OUT" | tee "$OUT/changes.txt"
    exit 0
fi
if [ "$PHASE" = gps ]; then
    # sConfig: 1000 ms, WGS84, dead reckoning on, map matching off, NMEA off, struct positions on
    CFG=00000003e8000000000000000000000000010000000000000000000001
    ssh -n -S "$SOCK" "$HOST" "/tmp/dsi_listen -h 10.0.0.15 -p 21349 -a 507 -t $SECS -X 15 -P $CFG -X 16 \
        3a8ac390-4251-11e3-9434-000c29e68a4a 4325a74a-4251-11e3-9bb9-000c29e68a4a > /tmp/dl_gps.txt 2>&1" || true
    ssh -n -S "$SOCK" "$HOST" "cat /tmp/dl_gps.txt" > "$OUT/dl_gps.txt"
    python3 decode_dsi.py EsoPosProviderFull "$OUT/dl_gps.txt" > "$OUT/decoded_gps.txt"
    echo "== $OUT ($(grep -c updatePosition "$OUT/decoded_gps.txt") positions)"
    grep -E "updateState|updatePosition" "$OUT/decoded_gps.txt" | head -5 | cut -c1-300 || true
    exit 0
fi
if [ "$PHASE" = sweep ]; then
    # three consumers at a time (the unused test agent ids), one ssh command per batch
    i=0; CMD=""; NAMES=""
    while read -r NAME REQ REP ALL; do
        AG=$(( i % 3 == 0 ? 503 : i % 3 == 1 ? 506 : 507 ))
        CMD="$CMD /tmp/dsi_listen -p $RCC_PORT -t $SECS -a $AG -A $ALL $REQ $REP > /tmp/dl_sw_$NAME.txt 2>&1 &"
        NAMES="$NAMES $NAME"; i=$((i + 1))
        if [ $((i % 3)) -eq 0 ] || [ $i -eq 11 ]; then
            echo "$(date +%H:%M:%S) sweep:$NAMES"
            ssh -n -S "$SOCK" "$HOST" "$CMD wait" || true
            CMD=""; NAMES=""
        fi
    done <<< "$SW"
    while read -r NAME REQ REP ALL; do
        ssh -n -S "$SOCK" "$HOST" "cat /tmp/dl_sw_$NAME.txt" > "$OUT/dl_$NAME.txt"
        python3 decode_dsi.py --json "$NAME" "$OUT/dl_$NAME.txt" > "$OUT/decoded_$NAME.jsonl"
    done <<< "$SW"
    python3 sweep_report.py "$OUT" | tee "$OUT/report.txt"
    exit 0
fi
if [ "$PHASE" = aux ]; then
    AUX="b8841165-76a0-5918-9127-09550decc09b 2c84d2cf-fe11-563b-afb2-bf49ce13acf7"   # DSICarAuxHeaterCooler
    ssh -n -S "$SOCK" "$HOST" "/tmp/dsi_listen -p $RCC_PORT -t $SECS -a 503 -A 15 -L 16 $AUX 1 3 4 5 6 7 9 14 15 > /tmp/dl_aux.txt 2>&1" || true
    ssh -n -S "$SOCK" "$HOST" "cat /tmp/dl_aux.txt" > "$OUT/dl_aux.txt"
    python3 decode_dsi.py DSICarAuxHeaterCooler "$OUT/dl_aux.txt" > "$OUT/decoded_aux.txt"
    echo "== $OUT: $(grep -c ' RX ' "$OUT/dl_aux.txt") messages; $(grep -m1 -E 'peer closed|STUB_FAILED|REJECT|connect:' "$OUT/dl_aux.txt" || echo 'ok')"
    cut -c1-300 "$OUT/decoded_aux.txt" | sort -k2,2 -u | head -20
    exit 0
fi
VS="529dbcfc-8a30-59cd-9267-87ca78828718 01233b5d-75cd-5163-928f-f10a23ccd2e7"   # DSICarVehicleStates
CC="549029d4-de8f-5cec-a6b0-782619f5452c 2e8af354-835e-5d86-ab41-fa96126e848b"   # DSICarComfort
KB="2134aec9-b386-5e87-ba1a-0c71e46a44b4 410c0a95-ec80-5576-a934-6bb9b4f8e057"   # DSICarKombi
CM=""; [ "$PHASE" = carmenu ] && CM="-c 1"
# Vehicle states: oil level, view options, high/mid frequency, semi-static, SCR.
# Comfort: door-locking view options, message, lock status, window status, boot open/close.
# Kombi: BC view options, tank, oil temperature (bool + value), coolant, outside, range.
ssh -n -S "$SOCK" "$HOST" "
/tmp/dsi_listen -p $RCC_PORT -t $SECS -a 503 $CM $VS 2 12 13 14 15 16 17 18 > /tmp/dl_vs.txt 2>&1 &
/tmp/dsi_listen -p $RCC_PORT -t $SECS -a 506 -A 41 -L 42 $CC 5 6 7 8 10 11 56 > /tmp/dl_cc.txt 2>&1 &
/tmp/dsi_listen -p $RCC_PORT -t $SECS -a 507 -A 33 -L 34 $KB 4 23 30 63 64 65 69 > /tmp/dl_kb.txt 2>&1 &
wait" || true
if [ "$PHASE" = carmenu ]; then
    # restore: one short connection that only sends setCarMenuState(false)
    ssh -n -S "$SOCK" "$HOST" "/tmp/dsi_listen -p $RCC_PORT -t 5 -a 503 -c 0 $VS 15 > /dev/null 2>&1" || true
fi
for f in vs cc kb; do ssh -n -S "$SOCK" "$HOST" "cat /tmp/dl_$f.txt" > "$OUT/dl_$f.txt"; done

python3 decode_dsi.py DSICarVehicleStates "$OUT/dl_vs.txt" > "$OUT/decoded_vs.txt"
python3 decode_dsi.py DSICarComfort      "$OUT/dl_cc.txt" > "$OUT/decoded_cc.txt"
python3 decode_dsi.py DSICarKombi        "$OUT/dl_kb.txt" > "$OUT/decoded_kb.txt"
echo "== $OUT"
for f in vs cc kb; do
    echo "-- $f: $(grep -c ' RX ' "$OUT/dl_$f.txt") messages; $(grep -m1 -E 'peer closed|STUB_FAILED|REJECT|connect:' "$OUT/dl_$f.txt" || echo 'ok')"
    cut -c1-220 "$OUT/decoded_$f.txt" | sort -k2,2 -u | head -30
done
