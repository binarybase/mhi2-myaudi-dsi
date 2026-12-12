#!/bin/sh
# Launcher for myaudi_dsid on the car. Started at boot by car_sender_run.sh (one guarded line, 2026-11-19).
# Runs only while /mnt/persist/myaudi_dsid_on exists (rm it to stop for good); restarts the
# daemon if it ever exits. The daemon itself reconnects to the RCC every 30 s on its own.
# Install (owner's OK first):
#   scp -O build/myaudi_dsid mhi2:/mnt/persist/myaudi_dsid
#   scp -O myaudi_dsid_run.sh mhi2:/mnt/persist/myaudi_dsid_run.sh
#   ssh mhi2 'chmod 755 /mnt/persist/myaudi_dsid /mnt/persist/myaudi_dsid_run.sh; touch /mnt/persist/myaudi_dsid_on'
#   start now:   ssh mhi2 '/mnt/persist/myaudi_dsid_run.sh &'
#   at boot:     one line next to car_sender in lsd.sh (separate, owner-approved step):
#                ( sleep 20 && /mnt/persist/myaudi_dsid_run.sh ) &
# Logs: /tmp/myaudi_dsid.log (RAM, rotated by the daemon at 256 KB to .log.1).
FLAG=/mnt/persist/myaudi_dsid_on
trap '' HUP   # survive the ssh session that may have started it
BIN=/mnt/persist/myaudi_dsid
SENDER=/mnt/persist/car_sender
# At boot car_sender_run.sh starts us and passes its backend environment down. Started by hand
# (ssh), take the same settings from car_sender's launcher.
if [ -z "$DEVICE_TOKEN" ]; then
    [ -f /mnt/persist/car_sender.env ] && . /mnt/persist/car_sender.env
    eval "$(grep '^export' /mnt/persist/car_sender_run.sh)"
fi
# Real-time app commands (2026-11-19): `car_sender --stream` holds the backend's command stream
# and hands each command to the daemon's command port (which keeps all its gates). Only while
# the aux control flag exists; the 30 s ingest-reply path stays as a fallback.
( while [ -f $FLAG ]; do
      [ -f /mnt/persist/myaudi_aux_control ] && $SENDER --stream > /tmp/myaudi_stream.log 2>&1
      sleep 30
  done ) &
while [ -f $FLAG ]; do
    $BIN -l /tmp/myaudi_dsid.log
    sleep 30
done
