"""Phone access: a small web server so a phone on the home Wi-Fi can use Create.

It runs inside AI Studio while "Phone access" is on. It only answers devices on
the local network, every request needs the PIN, and generating goes through
the desktop app (an `api` object), so a phone job is handled exactly like
pressing Generate on the PC. Standard library only (no Qt).
"""
import base64
import hashlib
import hmac
import ipaddress
import json
import secrets
import socket
import threading
import time
import uuid
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

PORT = 8765
PAGE = Path(__file__).with_name("phone_page.html")
MAX_BODY = 40 * 1024 * 1024       # a phone photo as base64, with room to spare
MAX_TRIES, LOCKOUT = 5, 60        # wrong PINs allowed, then seconds to wait
COOKIE = "studio_phone"
TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
         ".webp": "image/webp", ".bmp": "image/bmp", ".mp4": "video/mp4",
         ".webm": "video/webm", ".mov": "video/quicktime", ".mkv": "video/x-matroska",
         ".glb": "model/gltf-binary"}


def allowed_client(address):
    """Only this PC and devices on the home network (private addresses)."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_private or ip.is_link_local


def image_suffix(data):
    """The file type of an uploaded picture, from its first bytes, or None."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data.startswith(b"BM"):
        return ".bmp"
    return None


def local_address():
    """This PC's address on the home network, for the phone to open."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # picks the outgoing interface; sends nothing
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def parse_request(body, mode_list):
    """Check a phone's Generate request. Returns a clean dict or raises ValueError."""
    modes_by_key = {m.key: m for m in mode_list}
    mode = modes_by_key.get(body.get("mode"))
    if mode is None:
        raise ValueError("Choose a mode.")
    prompt = str(body.get("prompt", "")).strip()
    if mode.prompt and not prompt:
        raise ValueError("Type a prompt first.")
    if len(prompt) > 4000:
        raise ValueError("That prompt is too long.")
    size = body.get("size")
    if mode.sizes:
        if size == "match" and mode.video:
            pass
        elif isinstance(size, int) and 0 <= size < len(mode.sizes):
            size = mode.sizes[size][1:]
        else:
            raise ValueError("Choose a size.")
    else:
        size = None
    try:
        seconds = int(body.get("seconds", 5))
    except (TypeError, ValueError):
        seconds = 5
    image = None
    if body.get("image"):
        try:
            image = base64.b64decode(str(body["image"]).split(",")[-1], validate=True)
        except ValueError:
            raise ValueError("The photo could not be read.")
        if not image_suffix(image):
            raise ValueError("Use a JPG, PNG or WEBP photo.")
    if mode.image == "required" and not image:
        raise ValueError("Add the photo you want to edit first.")
    if mode.image == "none":
        image = None
    return {"mode": mode.key, "prompt": prompt, "size": size,
            "seconds": max(1, min(seconds, 5)), "improve": bool(body.get("improve", True)),
            "image": image}


