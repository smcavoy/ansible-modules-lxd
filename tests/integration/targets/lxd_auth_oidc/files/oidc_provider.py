# Copyright (c) 2026, Sean McAvoy
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
"""A small OpenID Connect provider for the tests, with the Python standard library only.

Usage:
  oidc_provider.py start STATE_FILE USERS_FILE LXD_ADDRESS    start the provider in the background and print its state as JSON
  oidc_provider.py stop STATE_FILE                           stop it

It serves what LXD 6.10 reads when a client logs in with an access token:
  GET  /.well-known/openid-configuration   the discovery document. LXD reads it when oidc.issuer is set.
  GET  /userinfo                           the claims sub, email, email_verified, name and groups of the user of an access token.
  GET  /jwks                               an empty key set. This provider signs nothing: it gives no ID token.
  POST /token                              the password grant: the name and the password of a user give an access token.

The access tokens are random strings. LXD does not read an access token: it sends the token to /userinfo.
USERS_FILE is JSON: {"<user>": {"password": "...", "email": "...", "email_verified": true, "name": "...", "groups": ["..."]}}.
A user with "email_verified": null gets no email_verified claim.
The provider listens on a free port of all addresses. The issuer URL has the address of this machine on the route
to LXD_ADDRESS, so LXD must be able to open a connection to the machine that runs the tests.
The provider stops by itself after LIFETIME seconds, so a test run that was killed leaves no process.
The tests use it because LXD creates an OIDC identity only at a login.
"""

from __future__ import annotations

import http.server
import json
import os
import secrets
import signal
import socket
import sys
import time
import typing as t
import urllib.parse

LIFETIME = 1800
TOKEN_LIFETIME = 600


class Provider(http.server.ThreadingHTTPServer):
    """The HTTP server with the users and the access tokens."""

    daemon_threads = True
    issuer = ""
    users: dict[str, dict[str, t.Any]] = {}
    # Access token -> (user, expiry time).
    tokens: dict[str, tuple[str, float]] = {}


