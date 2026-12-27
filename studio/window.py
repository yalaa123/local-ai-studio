"""The desktop window: the design in web/index.html, connected to the real engine.

The page only draws and asks; every action runs here. It calls `Bridge.call(name,
json)` for the methods listed in ACTIONS and receives events through `Bridge.event`.
The previous all-Qt window is still in ui.py (start with --classic).
"""
import json
import os
import urllib.parse
from pathlib import Path

# Qt's browser engine draws at 60 fps on any monitor; this lets it keep up with faster
# ones (the owner's is 180 Hz). Read when the engine loads, so it is set before that.
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-frame-rate-limit")

from PySide6.QtCore import (
    QElapsedTimer, QEvent, QFile, QIODevice, QObject, QRect, QSettings, Qt, QTimer, QUrl,
    Signal, Slot,
)
from PySide6.QtGui import QColor, QDesktopServices, QGuiApplication, QImage
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineScript, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow, QMessageBox

from . import media, modes, phone, results, theme
from .chat_ui import Task
from .comfy import DEFAULT_URL, IMAGE_TYPES
from .launcher import Launcher, busy as launcher_busy
from .model_view import ModelView
from .phone_ui import PhoneAccess
from .ui import (
    MODEL_TYPES, PHONE_UPLOADS, STAGES, VIDEO_TYPES, Job, Ping, gpu_programs_running, read_image,
)
from .web_chat import ChatCore

PAGE = Path(__file__).with_name("web") / "index.html"
LOOKS = ("glass", "clean")
IMAGE_FILTER = "Images (*.png *.jpg *.jpeg *.webp *.bmp)"
CHAT_BUSY = "The chatbot is still writing a reply. Wait for it, or press Stop in Chat."
ACTIONS = {
    "ready", "generate", "cancel", "choose_photo", "clear_photo", "use_photo", "remember",
    "open_file", "open_folder", "describe_delete", "delete", "preview", "view3d", "theme",
    "look", "set_url", "autostart", "phone", "phone_pin", "phone_forget", "copy",
    "chat_open", "chat_delete", "chat_send", "chat_stop", "chat_attach", "chat_clear",
    "chat_models",
}
REMEMBERED = {"mode", "improve", "negative", "cfg", "chat/model", "chat/think"}


def file_url(path):
    return QUrl.fromLocalFile(str(path)).toString(QUrl.FullyEncoded) if path else ""


def kind_of(path):
    suffix = Path(path).suffix.lower()
    return "video" if suffix in VIDEO_TYPES else "model" if suffix in MODEL_TYPES else "image"


def result_path(name):
    """A result by its file name. Never anything outside the results folder."""
    name = str(name)
    path = results.RESULTS / name
    if (not name or Path(name).name != name or name.startswith(".") or not path.is_file()
            or path.suffix.lower() not in IMAGE_TYPES | VIDEO_TYPES | MODEL_TYPES):
        raise ValueError("That result no longer exists.")
    return path


def mode_for(key, prompt):
    """The page has one 3D mode: words make a picture first, a photo alone goes straight in."""
    if key == "3d":
        key = "text3d" if prompt.strip() else "trellis"
    if key not in modes.MODES_BY_KEY:
        raise ValueError("Choose a mode.")
    return modes.MODES_BY_KEY[key]


class Bridge(QObject):
    event = Signal(str)

    def __init__(self, window):
        super().__init__(window)
        self.window = window

    @Slot(str, str, result=str)
    def call(self, name, args):
        if name not in ACTIONS:
            return json.dumps({"error": "Unknown action."})
        try:
            return json.dumps(getattr(self.window, "do_" + name)(**json.loads(args or "{}")) or {})
        except (ValueError, OSError) as e:
            return json.dumps({"error": str(e)})


class Page(QWebEnginePage):
    """Shows only the app's own page; web links open in the normal browser."""

    def acceptNavigationRequest(self, url, _kind, _main):
        if url.isLocalFile() and Path(url.toLocalFile()) == PAGE:
            return True
        if url.scheme() in ("http", "https"):
            QDesktopServices.openUrl(url)
        return False