class Access:
    """The PIN, the phones that entered it, and the wrong-PIN lockout."""

    def __init__(self, pin, tokens=(), on_tokens=lambda tokens: None):
        self.pin = str(pin)
        self.tokens = set(tokens)          # sha256 of each remembered phone's token
        self.on_tokens = on_tokens         # called to save the set when it changes
        self.failures = {}                 # address -> (count, first failure time)
        self.lock = threading.Lock()

    @staticmethod
    def _hash(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def locked_for(self, address):
        with self.lock:
            count, since = self.failures.get(address, (0, 0))
            if count >= MAX_TRIES:
                left = LOCKOUT - (time.monotonic() - since)
                if left > 0:
                    return int(left) + 1
                self.failures.pop(address, None)
            return 0

    def login(self, address, pin):
        """Returns a new token for a right PIN, or None."""
        if self.locked_for(address):
            return None
        if self.pin and hmac.compare_digest(str(pin), self.pin):
            token = secrets.token_urlsafe(32)
            with self.lock:
                self.failures.pop(address, None)
                self.tokens.add(self._hash(token))
                tokens = set(self.tokens)
            self.on_tokens(tokens)
            return token
        with self.lock:
            count, since = self.failures.get(address, (0, time.monotonic()))
            self.failures[address] = (count + 1, since if count else time.monotonic())
        return None

    def valid(self, token):
        return bool(token) and self._hash(token) in self.tokens

    def forget_all(self):
        with self.lock:
            self.tokens.clear()
        self.on_tokens(set())


class PhoneServer:
    """api must provide: modes() -> list of dicts, generate(request) -> error text or "",
    cancel(), status() -> dict, result_file(name) -> Path or None, colors() -> dict."""

    def __init__(self, api, access, port=PORT, host="0.0.0.0"):
        self.api, self.access = api, access
        self.httpd = None
        self.port, self.host = port, host
        self.thread = None

    def start(self):
        handler = type("Handler", (_Handler,), {"server_app": self})
        last_error = None
        for port in range(self.port, self.port + 10):  # the next free port if taken
            try:
                self.httpd = ThreadingHTTPServer((self.host, port), handler)
                break
            except OSError as e:
                last_error = e
        else:
            raise OSError(f"No free port for phone access: {last_error}")
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return self.port

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None

    @property
    def running(self):
        return self.httpd is not None


class _Handler(BaseHTTPRequestHandler):
    server_app = None  # set per server
    server_version = "AIStudio"
    sys_version = ""

    def log_message(self, *args):
        pass

    # ---------- helpers ----------
    def _send(self, code, body=b"", kind="application/json", headers=()):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, data, code=200, headers=()):
        self._send(code, json.dumps(data).encode(), headers=headers)

    def _token(self):
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        return cookie[COOKIE].value if COOKIE in cookie else ""

    def _allowed(self):
        if not allowed_client(self.client_address[0]):
            self._send(403, b"Phone access only works on your home network.", "text/plain")
            return False
        return True

    def _signed_in(self):
        if self.server_app.access.valid(self._token()):
            return True
        self._json({"error": "pin"}, 401)
        return False

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise ValueError("That photo is too big.")
        try:
            return json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            raise ValueError("The request could not be read.")

    # ---------- routes ----------
    def do_GET(self):
        if not self._allowed():
            return
        url = urlparse(self.path)
        app = self.server_app
        if url.path == "/":
            colors = app.api.colors()
            page = PAGE.read_text(encoding="utf-8")
            css = "".join(f"--{k.lower().replace('_', '-')}:{v};" for k, v in colors.items()
                          if isinstance(v, str))
            self._send(200, page.replace("/*THEME*/", css).encode(), "text/html; charset=utf-8")
        elif url.path == "/api/state":
            if self._signed_in():
                self._json({"modes": app.api.modes(), "status": app.api.status()})
        elif url.path == "/api/status":
            if self._signed_in():
                self._json(app.api.status())
        elif url.path == "/api/file":
            if not self._signed_in():
                return
            name = (parse_qs(url.query).get("name") or [""])[0]
            path = app.api.result_file(name)
            if not path:
                self._send(404, b"Not found", "text/plain")
                return
            data = path.read_bytes()
            self._send(200, data, TYPES.get(path.suffix.lower(), "application/octet-stream"),
                       [("Content-Disposition", f'inline; filename="{path.name}"')])
        else:
            self._send(404, b"Not found", "text/plain")

    def do_POST(self):
        if not self._allowed():
            return
        # Pages on other sites cannot add this header, so they cannot use the API.
        if self.headers.get("X-Studio") != "1":
            self._send(403, b"Forbidden", "text/plain")
            return
        app = self.server_app
        path = urlparse(self.path).path
        try:
            body = self._body()
        except ValueError as e:
            self._json({"error": str(e)}, 400)
            return
        if path == "/api/login":
            address = self.client_address[0]
            wait = app.access.locked_for(address)
            if wait:
                self._json({"error": f"Too many wrong PINs. Try again in {wait} seconds."}, 429)
                return
            token = app.access.login(address, body.get("pin", ""))
            if not token:
                self._json({"error": "That PIN is not right."}, 401)
                return
            cookie = (f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; "
                      "Max-Age=31536000")
            self._json({"ok": True}, headers=[("Set-Cookie", cookie)])
        elif path == "/api/generate":
            if not self._signed_in():
                return
            error = app.api.generate(body)
            self._json({"error": error} if error else {"ok": True}, 400 if error else 200)
        elif path == "/api/cancel":
            if self._signed_in():
                app.api.cancel()
                self._json({"ok": True})
        else:
            self._send(404, b"Not found", "text/plain")


def save_upload(data, folder):
    """Store a phone's photo where the desktop job can read it. Keeps the last 20."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    old = sorted(folder.glob("phone_*"), key=lambda p: p.stat().st_mtime)
    for path in old[:-19]:
        try:
            path.unlink()
        except OSError:
            pass
    path = folder / f"phone_{uuid.uuid4().hex[:12]}{image_suffix(data)}"
    path.write_bytes(data)
    return path
