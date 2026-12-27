"""Small client for a local ComfyUI server. Standard library only."""
import base64
import hashlib
import json
import os
import socket
import struct
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

DEFAULT_URL = "http://127.0.0.1:8188"
IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


class ComfyError(Exception):
    pass


class Cancelled(Exception):
    pass


class WebSocket:
    """The part of RFC 6455 needed to listen to ComfyUI's progress messages."""

    def __init__(self, host, port, path, timeout=10):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.parts = []
        self.part_type = None
        try:
            self._handshake(host, port, path)
        except (OSError, ConnectionError):
            self.sock.close()
            raise

    def _handshake(self, host, port, path):
        key = base64.b64encode(os.urandom(16)).decode()
        request = (
            f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(request.encode())
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("Connection closed during handshake")
            data += chunk
        head, self.buffer = data.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise ConnectionError(head.split(b"\r\n", 1)[0].decode(errors="replace"))

    def _frame(self):
        """Take one complete frame out of the buffer, or return None."""
        b = self.buffer
        if len(b) < 2:
            return None
        fin, opcode = b[0] & 0x80, b[0] & 0x0F
        masked, length = b[1] & 0x80, b[1] & 0x7F
        pos = 2
        if length == 126:
            if len(b) < 4:
                return None
            length, pos = struct.unpack(">H", b[2:4])[0], 4
        elif length == 127:
            if len(b) < 10:
                return None
            length, pos = struct.unpack(">Q", b[2:10])[0], 10
        mask = b""
        if masked:
            mask, pos = b[pos:pos + 4], pos + 4
        if len(b) < pos + length:
            return None
        payload = b[pos:pos + length]
        self.buffer = b[pos + length:]
        if masked:
            payload = bytes(c ^ mask[i % 4] for i, c in enumerate(payload))
        return fin, opcode, payload

    def _send(self, opcode, payload=b""):
        mask = os.urandom(4)
        body = bytes(c ^ mask[i % 4] for i, c in enumerate(payload[:125]))
        self.sock.sendall(bytes([0x80 | opcode, 0x80 | len(body)]) + mask + body)

    def receive(self, timeout=0.5):
        """Return the next text message, or None if none arrived in time."""
        self.sock.settimeout(timeout)
        deadline = time.monotonic() + timeout
        while True:
            frame = self._frame()
            if frame is None:
                if time.monotonic() > deadline:
                    return None
                try:
                    chunk = self.sock.recv(65536)
                except socket.timeout:
                    return None
                if not chunk:
                    raise ConnectionError("ComfyUI closed the connection")
                self.buffer += chunk
                continue
            fin, opcode, payload = frame
            if opcode == 0x8:
                raise ConnectionError("ComfyUI closed the connection")
            if opcode == 0x9:
                self._send(0xA, payload)
                continue
            if opcode in (0x1, 0x2):
                self.part_type, self.parts = opcode, [payload]
            elif opcode == 0x0:
                self.parts.append(payload)
            else:
                continue
            if fin:
                whole, kind = b"".join(self.parts), self.part_type
                self.parts = []
                if kind == 0x1:
                    return whole.decode("utf-8", errors="replace")
                # Binary messages are live previews, which this app does not show.

    def close(self):
        try:
            self._send(0x8)
        except OSError:
            pass
        self.sock.close()


def describe_rejection(body):
    """Turn ComfyUI's validation reply into a readable message."""
    try:
        data = json.loads(body)
        lines = []
        error = data.get("error")
        if isinstance(error, dict):
            lines.append(error.get("message", ""))
            if error.get("details"):
                lines.append(error["details"])
        for node_id, info in (data.get("node_errors") or {}).items():
            for e in info.get("errors", []):
                lines.append(
                    f"{info.get('class_type', node_id)}: {e.get('message', '')} "
                    f"{e.get('details', '')}".strip())
        text = "\n".join(line for line in lines if line)
        return text or body[:500]
    except (ValueError, AttributeError):
        return body[:500]


class ComfyClient:
    def __init__(self, url=DEFAULT_URL):
        url = (url or DEFAULT_URL).strip().rstrip("/")
        if "://" not in url:
            url = "http://" + url
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme != "http" or not parsed.hostname:
            raise ComfyError("The server address should look like " + DEFAULT_URL)
        self.url = url
        self.host = parsed.hostname
        try:
            self.port = parsed.port or 80
        except ValueError:
            raise ComfyError("The port in the server address is not valid.")
        # Never route local traffic through a system proxy.
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _request(self, path, data=None, headers=None, timeout=60):
        request = urllib.request.Request(self.url + path, data=data, headers=headers or {})
        try:
            with self.opener.open(request, timeout=timeout) as response:
                return response.read()
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            raise ComfyError(describe_rejection(body) or f"ComfyUI returned error {e.code}")
        except (urllib.error.URLError, OSError) as e:
            reason = getattr(e, "reason", e)
            raise ComfyError(
                f"Could not reach ComfyUI at {self.url}. Is it running?\n({reason})")

    def _post_json(self, path, payload, timeout=60):
        return self._request(path, json.dumps(payload).encode(),
                             {"Content-Type": "application/json"}, timeout)

    def ping(self):
        self._request("/system_stats", timeout=4)

    def upload_image(self, path):
        path = Path(path)
        suffix = path.suffix.lower()
        if suffix not in IMAGE_TYPES:
            raise ComfyError("Use a PNG, JPG, WEBP or BMP image.")
        try:
            content = path.read_bytes()
        except OSError as e:
            raise ComfyError(f"Could not read the image: {e}")
        # A name made from the contents avoids clashes and odd characters.
        name = f"studio_{hashlib.sha256(content).hexdigest()[:16]}{suffix}"
        boundary = uuid.uuid4().hex
        body = b"".join([
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"image\"; "
            f"filename=\"{name}\"\r\nContent-Type: application/octet-stream\r\n\r\n".encode(),
            content,
            f"\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"type\"\r\n\r\n"
            f"input\r\n--{boundary}--\r\n".encode(),
        ])
        reply = json.loads(self._request(
            "/upload/image", body,
            {"Content-Type": f"multipart/form-data; boundary={boundary}"}, timeout=120))
        if reply.get("subfolder"):
            return f"{reply['subfolder']}/{reply['name']}"
        return reply["name"]

    def history(self, prompt_id):
        return json.loads(self._request(f"/history/{prompt_id}")).get(prompt_id)

    def cancel(self, prompt_id):
        # Remove it from the queue first, then stop it if it already started.
        self._post_json("/queue", {"delete": [prompt_id]}, timeout=10)
        self._post_json("/interrupt", {"prompt_id": prompt_id}, timeout=10)

    def run(self, graph, on_progress=lambda *a: None, cancelled=lambda: False,
            poll_seconds=2.0):
        """Queue a workflow and wait. Returns descriptions of the files it saved.

        on_progress(node_class, value, maximum); value and maximum are 0 when a
        step has no progress count.
        """
        client_id = uuid.uuid4().hex
        try:
            ws = WebSocket(self.host, self.port, f"/ws?clientId={client_id}")
        except (OSError, ConnectionError):
            ws = None  # progress is optional; the history is polled instead
        try:
            if cancelled():
                raise Cancelled()
            reply = json.loads(self._post_json(
                "/prompt", {"prompt": graph, "client_id": client_id}))
            prompt_id = reply["prompt_id"]
            ws = self._wait(ws, graph, prompt_id, on_progress, cancelled, poll_seconds)
            return self._outputs(prompt_id)
        finally:
            if ws:
                ws.close()

    def _wait(self, ws, graph, prompt_id, on_progress, cancelled, poll_seconds):
        next_poll = time.monotonic() + poll_seconds
        failures = 0
        while True:
            if cancelled():
                self.cancel(prompt_id)
                raise Cancelled()
            message = None
            if ws:
                try:
                    message = ws.receive(0.3)
                except (OSError, ConnectionError):
                    ws.close()
                    ws = None
            else:
                time.sleep(0.3)
            if message:
                try:
                    event = json.loads(message)
                    kind, data = event["type"], event.get("data") or {}
                except (ValueError, KeyError, TypeError):
                    kind, data = None, {}
                if isinstance(data, dict) and data.get("prompt_id") == prompt_id:
                    node = graph.get(str(data.get("node")), {}).get("class_type", "")
                    if kind == "executing":
                        if data.get("node") is None:
                            return ws
                        on_progress(node, 0, 0)
                    elif kind == "progress":
                        on_progress(node, data.get("value", 0), data.get("max", 0))
                    elif kind in ("execution_error", "execution_interrupted"):
                        # The history holds the details; wait for it to be written.
                        next_poll = time.monotonic() + 0.3
            if time.monotonic() >= next_poll:
                next_poll = time.monotonic() + poll_seconds
                try:
                    if self.history(prompt_id) is not None:
                        return ws
                    failures = 0
                except ComfyError:
                    failures += 1
                    # The server can be slow to answer while loading big models.
                    if failures >= 5:
                        raise

    def _outputs(self, prompt_id):
        entry = None
        for _ in range(50):
            entry = self.history(prompt_id)
            if entry is not None:
                break
            time.sleep(0.2)
        if entry is None:
            raise ComfyError("ComfyUI finished but kept no record of the result.")
        status = entry.get("status") or {}
        if status.get("status_str") == "error":
            for kind, data in status.get("messages", []):
                if kind == "execution_interrupted":
                    raise Cancelled()
                if kind == "execution_error":
                    message = str(data.get("exception_message", "")).strip()
                    if "out of memory" in message.lower() or "OutOfMemory" in str(
                            data.get("exception_type", "")):
                        message += ("\n\nThe graphics card ran out of memory. Close other "
                                    "programs that use it (Blender, games, heavy browser "
                                    "tabs), or try a smaller size or shorter video.")
                    raise ComfyError(f"{data.get('node_type', 'A node')} failed:\n{message}")
            raise ComfyError("ComfyUI reported an error. Check its console window.")
        files = []
        for output in (entry.get("outputs") or {}).values():
            for value in output.values():
                if isinstance(value, list):
                    files += [f for f in value
                              if isinstance(f, dict) and f.get("filename")
                              and f.get("type", "output") == "output"]
        if not files:
            raise ComfyError("The job finished without saving a file. Press Generate again "
                             "with a new seed.")
        return files

    def download(self, info, folder):
        """Copy one result file into folder without overwriting anything."""
        query = urllib.parse.urlencode({
            "filename": info["filename"],
            "subfolder": info.get("subfolder", ""),
            "type": info.get("type", "output"),
        })
        content = self._request("/view?" + query, timeout=300)
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        name = Path(info["filename"].replace("\\", "/")).name
        stem, suffix = Path(name).stem, Path(name).suffix
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = folder / f"{stamp}_{stem}{suffix}"
        n = 1
        while target.exists():
            target = folder / f"{stamp}_{stem}_{n}{suffix}"
            n += 1
        target.write_bytes(content)
        return target