class View(QWebEngineView):
    """Pictures dropped anywhere on the window become the photo."""
    dropped = Signal(list)

    @staticmethod
    def _images(event):
        return [u.toLocalFile() for u in event.mimeData().urls()
                if u.isLocalFile() and Path(u.toLocalFile()).suffix.lower() in IMAGE_TYPES]

    def dragEnterEvent(self, event):
        if self._images(event):
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        event.acceptProposedAction()

    def dropEvent(self, event):
        paths = self._images(event)
        if paths:
            event.acceptProposedAction()
            self.dropped.emit(paths)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("AI Studio")
        self.resize(1280, 880)
        self.setMinimumSize(760, 620)
        self.store = QSettings("AIStudio", "Studio")
        self.url = self.store.value("url", DEFAULT_URL)
        self.job = None
        self.photo = ""
        self.clock = QElapsedTimer()
        self.close_when_done = False
        self.phone_state = {"state": "idle", "stage": "", "value": 0, "max": 0,
                            "error": "", "result": "", "kind": "", "from_phone": False}
        self.tasks = set()
        self.converting = set()
        self.comfy = {"type": "comfy", "state": "starting", "text": "Starting"}
        self.comfy_starting = False

        self.bridge = Bridge(self)
        self.chat = ChatCore(self)
        self.view = View(self)
        self.view.setContextMenuPolicy(Qt.NoContextMenu)
        self.view.dropped.connect(self._dropped)
        page = Page(self.view)
        page.setBackgroundColor(QColor(theme.BACKGROUND))
        page.settings().setAttribute(QWebEngineSettings.PlaybackRequiresUserGesture, False)
        self._add_channel(page)
        self.view.setPage(page)
        self.setCentralWidget(self.view)
        self.setStyleSheet(f"QMainWindow {{ background: {theme.BACKGROUND}; }}")
        # The 3D viewer floats over the page, see-through, where the page asks for it.
        self.model_view = ModelView(see_through=True)
        self.model_view.setParent(self.view)
        self.model_view.hide()
        self.shown3d = ""

        self.phone = PhoneAccess(self, self.store)
        if self.store.value("phone/enabled", "false") == "true":
            try:
                self.phone.start()
            except OSError:
                pass  # can be turned on again in Settings
        self.view.load(QUrl.fromLocalFile(str(PAGE)))

        self.ping = Ping(self)
        self.ping.answered.connect(self._show_connection)
        self.ping_timer = QTimer(self)
        self.ping_timer.timeout.connect(self._check_connection)
        self.ping_timer.start(5000)
        self.launcher = Launcher()
        self._start_comfy()
        self._check_connection()

    def _add_channel(self, page):
        source = QFile(":/qtwebchannel/qwebchannel.js")
        source.open(QIODevice.ReadOnly)
        script = QWebEngineScript()
        script.setName("channel")
        script.setSourceCode(bytes(source.readAll()).decode())
        script.setInjectionPoint(QWebEngineScript.DocumentCreation)
        script.setWorldId(QWebEngineScript.MainWorld)
        page.scripts().insert(script)
        self.channel = QWebChannel(self)
        self.channel.registerObject("studio", self.bridge)
        page.setWebChannel(self.channel)

    # ---------- helpers ----------
    def send(self, event):
        self.bridge.event.emit(json.dumps(event))

    def toast(self, text):
        self.send({"type": "toast", "text": text})

    def run_task(self, fn, ok=None, bad=None):
        task = Task(fn, self)
        if ok:
            task.succeeded.connect(ok)
        if bad:
            task.failed.connect(bad)
        self.tasks.add(task)
        task.finished.connect(lambda: (self.tasks.discard(task), task.deleteLater()))
        task.start()

    # ---------- the page starts ----------
    def do_ready(self):
        value = self.store.value
        self.run_task(self._list_results, lambda items: self.send(
            {"type": "results", "items": items, "show": items[0]["name"] if items else ""}))
        self.chat.refresh_models()
        return {
            "modes": {m.key: {"sizes": [label for label, _w, _h in m.sizes], "steps": m.steps,
                              "prompt": value(f"{m.key}/prompt", ""),
                              "size": value(f"{m.key}/size", ""),
                              "savedSteps": int(value(f"{m.key}/steps", m.steps))}
                      for m in modes.MODES},
            "mode": value("mode", "zimage"), "improve": value("improve", "true") == "true",
            "negative": value("negative", modes.DEFAULT_NEGATIVE),
            "cfg": float(value("cfg", 5.0)), "think": value("chat/think", "false") == "true",
            "look": value("look", LOOKS[0]), "theme": theme.NAME, "themes": self._themes(),
            "url": self.url, "autostart": value("comfy/autostart", "true") == "true",
            "phone": self._phone_info(), "comfy": self.comfy, "chat": self.chat.state(),
            "live": self._live(theme.NAME),
        }

    def _themes(self):
        out = []
        for name in theme.available():
            c = theme.colors(name)
            out.append({"name": name, "light": c["LIGHT"], "live": c["LIVE"], "colors": {
                "bg": c["BACKGROUND"], "card": c["CARD"], "field": c["FIELD"], "text": c["TEXT"],
                "soft": c["MUTED"], "accent": c["ACCENT"], "on": c["ON_ACCENT"],
                "good": c["GOOD"], "bad": c["BAD"]}})
        return out

    # ---------- results ----------
    def _item(self, path, make_thumb=False):
        kind = kind_of(path)
        thumb, webm = media.cached(path)
        if make_thumb and kind == "image" and not thumb.is_file():
            thumb.parent.mkdir(exist_ok=True)
            read_image(path, 420).convertToFormat(QImage.Format_RGB32).save(str(thumb), "JPG", 85)
        return {"name": path.name, "kind": kind,
                "thumb": file_url(thumb) if thumb.is_file() else "",
                "url": file_url(path) if kind == "image" else
                       file_url(webm) if kind == "video" and webm.is_file() else ""}

    def _list_results(self):
        if not results.RESULTS.is_dir():
            return []
        files = [p for p in results.RESULTS.iterdir()
                 if p.suffix.lower() in IMAGE_TYPES | VIDEO_TYPES | MODEL_TYPES]
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return [self._item(p, make_thumb=True) for p in files[:60]]

    def do_preview(self, name):
        """Prepare a video the page can play, then tell it."""
        path = result_path(name)
        if name in self.converting:
            return
        self.converting.add(name)
        thumb, webm = media.cached(path)

        def ok(_):
            self.converting.discard(name)
            if path.is_file():
                self.send({"type": "preview", "item": self._item(path)})
            else:
                media.forget(path)  # deleted while it was being prepared

        def bad(error):
            self.converting.discard(name)
            self.toast(error)
        self.run_task(lambda: media.to_webm(path, webm, thumb, self.launcher.python), ok, bad)

    def do_view3d(self, name="", x=0, y=0, w=0, h=0):
        """Show a 3D result at this place on the page, or hide the viewer."""
        if not name:
            self.model_view.hide()
            return
        path = result_path(name)
        self.model_view.setGeometry(QRect(round(x), round(y), max(round(w), 50), max(round(h), 50)))
        if self.shown3d != name:
            self.model_view.show_file(path)
            self.shown3d = name
        self.model_view.show()
        self.model_view.raise_()

    def do_open_file(self, name):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(result_path(name))))

    def do_open_folder(self):
        results.RESULTS.mkdir(exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(results.RESULTS)))

    def do_describe_delete(self, names):
        """What the confirm dialog should say about these results."""
        paths = [result_path(n) for n in names]
        words = {"image": "image", "video": "video", "model": "3D model"}
        counts = [(sum(kind_of(p) == k for p in paths), w) for k, w in words.items()]
        what = " and ".join(f"{n} {w}{'s' if n != 1 else ''}" for n, w in counts if n)
        if len(paths) == 1:
            what = "this " + words[kind_of(paths[0])]
        both = any(results.find_original(p) for p in paths)
        return {"title": f"Delete {what}?", "text":
                "Removed for good from AI Studio" + (" and ComfyUI's output folder" if both else "")
                + ". This does not go to the Recycle Bin and cannot be undone."}

    def do_delete(self, names):
        paths = [result_path(n) for n in names]
        if self.shown3d in names:
            self.model_view.hide()
            self.model_view.reset()
            self.shown3d = ""
        gone, failed = [], []
        for path in paths:
            try:
                results.delete_result(path)
                media.forget(path)
                gone.append(path.name)
            except OSError:
                (failed if path.exists() else gone).append(path.name)
        if failed:
            self.toast("Could not delete " + ", ".join(failed) + ". It may be open elsewhere.")
        return {"gone": gone}

    # ---------- the photo ----------
    def _set_photo(self, path):
        if path and read_image(path, 64).isNull():
            raise ValueError("That file could not be opened as a picture.")
        self.photo = str(path)
        self.send({"type": "photo", "url": file_url(path)})

    def do_choose_photo(self):
        QTimer.singleShot(0, self._choose_photo)  # not from inside the page's call

    def _choose_photo(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a photo", str(Path.home()), IMAGE_FILTER)
        if path:
            try:
                self._set_photo(path)
            except ValueError as e:
                self.toast(str(e))

    def do_clear_photo(self):
        self._set_photo("")

    def do_use_photo(self, name):
        path = result_path(name)
        if kind_of(path) != "image":
            raise ValueError("Only pictures can be used as the photo.")
        self._set_photo(path)

    def _dropped(self, paths):
        self.view.page().runJavaScript("currentPage()", 0, lambda page: self._drop_on(page, paths))

    def _drop_on(self, page, paths):
        if page == "chat":
            self.chat.attach(paths)
            return
        try:
            self._set_photo(paths[0])
        except ValueError as e:
            self.toast(str(e))

    # ---------- generating ----------
    def do_remember(self, key, value):
        parts = key.split("/")
        per_mode = (len(parts) == 2 and parts[0] in modes.MODES_BY_KEY
                    and parts[1] in ("prompt", "size", "steps"))
        if key in REMEMBERED or per_mode:
            self.store.setValue(
                key, ("true" if value else "false") if isinstance(value, bool) else value)

    def _size(self, mode, size, image):
        """(width, height) for the page's or phone's choice, or None if the mode has none."""
        if not mode.sizes:
            return None
        if size == "match":
            if not image:
                return modes.VIDEO_SIZES[0][1:]
            picture = read_image(image)
            return modes.fit_size(picture.width(), picture.height())
        return {label: (w, h) for label, w, h in mode.sizes}.get(size, mode.sizes[0][1:])

    def do_generate(self, mode, prompt, size="", seconds=5, steps=None, cfg=5.0, negative="",
                    improve=True, seed="", force=False):
        if self.job:
            raise ValueError("Something is already being made.")
        if self.chat.busy:
            raise ValueError(CHAT_BUSY)
        chosen = mode_for(mode, prompt)
        image = self.photo if chosen.image != "none" else ""
        if image and not Path(image).is_file():
            raise ValueError("The photo no longer exists. Choose it again.")
        seed = str(seed).strip()
        if seed and (not seed.isdigit() or int(seed) > modes.MAX_SEED):
            raise ValueError("The seed has to be a whole number.")
        settings = modes.Settings(
            prompt=prompt, seed=int(seed) if seed else modes.random_seed(),
            steps=max(1, min(int(steps or chosen.steps), 100)) if chosen.tunable else chosen.steps,
            image=image, negative=negative, seconds=max(1, min(int(seconds), 5)),
            cfg=max(1.0, min(float(cfg), 12.0)), improve=bool(improve))
        problem = modes.check(chosen, settings)
        if problem:
            raise ValueError(problem)
        wanted = self._size(chosen, size, image)
        if wanted:
            settings.width, settings.height = wanted
        if chosen.model3d and not force and gpu_programs_running():
            return {"confirm": "Blender is open", "text": "3D needs nearly all of the graphics "
                    "card. If Blender is rendering, this will probably run out of memory."}
        self._start_job(chosen, settings, image, from_phone=False)
        return {"seed": str(settings.seed)}

    def generate_from_phone(self, request):
        """Start a job sent by the phone page. Returns an error message, or ""."""
        if self.job:
            return "Your PC is already making something. Wait for it to finish."
        if self.chat.busy:
            return CHAT_BUSY
        mode = modes.MODES_BY_KEY[request["mode"]]
        image = str(phone.save_upload(request["image"], PHONE_UPLOADS)) if request["image"] else ""
        value = self.store.value
        settings = modes.Settings(
            prompt=request["prompt"], seed=modes.random_seed(),
            steps=int(value(f"{mode.key}/steps", mode.steps)), image=image,
            negative=value("negative", modes.DEFAULT_NEGATIVE), seconds=request["seconds"],
            cfg=float(value("cfg", 5.0)), improve=request["improve"])
        size = request["size"]
        if size:
            settings.width, settings.height = (
                self._size(mode, "match", image) if size == "match" else size)
        problem = modes.check(mode, settings)
        if problem:
            return problem
        self._start_job(mode, settings, image, from_phone=True)
        return ""

    def _start_job(self, mode, settings, image, from_phone):
        self.phone_state = {"state": "running", "stage": "Getting ready", "value": 0, "max": 0,
                            "error": "", "result": "", "kind": "", "from_phone": from_phone}
        self.job = Job(self.url, mode.key, settings, image, self)
        self.job.from_phone = from_phone
        self.job.heavy = mode.model3d
        self.job.progress.connect(self._progress)
        self.job.succeeded.connect(self._succeeded)
        self.job.failed.connect(self._failed)
        self.job.stopped.connect(lambda: self._ended("cancelled"))
        self.job.finished.connect(self._finished)
        self.chat.unload()  # its memory is needed now
        self.clock.start()
        self._send_job()
        self.job.start()

    def _send_job(self):
        state = {k: self.phone_state[k] for k in ("state", "stage", "value", "max", "error",
                                                  "from_phone")}
        self.send({"type": "job", **state, "heavy": bool(self.job and self.job.heavy),
                   "elapsed": self.clock.elapsed() // 1000 if self.job else 0})

    def _progress(self, node, value, maximum):
        sampling = node == "KSampler" and maximum > 0
        self.phone_state.update(stage=STAGES.get(node, "Working"),
                                value=value if sampling else 0, max=maximum if sampling else 0)
        self._send_job()

    def _ended(self, state, **more):
        self.phone_state.update(state=state, **more)
        self._send_job()

    def _succeeded(self, paths):
        # Text to 3D returns a picture and a model; the model is the one to show.
        paths = sorted((Path(p) for p in paths), key=lambda p: kind_of(p) != "model")
        took = self.clock.elapsed() // 1000
        items = [self._item(p, make_thumb=True) for p in paths]
        self._ended("done", result=paths[0].name, kind=kind_of(paths[0]))
        self.send({"type": "made", "items": items, "took": took})

    def _failed(self, message):
        self._ended("failed", error=message)

    def do_cancel(self):
        self.cancel()

    def cancel(self):
        if self.job:
            self.job.cancel()
            self.phone_state.update(stage="Stopping", value=0, max=0)
            self._send_job()

    def _finished(self):
        if self.phone_state["state"] == "running":
            self._ended("idle")
        self.job.deleteLater()
        self.job = None
        if self.close_when_done:
            self.close()

    # ---------- ComfyUI ----------
    def _check_connection(self):
        if not self.ping.isRunning() and not self.job:
            self.ping.url = self.url
            self.ping.start()

    def _start_comfy(self):
        self.comfy_starting = False
        host = urllib.parse.urlparse(self.url).hostname or "127.0.0.1"
        if (self.store.value("comfy/autostart", "true") != "true"
                or host not in ("127.0.0.1", "localhost", "::1")):
            return
        self.comfy_starting = True

        def ok(what):
            self.comfy_starting = what in ("started", "adopted")
            self._check_connection()

        def bad(message):
            self.comfy_starting = False
            self.toast(message)
        self.run_task(lambda: self.launcher.start(self.url), ok, bad)

    def _show_connection(self, ok):
        if ok:
            self.comfy_starting = False
            new = ("ready", "Ready")
        elif self.comfy_starting and not self.launcher.exited():
            new = ("starting", "Starting")
        elif self.launcher.pid and self.launcher.exited():
            new = ("off", "ComfyUI stopped")
        else:
            new = ("off", "ComfyUI is off")
        if (self.comfy["state"], self.comfy["text"]) != new:
            self.comfy = {"type": "comfy", "state": new[0], "text": new[1]}
            self.send(self.comfy)

    def do_set_url(self, url):
        self.url = url.strip() or DEFAULT_URL
        self.store.setValue("url", self.url)
        self._check_connection()
        return {"url": self.url}

    def do_autostart(self, on):
        self.store.setValue("comfy/autostart", "true" if on else "false")

    # ---------- looks and themes ----------
    def do_look(self, name):
        if name in LOOKS:
            self.store.setValue("look", name)

    def do_theme(self, name):
        if name not in theme.THEMES:
            raise ValueError("Unknown theme.")
        theme.apply(QApplication.instance(), name)
        self.store.setValue("theme", name)
        self.setStyleSheet(f"QMainWindow {{ background: {theme.BACKGROUND}; }}")
        self.model_view.restyle()
        return {"live": self._live(name)}

    def _live(self, name):
        """The live theme's video, as something the page can play. Converted if needed."""
        source = theme.video(name)
        if not source:
            return ""
        webm = theme.VIDEO_FOLDER / "webm" / (source.stem + ".webm")
        if webm.is_file():
            return file_url(webm)
        if webm.name not in self.converting:
            self.converting.add(webm.name)

            def ok(_):
                self.converting.discard(webm.name)
                self.send({"type": "live", "theme": name, "url": file_url(webm)})

            def bad(error):
                self.converting.discard(webm.name)
                self.toast(error)
            # Launcher is created after the page; its Python path needs no running ComfyUI.
            self.run_task(lambda: media.to_webm(source, webm, "", Launcher().python), ok, bad)
        return ""

    # ---------- phone ----------
    def _phone_info(self):
        return {"on": bool(self.phone.server), "address": self.phone.address, "pin": self.phone.pin}

    def do_phone(self, on):
        try:
            self.phone.start() if on else self.phone.stop()
        except OSError as e:
            raise ValueError(f"Phone access could not start. {e}")
        return self._phone_info()

    def do_phone_pin(self, pin):
        pin = str(pin).strip()
        if not (pin.isdigit() and 4 <= len(pin) <= 12):
            raise ValueError("Use 4 to 12 digits for the PIN.")
        if pin != self.phone.pin:
            self.phone.set_pin(pin)
        return self._phone_info()

    def do_phone_forget(self):
        self.phone.access.forget_all()

    def do_copy(self, text):
        QGuiApplication.clipboard().setText(str(text))

    # ---------- chat ----------
    def do_chat_open(self, id=""):
        return self.chat.open(id)

    def do_chat_delete(self, id):
        return self.chat.delete(id)

    def do_chat_send(self, text, model, think=False):
        if self.job:
            raise ValueError("Wait for the picture or video to finish first.")
        self.chat.ask(text, model, bool(think))

    def do_chat_stop(self):
        self.chat.stop()

    def do_chat_attach(self):
        QTimer.singleShot(0, self._chat_attach)

    def _chat_attach(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Attach pictures", str(Path.home()), IMAGE_FILTER)
        if paths:
            self.chat.attach(paths)

    def do_chat_clear(self):
        self.chat.clear_attached()

    def do_chat_models(self):
        self.chat.refresh_models()

    # ---------- the window ----------
    def changeEvent(self, event):
        if event.type() == QEvent.WindowStateChange:
            self.send({"type": "asleep", "on": self.isMinimized()})
        super().changeEvent(event)

    def closeEvent(self, event):
        if self.job:
            if not self.close_when_done:
                answer = QMessageBox.question(
                    self, "AI Studio", "Something is still being made. Cancel it and close?")
                if answer != QMessageBox.Yes:
                    event.ignore()
                    return
                if self.job:  # it may have ended while the question was open
                    self.close_when_done = True
                    self.cancel()
            if self.job:
                event.ignore()
                return
        self.chat.shutdown()
        self.phone.stop(remember=False)
        # A ComfyUI that is busy (a phone job, say) is left to finish; see launcher.py.
        if not launcher_busy(self.url):
            self.launcher.stop()
        self.ping_timer.stop()
        self.ping.wait(6000)
        for task in list(self.tasks):
            task.wait(5000)
        self.view.setPage(None)
        super().closeEvent(event)
