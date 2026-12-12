#!/bin/bash
# Build dsi_listen and myaudi_dsid for QNX 6.5 ARMv7 with the Docker toolchain (GCC 8.5,
# github.com/luka-dev/qnx65-armv7-toolchain, image qnx65-armv7-toolchain:8.5).
#   ./build.sh            -> build/dsi_listen, build/myaudi_dsid (ARM)
#   ./build.sh host       -> build/*_host (Mac clang, syntax/logic check)
# myaudi_dsid needs build/dsi_tables.h, generated from the firmware's DSI schema by gen_tables.py
# (schema in ./schema or $DSI_SCHEMA_DIR, see README.md). Without the schema only dsi_listen is built.
set -e
cd "$(dirname "$0")"
mkdir -p build
DSID=1
if ! python3 -I gen_tables.py > build/dsi_tables.h.tmp 2> build/gen_tables.err; then
    DSID=0; rm -f build/dsi_tables.h.tmp
    echo "no DSI schema (see build/gen_tables.err): building dsi_listen only"
else
    mv build/dsi_tables.h.tmp build/dsi_tables.h
fi
if [ "${1:-}" = "host" ]; then
    cc -Wall -Wextra -O2 -o build/dsi_listen_host dsi_listen.c
    [ $DSID = 1 ] && cc -Wall -Wextra -O2 -Ibuild -I. -o build/myaudi_dsid_host myaudi_dsid.c -lm
    ls -l build/*_host
    exit 0
fi
IMAGE="${QNX_IMAGE:-qnx65-armv7-toolchain:8.5}"
docker run --rm --platform=linux/amd64 -e DSID=$DSID -v "$PWD":/src -w /src "$IMAGE" sh -c '
  CC=arm-unknown-nto-qnx6.5.0eabi-gcc; ST=arm-unknown-nto-qnx6.5.0eabi-strip
  $CC -Wall -O2 -o build/dsi_listen dsi_listen.c -lsocket -static-libgcc && $ST build/dsi_listen &&
  if [ "$DSID" = 1 ]; then
    $CC -Wall -O2 -Ibuild -I. -o build/myaudi_dsid myaudi_dsid.c -lsocket -lm -static-libgcc && $ST build/myaudi_dsid
  fi'
ls -l build/dsi_listen build/myaudi_dsid 2>/dev/null || true
