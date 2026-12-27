"""Phone access inside the desktop app: the switch, the PIN, and the link to the window."""
import json
import queue
import secrets
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QGuiApplication, QRegularExpressionValidator
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
    QVBoxLayout,
)

from . import modes, phone, results, theme


class Bridge(QObject):
    """Runs a function on the window's thread and hands back its result.

    The phone server answers on its own threads; Qt widgets may only be touched
    from the window's thread, so every call into the window goes through here.
    """
    _call = Signal(object)

    def __init__(self):
        super().__init__()
        self._call.connect(self._run, Qt.QueuedConnection)

    def _run(self, payload):
        fn, answer = payload
        try:
            answer.put((True, fn()))
        except Exception as e:  # passed back to the phone as an error
            answer.put((False, e))

    def invoke(self, fn, timeout=20):
        answer = queue.Queue()
        self._call.emit((fn, answer))
        ok, value = answer.get(timeout=timeout)
        if not ok:
            raise value
        return value


class PhoneApi:
    """What the phone server may ask of the window."""

    def __init__(self, window, bridge):
        self.window, self.bridge = window, bridge

    def modes(self):
        return [{"key": m.key, "title": m.title, "hint": m.hint, "image": m.image,
                 "sizes": [label for label, _w, _h in m.sizes], "video": m.video,
                 "improve": m.improve, "prompt": m.prompt} for m in modes.MODES]

    def generate(self, body):
        try:
            request = phone.parse_request(body, modes.MODES)
        except ValueError as e:
            return str(e)
        try:
            return self.bridge.invoke(lambda: self.window.generate_from_phone(request))
        except queue.Empty:
            return "Your PC is not responding. Try again in a moment."
        except Exception as e:
            return str(e) or "Something went wrong on your PC."

    def cancel(self):
        def stop():
            job = self.window.job
            if job and job.from_phone:
                self.window.cancel()
        self.bridge.invoke(stop)

    def status(self):
        def read():
            state = dict(self.window.phone_state)
            state["elapsed"] = (self.window.clock.elapsed() // 1000
                                if self.window.job else 0)
            return state
        return self.bridge.invoke(read)

    def result_file(self, name):
        # Only a plain file name, only from the results folder, only results.
        if not name or Path(name).name != name or name.startswith("."):
            return None
        path = results.RESULTS / name
        if path.suffix.lower() in phone.TYPES and path.is_file():
            return path
        return None

    def colors(self):
        return theme.colors(theme.NAME)


class PhoneAccess:
    """Starts and stops the phone server, and keeps its settings."""

    def __init__(self, window, store):
        self.window, self.store = window, store
        self.bridge = Bridge()
        self.server = None
        if not self.pin:
            self.store.setValue("phone/pin", f"{secrets.randbelow(10**6):06d}")
        try:
            tokens = json.loads(self.store.value("phone/tokens", "[]"))
        except ValueError:
            tokens = []
        self.access = phone.Access(self.pin, tokens, self._save_tokens)

    @property
    def pin(self):
        return str(self.store.value("phone/pin", "") or "")

    def _save_tokens(self, tokens):
        # Called from the server's thread; QSettings is thread-safe for this.
        self.store.setValue("phone/tokens", json.dumps(sorted(tokens)))

    @property
    def address(self):
        if not self.server:
            return ""
        return f"http://{phone.local_address()}:{self.server.port}"

    def start(self):
        if self.server:
            return
        self.server = phone.PhoneServer(PhoneApi(self.window, self.bridge), self.access)
        try:
            self.server.start()
        except OSError:
            self.server = None
            raise
        self.store.setValue("phone/enabled", "true")

    def stop(self, remember=True):
        if self.server:
            self.server.stop()
            self.server = None
        if remember:
            self.store.setValue("phone/enabled", "false")

    def set_pin(self, pin):
        self.store.setValue("phone/pin", pin)
        self.access.pin = pin
        self.access.forget_all()  # phones must enter the new PIN


class PhoneDialog(QDialog):
    def __init__(self, access, parent=None):
        super().__init__(parent)
        self.access = access
        self.setWindowTitle("Phone access")
        self.setMinimumWidth(460)

        self.enabled = QCheckBox("Let my phone use AI Studio (home Wi-Fi only)")
        self.enabled.setChecked(bool(access.server))
        self.enabled.toggled.connect(self._toggle)

        self.address = QLabel()
        self.address.setObjectName("title")
        self.address.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.copy = QPushButton("Copy address")
        self.copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(access.address))
        address_row = QHBoxLayout()
        address_row.addWidget(self.address, 1)
        address_row.addWidget(self.copy)
        self.how = QLabel()
        self.how.setObjectName("muted")
        self.how.setWordWrap(True)

        self.pin = QLineEdit(access.pin)
        self.pin.setValidator(QRegularExpressionValidator(r"\d{4,12}"))
        self.pin.setMaxLength(12)
        save_pin = QPushButton("Save PIN")
        save_pin.clicked.connect(self._save_pin)
        pin_row = QHBoxLayout()
        pin_row.addWidget(QLabel("PIN"))
        pin_row.addWidget(self.pin, 1)
        pin_row.addWidget(save_pin)
        forget = QPushButton("Sign out all phones")
        forget.clicked.connect(self._forget)

        note = QLabel(
            "The first time you turn this on, Windows may ask whether to allow AI Studio on "
            "your network. Tick <b>Private networks</b> and press <b>Allow</b>. Phone access "
            "works only while AI Studio is open, and only for devices on your home network.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        note.setTextFormat(Qt.RichText)

        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        bottom = QHBoxLayout()
        bottom.addWidget(forget)
        bottom.addStretch(1)
        bottom.addWidget(close)

        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.addWidget(self.enabled)
        layout.addLayout(address_row)
        layout.addWidget(self.how)
        layout.addLayout(pin_row)
        layout.addWidget(note)
        layout.addLayout(bottom)
        self._refresh()

    def _refresh(self):
        on = bool(self.access.server)
        self.address.setText(self.access.address if on else "Off")
        self.copy.setEnabled(on)
        self.how.setText(
            "On your phone, connect to the same Wi-Fi as this PC, open this address in the "
            "browser and enter the PIN. Add it to your home screen to open it like an app."
            if on else "Turn it on to get the address to open on your phone.")

    def _toggle(self, on):
        try:
            self.access.start() if on else self.access.stop()
        except OSError as e:
            QMessageBox.warning(self, "Phone access", f"Phone access could not start.\n{e}")
            self.enabled.blockSignals(True)
            self.enabled.setChecked(False)
            self.enabled.blockSignals(False)
        self._refresh()
        if self.parent():
            self.parent().update_phone_button()

    def _save_pin(self):
        pin = self.pin.text().strip()
        if not self.pin.hasAcceptableInput():
            QMessageBox.information(self, "Phone access", "Use 4 to 12 digits for the PIN.")
            return
        if pin != self.access.pin:
            self.access.set_pin(pin)
            QMessageBox.information(self, "Phone access",
                                    "PIN saved. Phones will be asked for the new PIN.")

    def _forget(self):
        self.access.access.forget_all()
        QMessageBox.information(self, "Phone access",
                                "Every phone will have to enter the PIN again.")
