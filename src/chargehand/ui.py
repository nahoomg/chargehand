"""`chargehand ui`: the live view, served on 127.0.0.1 only (docs/UI-PLAN.md §3, ADR 0005).

The server reads the state root through `view` and writes nothing. Every data route needs
the token from the printed URL, or the cookie the page trades it for. Requests must name
the server's own host, so a page on another site can't reach it through DNS rebinding.
"""

import contextlib
import hmac
import html
import json
import re
import secrets
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from urllib.parse import parse_qs

from chargehand import config, models, notes, terminal, view
from chargehand.config import Config
from chargehand.errors import ChargehandError
from chargehand.paths import RUN_ID, Repo

HOST = "127.0.0.1"
COOKIE = "chargehand_ui"
POLL = 0.5  # seconds between looks at the state root
REFRESH = 5.0  # seconds after which a snapshot is rebuilt even when no file changed
NOTE_BYTES = 16384  # the largest note body the page may post
BEAT = 15.0  # seconds between keep-alive comments on a quiet stream
MAX_STREAMS = 8
STATIC = {
    "index.html": "text/html; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "scene.js": "text/javascript; charset=utf-8",
    "crew.js": "text/javascript; charset=utf-8",
    "stage.js": "text/javascript; charset=utf-8",
    "vocab.js": "text/javascript; charset=utf-8",
    "dom.js": "text/javascript; charset=utf-8",
    "picker.js": "text/javascript; charset=utf-8",
    "terminal.js": "text/javascript; charset=utf-8",
    "svg.js": "text/javascript; charset=utf-8",
    "icons.js": "text/javascript; charset=utf-8",
    "style.css": "text/css; charset=utf-8",
    "favicon.svg": "image/svg+xml",
}
CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)
_BRIEF = re.compile(r"/api/brief/([a-z0-9-]+)")
_TERMINAL = re.compile(r"/api/terminal/([a-z0-9-]+)")
PICK_BYTES = 1024  # the largest model pick the page may post


class Hub:
    """Rebuilds the snapshot when the state root changes, and wakes the streams."""

    def __init__(self, build: Callable[[], dict], fingerprint: Callable[[], object]) -> None:
        self._build = build
        self._fingerprint = fingerprint
        self._changed = threading.Condition()
        self._text = ""
        self._version = 0
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="chargehand-ui-hub", daemon=True)
        self.refresh()

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stopping.set()
        with self._changed:
            self._changed.notify_all()
        if self._thread.is_alive():
            self._thread.join(timeout=2)

    @property
    def stopping(self) -> bool:
        return self._stopping.is_set()

    def current(self) -> tuple[str, int]:
        with self._changed:
            return self._text, self._version

    def refresh(self) -> None:
        try:
            text = json.dumps(self._build(), separators=(",", ":"))
        except Exception as e:  # a bad file must not stop the server; the page shows it
            text = json.dumps({"schema": view.SCHEMA, "error": str(e)})
        with self._changed:
            if text != self._text:
                self._text = text
                self._version += 1
                self._changed.notify_all()

    def wait(self, version: int, timeout: float) -> tuple[str | None, int]:
        """The snapshot once it's newer than `version`, or None after `timeout`."""
        with self._changed:
            if self._version == version and not self.stopping:
                self._changed.wait(timeout)
            if self._version != version:
                return self._text, self._version
            return None, version

    def _loop(self) -> None:
        last_mark = self._fingerprint()
        last_build = time.monotonic()
        while not self._stopping.wait(POLL):
            try:
                mark = self._fingerprint()
            except OSError:
                mark = None
            if mark != last_mark or time.monotonic() - last_build >= REFRESH:
                last_mark, last_build = mark, time.monotonic()
                self.refresh()