class Handler(http.server.BaseHTTPRequestHandler):
    """Answer the requests of LXD and of the test."""

    server: Provider

    def reply(self, status: int, body: dict[str, t.Any], headers: dict[str, str] | None = None) -> None:
        """Send a JSON answer."""
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # pylint: disable=invalid-name
        """Serve the discovery document, the key set and the user info."""
        path = urllib.parse.urlsplit(self.path).path
        issuer = self.server.issuer
        if path == "/.well-known/openid-configuration":
            self.reply(
                200,
                {
                    "issuer": issuer,
                    "authorization_endpoint": issuer + "/authorize",
                    "token_endpoint": issuer + "/token",
                    "userinfo_endpoint": issuer + "/userinfo",
                    "jwks_uri": issuer + "/jwks",
                    "response_types_supported": ["code"],
                    "grant_types_supported": ["password"],
                    "subject_types_supported": ["public"],
                    "id_token_signing_alg_values_supported": ["RS256"],
                    "scopes_supported": ["openid", "email", "profile"],
                    "claims_supported": ["sub", "email", "email_verified", "name", "groups"],
                    "token_endpoint_auth_methods_supported": ["none"],
                },
            )
        elif path == "/jwks":
            self.reply(200, {"keys": []})
        elif path == "/userinfo":
            scheme, _sep, token = self.headers.get("Authorization", "").partition(" ")
            user, expires = self.server.tokens.get(token, ("", 0.0))
            if scheme != "Bearer" or not user or expires < time.time():
                self.reply(401, {"error": "invalid_token"}, {"WWW-Authenticate": 'Bearer error="invalid_token"'})
                return
            entry = self.server.users[user]
            claims = {"sub": user, "name": entry.get("name", user), "groups": entry.get("groups", [])}
            # A user without an email address gets no email claim. LXD refuses such a login, and a login with an email
            # address that is not verified.
            if entry.get("email"):
                claims["email"] = entry["email"]
                # null in the users file: the provider sends no email_verified claim, as some providers do.
                if entry.get("email_verified", True) is not None:
                    claims["email_verified"] = bool(entry.get("email_verified", True))
            self.reply(200, claims)
        else:
            self.reply(404, {"error": "not_found"})

    def do_POST(self) -> None:  # pylint: disable=invalid-name
        """Give an access token for the name and the password of a user."""
        if urllib.parse.urlsplit(self.path).path != "/token":
            self.reply(404, {"error": "not_found"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        form = {key: values[0] for key, values in urllib.parse.parse_qs(self.rfile.read(length).decode()).items()}
        if form.get("grant_type") != "password":
            self.reply(400, {"error": "unsupported_grant_type"})
            return
        entry = self.server.users.get(form.get("username", ""))
        if entry is None or not entry.get("password") or not secrets.compare_digest(str(entry["password"]), form.get("password", "")):
            self.reply(400, {"error": "invalid_grant"})
            return
        token = secrets.token_urlsafe(32)
        self.server.tokens[token] = (form["username"], time.time() + TOKEN_LIFETIME)
        self.reply(200, {"access_token": token, "token_type": "Bearer", "expires_in": TOKEN_LIFETIME})

    def log_message(self, format: str, *args: t.Any) -> None:  # pylint: disable=redefined-builtin
        """Write one line for each request to the log file. A token is in a header or in a body, so it is not in the line."""
        sys.stderr.write(f"{time.strftime('%H:%M:%S')} {self.address_string()} {format % args}\n")
        sys.stderr.flush()


def own_address(peer: str) -> str:
    """Return the address of this machine on the route to a peer. No packet leaves: a UDP socket only picks the route."""
    family = socket.AF_INET6 if ":" in peer else socket.AF_INET
    with socket.socket(family, socket.SOCK_DGRAM) as probe:
        probe.connect((peer, 9))
        return str(probe.getsockname()[0])


def start(state_file: str, users_file: str, peer: str) -> int:
    """Start the provider as a background process, write its state, and print it."""
    with open(users_file, encoding="utf-8") as handle:
        users = json.load(handle)
    address = own_address(peer)
    host = f"[{address}]" if ":" in address else address
    if ":" in address:
        Provider.address_family = socket.AF_INET6
    server = Provider(("::" if ":" in address else "0.0.0.0", 0), Handler)
    port = server.server_address[1]
    server.issuer = f"http://{host}:{port}"
    server.users = users
    sys.stdout.flush()
    pid = os.fork()
    if pid:
        # The parent. The socket already listens, so a request that comes before the child serves waits in the queue.
        server.socket.close()
        state = {"issuer": server.issuer, "port": port, "pid": pid, "log": state_file + ".log"}
        with open(state_file, "w", encoding="utf-8") as handle:
            json.dump(state, handle)
        print(json.dumps(state))
        return 0
    # The child. It keeps no pipe of the parent open, so the task that started it can end.
    log = os.open(state_file + ".log", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.dup2(log, 1)
    os.dup2(log, 2)
    signal.signal(signal.SIGALRM, lambda *_args: os._exit(0))
    signal.alarm(LIFETIME)
    try:
        server.serve_forever()
    finally:
        os._exit(0)


def stop(state_file: str) -> int:
    """Stop the provider of a state file. No state file means that no provider started."""
    try:
        with open(state_file, encoding="utf-8") as handle:
            state = json.load(handle)
    except FileNotFoundError:
        print("no provider")
        return 0
    try:
        os.kill(int(state["pid"]), signal.SIGTERM)
        print("stopped")
    except ProcessLookupError:
        print("not running")
    return 0


def main() -> int:
    """Run one command."""
    if len(sys.argv) == 5 and sys.argv[1] == "start":
        return start(sys.argv[2], sys.argv[3], sys.argv[4])
    if len(sys.argv) == 3 and sys.argv[1] == "stop":
        return stop(sys.argv[2])
    sys.stderr.write(__doc__ or "")
    return 2


if __name__ == "__main__":
    sys.exit(main())
