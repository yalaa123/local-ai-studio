"""The Chat page: a general chatbot running on this PC through Ollama."""
from pathlib import Path

from PySide6.QtCore import QThread, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QTextBrowser,
    QVBoxLayout, QWidget,
)

from . import chat
from .comfy import IMAGE_TYPES


def _button(text, name=""):
    widget = QPushButton(text)
    widget.setObjectName(name)
    widget.setCursor(Qt.PointingHandCursor)
    return widget


def _card():
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(14, 14, 14, 14)
    layout.setSpacing(10)
    return frame, layout


class Task(QThread):
    """Run one function off the window's thread and report its result."""
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.fn = fn

    def run(self):
        try:
            self.succeeded.emit(self.fn())
        except Exception as e:  # shown to the user
            self.failed.emit(str(e) or type(e).__name__)


class Reply(QThread):
    """Stream one answer from Ollama."""
    text = Signal(str)
    done = Signal(str)
    failed = Signal(str)
    stopped = Signal()

    def __init__(self, client, model, messages, think, comfy_url, parent=None):
        super().__init__(parent)
        self.client, self.model, self.messages = client, model, messages
        self.think, self.comfy_url = think, comfy_url
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        try:
            # Make room on the graphics card when the chat model has to load.
            if self.model not in self.client.loaded():
                chat.free_comfy_memory(self.comfy_url)
            full = self.client.chat(self.model, self.messages, self.text.emit,
                                    lambda: self._stop, self.think)
            self.done.emit(full)
        except chat.Stopped:
            self.stopped.emit()
        except Exception as e:
            self.failed.emit(str(e) or type(e).__name__)


class MessageBox(QPlainTextEdit):
    """Enter sends; Shift+Enter starts a new line."""
    send = Signal()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.modifiers() & Qt.ShiftModifier:
            self.send.emit()
            return
        super().keyPressEvent(event)