class App:
    """The state one `ui` server shares between its request threads."""

    def __init__(
        self, repo: Repo, cfg: Config, *, show_output: bool = False, show_prompts: bool = False
    ) -> None:
        self.repo = repo
        self.cfg = cfg
        self.show_output = show_output
        self.show_prompts = show_prompts
        self.token = secrets.token_hex(16)
        self.hosts: frozenset[str] = frozenset()
        self.streams = threading.BoundedSemaphore(MAX_STREAMS)
        self.hub = Hub(self._snapshot, self._fingerprint)
        self.listing = threading.Lock()  # one `agy models` at a time

    def config(self) -> Config:
        """The config, reloaded when chargehand.toml changes; the last good one on errors."""
        with contextlib.suppress(ChargehandError):
            self.cfg = config.load(self.repo.root)
        return self.cfg

    def _snapshot(self) -> dict:
        return view.snapshot(
            self.repo,
            self.config(),
            show_output=self.show_output,
            show_prompts=self.show_prompts,
        )

    def _fingerprint(self) -> object:
        return view.fingerprint(self.repo, self.cfg)

    def authorized(self, handler: BaseHTTPRequestHandler) -> bool:
        given = handler.headers.get("Authorization", "")
        if given.startswith("Bearer ") and hmac.compare_digest(given[7:], self.token):
            return True
        try:
            cookie = SimpleCookie(handler.headers.get("Cookie", ""))
        except CookieError:
            return False
        found = cookie.get(COOKIE)
        return found is not None and hmac.compare_digest(found.value, self.token)


class Server:
    """A `ui` server on 127.0.0.1. `start` binds and serves in a thread; `stop` ends both."""

    def __init__(self, app: App, port: int = 0) -> None:
        self.app = app
        self.httpd = ThreadingHTTPServer((HOST, port), _handler(app))
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        app.hosts = frozenset({f"{HOST}:{self.port}", f"localhost:{self.port}"})
        self._thread = threading.Thread(
            target=self.httpd.serve_forever, kwargs={"poll_interval": 0.25}, daemon=True
        )

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.port}/#t={self.app.token}"

    def start(self) -> None:
        self.app.hub.start()
        self._thread.start()

    def stop(self) -> None:
        self.app.hub.stop()
        self.httpd.shutdown()
        self.httpd.server_close()
        self._thread.join(timeout=2)


