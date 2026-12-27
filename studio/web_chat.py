"""The chatbot behind the Chat page: conversations, models and streamed replies."""
from pathlib import Path

from PySide6.QtCore import QObject, QUrl

from . import chat
from .chat_ui import Reply


class ChatCore(QObject):
    """window provides: store, url, run_task(fn, ok, bad), send(event dict)."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.client = chat.OllamaClient()
        self.current = chat.Chat()
        self.reply = None
        self.partial = ""
        self.attached = []

    @property
    def busy(self):
        return self.reply is not None

    # ---------- what the page shows ----------
    def _message(self, m):
        return {"role": m["role"], "content": m["content"],
                "images": [QUrl.fromLocalFile(p).toString() for p in m.get("images", [])
                           if Path(p).is_file()]}

    def state(self):
        return {"type": "chat",
                "chats": [{"id": c.path.name, "title": c.title} for c in chat.saved_chats()],
                "id": self.current.path.name if self.current.path else "",
                "messages": [self._message(m) for m in self.current.messages],
                "busy": self.busy}

    def _attachments(self):
        self.window.send({"type": "attached", "images": [
            QUrl.fromLocalFile(p).toString() for p in self.attached]})

    def refresh_models(self):
        def ok(names):
            wanted = self.window.store.value("chat/model", "")
            if wanted not in names:
                wanted = (chat.SUGGESTED_MODEL if chat.SUGGESTED_MODEL in names
                          else names[0] if names else "")
            self.window.send({"type": "models", "models": names, "model": wanted, "notice":
                              "" if names else "Ollama has no chat model yet. In a terminal, run: "
                              f"ollama pull {chat.SUGGESTED_MODEL}"})
        self.window.run_task(self.client.models, ok, lambda error: self.window.send(
            {"type": "models", "models": [], "model": "", "notice": error}))

    # ---------- conversations ----------
    @staticmethod
    def _path(chat_id):
        """The saved chat with this id. Only a plain name in the chats folder."""
        path = chat.CHATS / str(chat_id)
        if Path(str(chat_id)).name != chat_id or path.suffix != ".json" or not path.is_file():
            raise ValueError("That chat no longer exists.")
        return path

    def open(self, chat_id):
        if not self.busy:
            self.current = chat.Chat.load(self._path(chat_id)) if chat_id else chat.Chat()
        return self.state()

    def delete(self, chat_id):
        if not self.busy:
            path = self._path(chat_id)
            chat.Chat.load(path).delete()
            if self.current.path and self.current.path == path:
                self.current = chat.Chat()
        return self.state()

    # ---------- talking ----------
    def attach(self, paths):
        self.attached += [str(p) for p in paths]
        self._attachments()

    def clear_attached(self):
        self.attached = []
        self._attachments()

    def ask(self, text, model, think):
        text = text.strip()
        if not text or not model or self.busy:
            return
        self.current.model = model
        self.current.add("user", text, self.attached)
        try:
            messages = self.current.for_ollama()
        except OSError as e:
            self.current.messages.pop()
            raise ValueError(f"An attached image could not be read. {e}")
        self.attached = []
        self._attachments()
        self.partial = ""
        self.reply = Reply(self.client, model, messages, think, self.window.url, self)
        self.reply.text.connect(self._piece)
        self.reply.done.connect(lambda full: self._end(full))
        self.reply.stopped.connect(
            lambda: self._end(self.partial + "\n\n*(stopped)*" if self.partial else ""))
        self.reply.failed.connect(self._failed)
        self.reply.finished.connect(self._finished)
        self.reply.start()
        self.window.send(self.state())

    def stop(self):
        if self.reply:
            self.reply.stop()

    def _piece(self, text):
        self.partial += text
        self.window.send({"type": "piece", "text": text})

    def _end(self, full):
        if full:
            self.current.add("assistant", full)
        try:
            self.current.save()
        except OSError as e:
            self.window.send({"type": "toast", "text": f"The chat could not be saved. {e}"})

    def _failed(self, message):
        # Hand the question back so it can be sent again.
        question = self.current.messages.pop()
        self.attached = question.get("images", [])
        self._attachments()
        self.window.send({"type": "toast", "text": message})
        self.window.send({"type": "unsent", "text": question["content"]})

    def _finished(self):
        self.reply.deleteLater()
        self.reply = None
        self.window.send(self.state())

    def unload(self):
        """Take the chat model out of the graphics card's memory."""
        def work():
            for model in self.client.loaded():
                self.client.unload(model)
        self.window.run_task(work)

    def shutdown(self):
        if self.reply:
            self.reply.stop()
            self.reply.wait(3000)
