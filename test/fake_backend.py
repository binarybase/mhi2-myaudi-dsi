#!/usr/bin/env python3
"""Fake HTTPS backend for the command-relay test: answers POST /v1/telemetry with 202; the first
post that carries acceptsCommands gets four commands; logs every commandResults it receives."""
import json, ssl, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
sent = False
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        global sent
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        reply = {'accepted': True, 'id': 1}
        if body.get('commandResults'):
            print('RESULTS', json.dumps(body['commandResults']), flush=True)
        if body.get('acceptsCommands') and not sent:
            sent = True
            reply['commands'] = [{'id': 11, 'line': 'aux mode comfort'},
                                 {'id': 12, 'line': 'aux timer 1 6 15 2026 11 20'},
                                 {'id': 13, 'line': 'aux activetimer 1'},
                                 {'id': 14, 'line': 'aux on 15'}]
            print('SENT 4 commands', flush=True)
        data = json.dumps(reply).encode()
        self.send_response(202); self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data))); self.send_header('Connection', 'close'); self.end_headers()
        self.wfile.write(data)
srv = HTTPServer(('127.0.0.1', int(sys.argv[1])), H)
ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(sys.argv[2], sys.argv[3])
srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
srv.serve_forever()