def _handler(app: App) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"
        server_version = "chargehand-ui"
        sys_version = ""

        def log_message(self, format: str, *args: object) -> None:
            pass  # stdout carries the URL only, and stderr stays quiet

        # --- checks ---
        def _host_ok(self) -> bool:
            if self.headers.get("Host", "") not in app.hosts:
                return False
            origin = self.headers.get("Origin")
            return origin is None or origin in {f"http://{h}" for h in app.hosts}

        def _send(
            self,
            status: int,
            body: bytes = b"",
            content_type: str = "text/plain; charset=utf-8",
            extra: dict[str, str] | None = None,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self._security_headers()
            for name, value in (extra or {}).items():
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _security_headers(self) -> None:
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")

        def _refuse(self, status: int) -> None:
            self._send(status, f"{status.phrase}\n".encode())  # type: ignore[attr-defined]

        # --- methods ---
        def do_GET(self) -> None:
            if not self._host_ok():
                return self._refuse(HTTPStatus.FORBIDDEN)
            path = self.path.split("?", 1)[0]
            name = "index.html" if path == "/" else path.lstrip("/")
            if name in STATIC:
                body = resources.files("chargehand").joinpath("ui_static", name).read_bytes()
                return self._send(HTTPStatus.OK, body, STATIC[name])
            known = ("/api/snapshot", "/api/stream", "/text")
            if path not in known and not (_BRIEF.fullmatch(path) or _TERMINAL.fullmatch(path)):
                return self._refuse(HTTPStatus.NOT_FOUND)
            query = self.path.split("?", 1)[1] if "?" in self.path else ""
            if not (app.authorized(self) or (path == "/text" and _query_token(query, app.token))):
                return self._refuse(HTTPStatus.FORBIDDEN)
            if path == "/api/snapshot":
                text, _ = app.hub.current()
                return self._send(HTTPStatus.OK, text.encode(), "application/json")
            if path == "/api/stream":
                return self._stream()
            if path == "/text":
                text, _ = app.hub.current()
                page = text_page(json.loads(text))
                return self._send(HTTPStatus.OK, page.encode(), "text/html; charset=utf-8")
            if found := _TERMINAL.fullmatch(path):
                return self._terminal(found[1], parse_qs(query))
            match = _BRIEF.fullmatch(path)
            if match is None or not app.show_prompts or not RUN_ID.fullmatch(match[1]):
                return self._refuse(HTTPStatus.NOT_FOUND)
            found = view.brief(app.repo, match[1])
            if found is None:
                return self._refuse(HTTPStatus.NOT_FOUND)
            return self._send(HTTPStatus.OK, found.encode())

        def do_HEAD(self) -> None:
            self._refuse(HTTPStatus.METHOD_NOT_ALLOWED)

        def do_POST(self) -> None:
            if not self._host_ok():
                return self._refuse(HTTPStatus.FORBIDDEN)
            if self.path == "/api/notes":
                return self._note()
            if self.path == "/api/picks":
                return self._pick()
            if self.path == "/api/models":
                return self._refresh_models()
            if self.path != "/api/session":
                return self._refuse(HTTPStatus.METHOD_NOT_ALLOWED)
            given = self.headers.get("Authorization", "")
            if not (given.startswith("Bearer ") and hmac.compare_digest(given[7:], app.token)):
                return self._refuse(HTTPStatus.FORBIDDEN)
            cookie = f"{COOKIE}={app.token}; HttpOnly; SameSite=Strict; Path=/"
            self._send(HTTPStatus.NO_CONTENT, extra={"Set-Cookie": cookie})

        def _note(self) -> None:
            """Store a note for the lead (UI-PLAN §5.6)."""
            body = self._json_body(NOTE_BYTES)
            if body is None:
                return None
            text = body.get("text")
            if not isinstance(text, str):
                return self._refuse(HTTPStatus.BAD_REQUEST)
            try:
                note = notes.add(app.repo, text)
            except ChargehandError as e:
                return self._send(HTTPStatus.UNPROCESSABLE_ENTITY, f"{e}\n".encode())
            except OSError:
                return self._refuse(HTTPStatus.INTERNAL_SERVER_ERROR)
            app.hub.refresh()
            reply = json.dumps({"id": note["id"], "status": note["status"]}).encode()
            self._send(HTTPStatus.CREATED, reply, "application/json")

        def _terminal(self, run_id: str, query: dict[str, list[str]]) -> None:
            """New terminal lines of a run after the offsets asked for (UI-PLAN §5.9)."""

            def offset(name: str) -> int:
                given = (query.get(name) or ["0"])[0]
                return int(given) if given.isdigit() and len(given) < 16 else 0

            found = terminal.lines(
                app.repo, run_id, offset("events"), offset("stderr"), app.show_output
            )
            if found is None:
                return self._refuse(HTTPStatus.NOT_FOUND)
            self._send(HTTPStatus.OK, json.dumps(found).encode(), "application/json")

        def _json_body(self, limit: int) -> dict | None:
            """The request's JSON object, after the checks every write gets; None once it
            has answered with a refusal."""
            if not app.authorized(self):
                self._refuse(HTTPStatus.FORBIDDEN)
                return None
            # A JSON body can't come from a plain cross-site form, and Origin was checked.
            if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                self._refuse(HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
                return None
            try:
                size = int(self.headers.get("Content-Length", "-1"))
            except ValueError:
                size = -1
            if not 0 < size <= limit:
                self._refuse(HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
                return None
            try:
                body = json.loads(self.rfile.read(size))
            except ValueError:
                body = None
            if not isinstance(body, dict):
                self._refuse(HTTPStatus.BAD_REQUEST)
                return None
            return body

        def _pick(self) -> None:
            """Pick a model and effort for an agent's next runs (UI-PLAN §5.8)."""
            body = self._json_body(PICK_BYTES)
            if body is None:
                return None
            agent, model, effort = (body.get(k, "") for k in ("agent", "model", "effort"))
            if not all(isinstance(x, str) for x in (agent, model, effort)) or not agent:
                return self._refuse(HTTPStatus.BAD_REQUEST)
            try:
                picked = models.pick(app.repo, app.config(), agent, model.strip(), effort)
            except ChargehandError as e:
                return self._send(HTTPStatus.UNPROCESSABLE_ENTITY, f"{e}\n".encode())
            except OSError:
                return self._refuse(HTTPStatus.INTERNAL_SERVER_ERROR)
            app.hub.refresh()
            self._send(HTTPStatus.OK, json.dumps(picked).encode(), "application/json")

        def _refresh_models(self) -> None:
            """Ask an agent's CLI for its models again (UI-PLAN §5.8). It takes a while."""
            body = self._json_body(PICK_BYTES)
            if body is None:
                return None
            name = body.get("agent")
            cfg = app.config()
            agent = cfg.agents.get(name) if isinstance(name, str) else None
            if agent is None:
                return self._refuse(HTTPStatus.BAD_REQUEST)
            if not app.listing.acquire(blocking=False):
                return self._refuse(HTTPStatus.CONFLICT)  # one list at a time
            try:
                found = models.refresh(app.repo, cfg, agent)
            except ChargehandError as e:
                return self._send(HTTPStatus.UNPROCESSABLE_ENTITY, f"{e}\n".encode())
            except OSError:
                return self._refuse(HTTPStatus.INTERNAL_SERVER_ERROR)
            finally:
                app.listing.release()
            app.hub.refresh()
            self._send(HTTPStatus.OK, json.dumps({"models": found}).encode(), "application/json")

        def _not_allowed(self) -> None:
            self._refuse(HTTPStatus.METHOD_NOT_ALLOWED)

        do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _not_allowed

        def _stream(self) -> None:
            if not app.streams.acquire(blocking=False):
                return self._refuse(HTTPStatus.SERVICE_UNAVAILABLE)
            try:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream")
                self._security_headers()
                self.end_headers()
                version = -1
                beat = time.monotonic()
                while not app.hub.stopping:
                    text, version = app.hub.wait(version, timeout=1.0)
                    if text is not None:
                        self.wfile.write(f"event: snapshot\ndata: {text}\n\n".encode())
                        beat = time.monotonic()
                    elif time.monotonic() - beat >= BEAT:
                        self.wfile.write(b": beat\n\n")
                        beat = time.monotonic()
                    else:
                        continue
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                pass
            finally:
                app.streams.release()

    return Handler


AGENT_HEAD = ["Agent", "Kind", "Busy", "Cooldown until", "Tokens today"]
RUN_HEAD = ["Run", "Ticket", "Agent", "State", "Reason", "Gates", "Review", "Summary"]


def _query_token(query: str, token: str) -> bool:
    """`/text?t=<token>`: the no-JavaScript view can't trade the token for a cookie."""
    given = parse_qs(query).get("t", [""])[0]
    return bool(given) and hmac.compare_digest(given, token)


def text_page(snap: dict) -> str:
    """The no-JavaScript view (UI-PLAN §5.4): agents, runs and tickets as tables."""
    e = html.escape

    def table(head: list[str], rows: list[list[object]]) -> str:
        cells = "".join(f"<th>{e(h)}</th>" for h in head)
        body = "".join(
            "<tr>" + "".join(f"<td>{e('' if c is None else str(c))}</td>" for c in row) + "</tr>"
            for row in rows
        )
        return f"<table><thead><tr>{cells}</tr></thead><tbody>{body}</tbody></table>"

    lead = snap.get("lead") or {}
    cap = snap.get("capacity") or {}
    agents = [
        [
            a["name"],
            a["kind"],
            f"{a['busy']}/{a['max_parallel']}",
            a["cooldown_until"] or "-",
            a["usage_today"]["total_tokens"],
        ]
        for a in snap.get("agents", [])
    ]
    runs = [
        [
            r["run"],
            r["ticket"],
            r["agent"],
            r["state"],
            r["reason"] or "-",
            (r["gates"] or {}).get("overall", "-"),
            (r["review"] or {}).get("verdict", "-"),
            r["summary"] or "",
        ]
        for r in snap.get("runs", [])
    ]
    tickets = [
        [t["ticket"], t["title"], t["state"], t["attempts"]] for t in snap.get("tickets", [])
    ]
    when = snap.get("at") or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    lead_text = f"{lead.get('name', 'lead')}: {lead.get('state', 'idle')}"
    if lead.get("run"):
        lead_text += f" {lead['run']}"
    if lead.get("inferred"):
        lead_text += " (inferred)"
    if lead.get("activity"):
        lead_text += f", {lead['activity']}"
    return (
        "<!DOCTYPE html><html lang=en><head><meta charset=utf-8>"
        '<meta http-equiv="refresh" content="2">'
        f"<title>Chargehand · {e(str(snap.get('repo', '')))}</title>"
        '<link rel="stylesheet" href="/style.css"></head><body class="textpage">'
        f"<h1>Chargehand · {e(str(snap.get('repo', '')))}</h1>"
        f"<p>{e(when)} · lead {e(lead_text)} · active {e(str(cap.get('active', 0)))}"
        f" · free slots {e(str(cap.get('slots_free', 0)))}</p>"
        f"<h2>Agents</h2>{table(AGENT_HEAD, agents)}"
        f"<h2>Runs</h2>{table(RUN_HEAD, runs)}"
        f"<h2>Tickets</h2>{table(['Ticket', 'Title', 'State', 'Attempts'], tickets)}"
        "</body></html>"
    )