class ChatPage(QWidget):
    """Chat list on the left, conversation on the right."""

    busy_changed = Signal(bool)  # True while a reply is being written

    def __init__(self, store, comfy_url, parent=None):
        super().__init__(parent)
        self.store = store
        self.comfy_url = comfy_url  # a function returning the ComfyUI address
        self.client = chat.OllamaClient()
        self.current = chat.Chat()
        self.reply = None
        self.partial = ""
        self.writing = False
        self.attached = []
        self.generating = False
        self.tasks = set()
        self._render_timer = QTimer(self, singleShot=True, interval=80)
        self._render_timer.timeout.connect(self._render)
        self._build()
        self._load_list()
        self.refresh_models()

    # ---------- layout ----------
    def _build(self):
        new = _button("+  New chat", "primary")
        new.clicked.connect(self.new_chat)
        self.chat_list = QListWidget()
        self.chat_list.setObjectName("chats")
        self.chat_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.chat_list.setTextElideMode(Qt.ElideRight)
        self.chat_list.itemClicked.connect(self._open_item)
        delete = _button("Delete chat", "danger")
        delete.clicked.connect(self._delete_current)
        left, left_layout = _card()
        left.setMinimumWidth(220)
        title = QLabel("CHATS")
        title.setObjectName("section")
        left_layout.addWidget(new)
        left_layout.addWidget(title)
        left_layout.addWidget(self.chat_list, 1)
        left_layout.addWidget(delete)

        self.model_box = QComboBox()
        self.model_box.setMinimumWidth(200)
        self.model_box.setToolTip("Chat model (downloaded with Ollama)")
        self.model_box.currentTextChanged.connect(
            lambda name: name and self.store.setValue("chat/model", name))
        refresh = _button("Refresh")
        refresh.setToolTip("Look again for downloaded models")
        refresh.clicked.connect(self.refresh_models)
        self.think = QCheckBox("Think first (slower, better on hard questions)")
        self.think.setChecked(self.store.value("chat/think", "false") == "true")
        self.think.toggled.connect(
            lambda on: self.store.setValue("chat/think", "true" if on else "false"))
        header = QHBoxLayout()
        header.addWidget(self.model_box)
        header.addWidget(refresh)
        header.addSpacing(8)
        header.addWidget(self.think)
        header.addStretch(1)

        self.notice = QLabel()
        self.notice.setObjectName("muted")
        self.notice.setWordWrap(True)
        self.notice.setTextFormat(Qt.RichText)
        self.notice.setOpenExternalLinks(True)
        self.notice.hide()

        self.view = QTextBrowser()
        self.view.setObjectName("transcript")
        self.view.setOpenExternalLinks(True)

        self.input = MessageBox()
        self.input.setPlaceholderText("Message  (Enter to send, Shift+Enter for a new line)")
        self.input.setFixedHeight(90)
        self.input.send.connect(self.send)
        self.attach_button = _button("Attach image")
        self.attach_button.clicked.connect(self._attach)
        self.attach_label = QLabel()
        self.attach_label.setObjectName("muted")
        self.send_button = _button("Send", "primary")
        self.send_button.clicked.connect(self.send)
        self.stop_button = _button("Stop", "danger")
        self.stop_button.clicked.connect(self.stop)
        self.stop_button.hide()
        self.status = QLabel()
        self.status.setObjectName("muted")
        actions = QHBoxLayout()
        actions.addWidget(self.attach_button)
        actions.addWidget(self.attach_label, 1)
        actions.addWidget(self.status)
        actions.addWidget(self.stop_button)
        actions.addWidget(self.send_button)

        right, right_layout = _card()
        right_layout.addLayout(header)
        right_layout.addWidget(self.notice)
        right_layout.addWidget(self.view, 1)
        right_layout.addWidget(self.input)
        right_layout.addLayout(actions)

        splitter = QSplitter()
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setSizes([260, 990])
        splitter.setStretchFactor(1, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(splitter)
        self._render()

    # ---------- models ----------
    def refresh_models(self):
        self._run(self.client.models, self._show_models, self._no_models)

    def _show_models(self, names):
        wanted = self.model_box.currentText() or self.store.value("chat/model", "")
        self.model_box.blockSignals(True)
        self.model_box.clear()
        self.model_box.addItems(names)
        self.model_box.blockSignals(False)
        if names:
            index = self.model_box.findText(wanted)
            if index < 0:
                index = max(self.model_box.findText(chat.SUGGESTED_MODEL), 0)
            self.model_box.setCurrentIndex(index)
            self.store.setValue("chat/model", self.model_box.currentText())
            self.notice.hide()
        else:
            self._notice(
                "Ollama is running but has no chat model yet. Open a terminal and run "
                f"<b>ollama pull {chat.SUGGESTED_MODEL}</b>, then press Refresh.")
        self._update_buttons()

    def _no_models(self, message):
        self.model_box.clear()
        self._notice(
            "The chatbot needs <b>Ollama</b>, a free program that runs chat models on this "
            "PC. Get it from <a href='https://ollama.com/download/windows'>ollama.com</a>, "
            f"then run <b>ollama pull {chat.SUGGESTED_MODEL}</b> in a terminal and press "
            "Refresh.")
        self._update_buttons()

    def _notice(self, html):
        self.notice.setText(html)
        self.notice.show()

    # ---------- chats ----------
    def _load_list(self):
        self.chat_list.clear()
        for saved in chat.saved_chats():
            item = QListWidgetItem(saved.title)
            item.setData(Qt.UserRole, str(saved.path))
            item.setToolTip(saved.title)
            self.chat_list.addItem(item)
            if self.current.path and saved.path == self.current.path:
                item.setSelected(True)

    def new_chat(self):
        if self.reply:
            return
        self.current = chat.Chat()
        self.attached = []
        self._show_attached()
        self.chat_list.clearSelection()
        self._render()
        self.input.setFocus()

    def _open_item(self, item):
        if self.reply:
            return
        try:
            self.current = chat.Chat.load(item.data(Qt.UserRole))
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, "Chat", f"That chat could not be opened.\n{e}")
            return
        if self.current.model and self.model_box.findText(self.current.model) >= 0:
            self.model_box.setCurrentText(self.current.model)
        self._render(scroll_to_end=True)

    def _delete_current(self):
        if self.reply or not self.current.path:
            return
        answer = QMessageBox.question(
            self, "Delete chat", f"Delete “{self.current.title}”? This cannot be undone.")
        if answer == QMessageBox.Yes:
            self.current.delete()
            self.new_chat()
            self._load_list()

    # ---------- images ----------
    def _attach(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Attach images", str(Path.home()), "Images (*.png *.jpg *.jpeg *.webp *.bmp)")
        self.attached += [p for p in paths if Path(p).suffix.lower() in IMAGE_TYPES]
        self._show_attached()

    def attach_file(self, path):
        """Used by the Create page to send a result here."""
        self.attached.append(str(path))
        self._show_attached()

    def _show_attached(self):
        names = ", ".join(Path(p).name for p in self.attached)
        self.attach_label.setText(f"Attached: {names}  (sent with the next message)" if names else "")

    # ---------- sending ----------
    def set_generating(self, on):
        """While ComfyUI is making something, the chat waits so the two don't fight over memory."""
        self.generating = on
        self._update_buttons()
        if on:
            self._run(self._unload_all)

    def _unload_all(self):
        for model in self.client.loaded():
            self.client.unload(model)

    def _update_buttons(self):
        has_model = bool(self.model_box.currentText())
        self.send_button.setEnabled(has_model and not self.generating and not self.reply)
        if self.generating:
            self.status.setText("Waiting for the image or video to finish")
        elif not self.reply:
            self.status.setText("")

    def send(self):
        text = self.input.toPlainText().strip()
        if not text or self.reply or not self.send_button.isEnabled():
            return
        model = self.model_box.currentText()
        self.current.model = model
        self.current.add("user", text, self.attached)
        self.input.clear()
        self.attached = []
        self._show_attached()
        try:
            messages = self.current.for_ollama()
        except OSError as e:
            QMessageBox.warning(self, "Chat", f"An attached image could not be read.\n{e}")
            self.current.messages.pop()
            return
        self.partial = ""
        if self.model_box.count():
            self.notice.hide()
        self.reply = Reply(self.client, model, messages, self.think.isChecked(),
                           self.comfy_url(), self)
        self.reply.text.connect(self._piece)
        self.reply.done.connect(self._done)
        self.reply.failed.connect(self._failed)
        self.reply.stopped.connect(self._stopped)
        self.reply.finished.connect(self._finished)
        self.send_button.hide()
        self.stop_button.show()
        self.status.setText("Thinking..." if self.think.isChecked() else "Writing...")
        self.busy_changed.emit(True)
        self.writing = True
        self._render(scroll_to_end=True)
        self.reply.start()

    def stop(self):
        if self.reply:
            self.reply.stop()
            self.status.setText("Stopping...")

    def _piece(self, text):
        self.partial += text
        if not self._render_timer.isActive():
            self._render_timer.start()

    def _done(self, full):
        self.current.add("assistant", full)
        self._finish_turn()

    def _stopped(self):
        if self.partial:
            self.current.add("assistant", self.partial + "\n\n*(stopped)*")
        self._finish_turn()

    def _failed(self, message):
        # Put the question back in the box so it can be sent again, and say why.
        question = self.current.messages.pop()
        self.input.setPlainText(question["content"])
        self.attached = question.get("images", [])
        self._show_attached()
        self._finish_turn(save=False)
        self._notice(message.replace("\n", "<br>"))

    def _finish_turn(self, save=True):
        self.partial = ""
        self.writing = False
        self._render_timer.stop()
        if save:
            try:
                self.current.save()
            except OSError as e:
                QMessageBox.warning(self, "Chat", f"The chat could not be saved.\n{e}")
            self._load_list()
        self._render(scroll_to_end=True)

    def _finished(self):
        self.reply.deleteLater()
        self.reply = None
        self.stop_button.hide()
        self.send_button.show()
        self._update_buttons()
        self.busy_changed.emit(False)

    # ---------- drawing ----------
    def _render(self, scroll_to_end=False):
        bar = self.view.verticalScrollBar()
        at_end = scroll_to_end or bar.value() >= bar.maximum() - 4
        parts = []
        for m in self.current.messages:
            who = "You" if m["role"] == "user" else "Assistant"
            images = "".join(f"\n\n*Image: {Path(p).name}*" for p in m.get("images", []))
            parts.append(f"#### {who}\n\n{m['content']}{images}")
        if self.writing:
            parts.append("#### Assistant\n\n" + (self.partial or "*...*"))
        if not parts:
            parts.append("### What would you like to talk about?\n\nThis chatbot runs on "
                         "your PC with Ollama, separately from the image and video models.")
        self.view.setMarkdown("\n\n---\n\n".join(parts))
        if at_end:
            bar.setValue(bar.maximum())

    # ---------- helpers ----------
    def _run(self, fn, ok=None, bad=None):
        task = Task(fn, self)
        if ok:
            task.succeeded.connect(ok)
        if bad:
            task.failed.connect(bad)
        self.tasks.add(task)
        task.finished.connect(lambda: (self.tasks.discard(task), task.deleteLater()))
        task.start()

    def shutdown(self):
        """Stop the reply and wait for background work before the window closes."""
        if self.reply:
            self.reply.stop()
            self.reply.wait(3000)
        for task in list(self.tasks):
            task.wait(3000)
