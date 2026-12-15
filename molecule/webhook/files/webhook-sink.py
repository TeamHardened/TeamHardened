#!/usr/bin/env python3
# =============================================================================
# webhook-sink.py — a tiny HTTP "chat service" for the webhook molecule scenario
#
# Stands in for Slack/Discord/a generic receiver: every POST is answered with
# 200 and its body is appended as one line to /var/lib/webhook-sink/<path>.log
# (POST /all → all.log), so verify.yml can check exactly what each webhook
# target received. A GET (a heartbeat ping) appends the line "GET".
# Listens on 127.0.0.1 only.
#
# Test-only. Never run this anywhere but a throwaway container.
# =============================================================================
import http.server
import os

OUT_DIR = "/var/lib/webhook-sink"


class Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length).decode("utf-8", "replace").replace("\n", " ")
        name = self.path.strip("/").replace("/", "_") or "root"
        with open(os.path.join(OUT_DIR, name + ".log"), "a", encoding="utf-8") as out:
            out.write(body + "\n")
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def do_GET(self):
        name = self.path.strip("/").replace("/", "_") or "root"
        with open(os.path.join(OUT_DIR, name + ".log"), "a", encoding="utf-8") as out:
            out.write("GET\n")
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


os.makedirs(OUT_DIR, exist_ok=True)
http.server.ThreadingHTTPServer(("127.0.0.1", 8081), Handler).serve_forever()
