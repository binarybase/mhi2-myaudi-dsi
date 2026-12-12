#!/usr/bin/env python3
"""TLS terminator for tests: TLS on 127.0.0.1:LPORT -> plain TCP 127.0.0.1:TPORT (streams both ways)."""
import asyncio, ssl, sys
LPORT, TPORT, CERT, KEY = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], sys.argv[4]
async def pipe(r, w):
    try:
        while (d := await r.read(65536)):
            w.write(d); await w.drain()
    except Exception: pass
    finally:
        try: w.close()
        except Exception: pass
async def handle(cr, cw):
    ur, uw = await asyncio.open_connection('127.0.0.1', TPORT)
    await asyncio.gather(pipe(cr, uw), pipe(ur, cw))
async def main():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(CERT, KEY)
    srv = await asyncio.start_server(handle, '127.0.0.1', LPORT, ssl=ctx)
    async with srv: await srv.serve_forever()
asyncio.run(main())
