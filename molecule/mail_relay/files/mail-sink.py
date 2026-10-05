#!/usr/bin/env python3
# =============================================================================
# mail-sink.py — a tiny SMTP "provider" for the mail_relay molecule scenario
#
# Stands in for Gmail/Fastmail/etc. so the test can prove real end-to-end
# delivery: TLS with a certificate the clients must VERIFY (signed by a
# throwaway test CA that prepare.yml installs on the clients), and mandatory
# SMTP AUTH with the test credentials from converge.yml . Every accepted
# message is written to /var/lib/mail-sink/<id>.json with its envelope, so
# verify.yml can check the rewritten recipient and sender.
#
#   port 587 — STARTTLS required before AUTH (like Gmail/Outlook)
#   port 465 — implicit TLS (like Fastmail)
#
# Test-only. Never run this anywhere but a throwaway container.
# =============================================================================
import json
import os
import signal
import ssl
import threading
import uuid

from aiosmtpd.controller import Controller
from aiosmtpd.smtp import AuthResult, LoginPassword

USER = b"relay-test@example.test"
PASSWORD = b"molecule-sink-password"  # test-only, matches converge.yml
OUT_DIR = "/var/lib/mail-sink"
CERT = "/etc/mail-sink/server.crt"
KEY = "/etc/mail-sink/server.key"


class Handler:
    def __init__(self, port):
        self.port = port

    async def handle_DATA(self, server, session, envelope):
        record = {
            "port": self.port,
            # aiosmtpd only records STARTTLS in session.ssl; the 465
            # listener is wrapped in TLS before the first byte, so every
            # session on it is TLS by construction.
            "tls": session.ssl is not None or self.port == 465,
            "authenticated": bool(session.authenticated),
            "mail_from": envelope.mail_from,
            "rcpt_tos": envelope.rcpt_tos,
            "data": envelope.content.decode("utf-8", "replace"),
        }
        name = os.path.join(OUT_DIR, uuid.uuid4().hex)
        with open(name + ".tmp", "w", encoding="utf-8") as f:
            json.dump(record, f)
        os.rename(name + ".tmp", name + ".json")  # atomic for readers
        return "250 Message accepted for delivery"


def authenticator(server, session, envelope, mechanism, auth_data):
    ok = (
        isinstance(auth_data, LoginPassword)
        and auth_data.login == USER
        and auth_data.password == PASSWORD
    )
    return AuthResult(success=ok, handled=False)


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(CERT, KEY)
    starttls = Controller(
        Handler(587), hostname="0.0.0.0", port=587,
        server_hostname="mail-sink",
        tls_context=ctx, require_starttls=True,
        auth_required=True, auth_require_tls=True,
        authenticator=authenticator,
    )
    implicit = Controller(
        Handler(465), hostname="0.0.0.0", port=465,
        server_hostname="mail-sink",
        ssl_context=ctx,
        # The whole session is TLS already; aiosmtpd only tracks STARTTLS.
        auth_required=True, auth_require_tls=False,
        authenticator=authenticator,
    )
    starttls.start()
    implicit.start()
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    stop.wait()
    starttls.stop()
    implicit.stop()


if __name__ == "__main__":
    main()
