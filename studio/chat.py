"""A general chatbot that runs on this PC through Ollama, and the saved chats.

This is separate from the image and video models: those run in ComfyUI. The
two only share the graphics card. Standard library only (no Qt).
"""
import base64
import json
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

OLLAMA_URL = "http://127.0.0.1:11434"
SUGGESTED_MODEL = "qwen3.5:9b"
CHATS = Path(__file__).resolve().parent.parent / "chats"
SYSTEM = ("You are a friendly, helpful assistant. Answer clearly. Use Markdown for "
          "lists, tables and code when it helps.")


class ChatError(Exception):
    pass


class Stopped(Exception):
    pass


class OllamaClient:
    def __init__(self, url=OLLAMA_URL):
        self.url = url.rstrip("/")
        # Never route local traffic through a system proxy.
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _open(self, path, payload=None, timeout=10):
        data = json.dumps(payload).encode() if payload is not None else None
        request = urllib.request.Request(
            self.url + path, data=data, headers={"Content-Type": "application/json"})
        try:
            return self.opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            try:
                message = json.loads(body).get("error") or body
            except ValueError:
                message = body
            raise ChatError(f"Ollama said: {message[:500]}")
        except (urllib.error.URLError, OSError):
            raise ChatError(
                "Ollama is not running. Install it from ollama.com (or start it from the "
                "Start menu), then try again.")

    def _json(self, path, payload=None, timeout=10):
        with self._open(path, payload, timeout) as response:
            return json.loads(response.read() or b"{}")

    def models(self):
        """Names of the downloaded models, e.g. ['qwen3.5:9b']."""
        return sorted(m["name"] for m in self._json("/api/tags").get("models", []))

    def loaded(self):
        """Names of the models in memory right now."""
        return {m["name"] for m in self._json("/api/ps").get("models", [])}

    def unload(self, model):
        """Free the model's memory now instead of after Ollama's usual 5 minutes."""
        self._json("/api/chat", {"model": model, "messages": [], "keep_alive": 0}, timeout=30)

    def chat(self, model, messages, on_text, stopped=lambda: False, think=False):
        """Stream a reply. on_text(piece) is called as it arrives; returns the full text."""
        payload = {"model": model, "messages": messages, "stream": True, "think": think}
        parts = []
        # Loading a model can take a while, so wait long for the first line.
        with self._open("/api/chat", payload, timeout=300) as response:
            for line in response:
                if stopped():
                    raise Stopped()
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get("error"):
                    raise ChatError(f"Ollama said: {event['error']}")
                piece = (event.get("message") or {}).get("content") or ""
                if piece:
                    parts.append(piece)
                    on_text(piece)
                if event.get("done"):
                    break
        return "".join(parts)


def free_comfy_memory(comfy_url):
    """Ask an idle ComfyUI to let go of its models, so the chat model fits on the card.

    Only does it when ComfyUI has nothing running or queued. Never raises.
    """
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(comfy_url.rstrip("/") + "/queue", timeout=3) as r:
            queue = json.loads(r.read())
        if queue.get("queue_running") or queue.get("queue_pending"):
            return False
        request = urllib.request.Request(
            comfy_url.rstrip("/") + "/free",
            json.dumps({"unload_models": True, "free_memory": True}).encode(),
            {"Content-Type": "application/json"})
        opener.open(request, timeout=5).read()
        return True
    except (urllib.error.URLError, OSError, ValueError):
        return False


def encode_image(path):
    return base64.standard_b64encode(Path(path).read_bytes()).decode("ascii")


class Chat:
    """One conversation, saved as a JSON file in the chats folder.

    Attached images are stored as file paths; they are read when the chat is sent.
    """

    def __init__(self, path=None, title="New chat", messages=None, model=""):
        self.path = Path(path) if path else None
        self.title = title
        self.messages = messages or []  # {"role", "content", optional "images": [paths]}
        self.model = model

    @classmethod
    def load(cls, path):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(path, data.get("title", "Chat"), data.get("messages", []),
                   data.get("model", ""))

    def save(self, folder=None):
        if not self.messages:
            return
        folder = Path(folder or CHATS)
        folder.mkdir(parents=True, exist_ok=True)
        if not self.path:
            stamp = time.strftime("%Y%m%d-%H%M%S")
            self.path = folder / f"{stamp}_{uuid.uuid4().hex[:6]}.json"
        data = {"title": self.title, "model": self.model, "messages": self.messages}
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        temp.replace(self.path)

    def delete(self):
        if self.path and self.path.exists():
            self.path.unlink()

    def add(self, role, content, images=()):
        message = {"role": role, "content": content}
        if images:
            message["images"] = [str(p) for p in images]
        self.messages.append(message)
        if role == "user" and self.title == "New chat":
            words = content.split()
            self.title = " ".join(words[:8]) + ("..." if len(words) > 8 else "") or "Chat"

    def for_ollama(self):
        """The messages in the form Ollama takes, with images read from disk."""
        out = [{"role": "system", "content": SYSTEM}]
        for m in self.messages:
            message = {"role": m["role"], "content": m["content"]}
            images = [p for p in m.get("images", []) if Path(p).is_file()]
            if images:
                message["images"] = [encode_image(p) for p in images]
            out.append(message)
        return out


def saved_chats(folder=None):
    """Saved chats, newest first. Files that cannot be read are skipped."""
    folder = Path(folder or CHATS)
    if not folder.is_dir():
        return []
    chats = []
    for path in sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            chats.append(Chat.load(path))
        except (OSError, ValueError):
            pass
    return chats
