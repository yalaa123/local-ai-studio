"""The desktop window."""
import subprocess
import threading
import urllib.parse
from pathlib import Path

from PySide6.QtCore import (
    QElapsedTimer, QEvent, QPoint, QRect, QSettings, QSize, Qt, QThread, QTimer, QUrl, Signal,
)
from PySide6.QtGui import (
    QColor, QCursor, QDesktopServices, QIcon, QImage, QImageReader, QKeySequence, QPainter, QPixmap,
    QShortcut,
)
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QListView, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSpinBox,
    QSplitter, QStackedWidget, QStyle, QVBoxLayout, QWidget,
)

from . import modes, phone, results, theme
from .chat_ui import ChatPage, Task
from .launcher import Launcher, busy as launcher_busy
from .model_view import ModelView, model_icon
from .phone_ui import PhoneAccess, PhoneDialog
from .comfy import DEFAULT_URL, IMAGE_TYPES, Cancelled, ComfyClient

RESULTS = results.RESULTS
PHONE_UPLOADS = results.APP / "phone_uploads"  # photos sent from the phone
VIDEO_TYPES = {".mp4", ".webm", ".mov", ".mkv"}
MODEL_TYPES = {".glb"}  # 3D models from Image to 3D
STAGES = {
    "UNETLoader": "Loading the model",
    "CheckpointLoaderSimple": "Loading the model",
    "CLIPLoader": "Loading the text encoder",
    "DualCLIPLoader": "Loading the text encoder",
    "VAELoader": "Loading the VAE",
    "TextGenerateV2": "Improving your prompt",
    "CLIPTextEncode": "Reading your prompt",
    "KSampler": "Generating",
    "VAEDecode": "Turning the result into pixels",
    "SaveImage": "Saving",
    "SaveVideo": "Saving the video",
    "RemoveBackground": "Removing the background",
    "Trellis2Conditioning": "Looking at the picture",
    "VaeDecodeStructureTrellis2": "Building the rough shape",
    "Trellis2UpsampleStage": "Adding detail to the shape",
    "VaeDecodeShapeTrellis": "Building the detailed shape",
    "VaeDecodeTextureTrellis": "Building the colours",
    "RemeshMesh": "Cleaning up the mesh",
    "DecimateMesh": "Simplifying the mesh",
    "UnwrapMesh": "Unwrapping the texture",
    "BakeTextureFromVoxel": "Baking the colours",
    "BakeNormalMapFromMesh": "Baking surface detail",
    "BakeAmbientOcclusion": "Baking shadows",
    "SaveGLB": "Saving the 3D model",
}


def gpu_programs_running():
    """True if a program known to use a lot of graphics memory is open (Blender)."""
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq blender.exe", "/NH"],
                             capture_output=True, text=True, timeout=5,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return "blender.exe" in out.lower()


def read_image(path, bound=None):
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    if bound and reader.size().isValid():
        reader.setScaledSize(reader.size().scaled(bound, bound, Qt.KeepAspectRatio))
    return reader.read()


class Job(QThread):
    progress = Signal(str, int, int)
    succeeded = Signal(list)
    failed = Signal(str)
    stopped = Signal()

    def __init__(self, url, mode_key, settings, image_path, parent=None):
        super().__init__(parent)
        self.url, self.mode_key = url, mode_key
        self.settings, self.image_path = settings, image_path
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def _report(self, node, value, maximum):
        self.progress.emit(node, int(value), int(maximum))

    def run(self):
        try:
            client = ComfyClient(self.url)
            if self.image_path:
                self.settings.image = client.upload_image(self.image_path)
            graph = modes.build(self.mode_key, self.settings)
            files = client.run(graph, self._report, self._cancel.is_set)
            saved = []
            for info in files:
                copy = client.download(info, RESULTS)
                try:
                    results.record_source(copy, info)  # so Delete can find the original
                except OSError:
                    pass
                saved.append(str(copy))
            self.succeeded.emit(saved)
        except Cancelled:
            self.stopped.emit()
        except Exception as e:  # shown to the user instead of ending the thread silently
            self.failed.emit(str(e) or type(e).__name__)


class Ping(QThread):
    answered = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.url = DEFAULT_URL

    def run(self):
        try:
            ComfyClient(self.url).ping()
            self.answered.emit(True)
        except Exception:
            self.answered.emit(False)


class ImageView(QLabel):
    """A label that keeps its picture fitted to its size."""

    def __init__(self, text=""):
        super().__init__(text)
        self.placeholder = text
        self._picture = QPixmap()
        self.setAlignment(Qt.AlignCenter)
        self.setWordWrap(True)
        self.setMinimumSize(200, 150)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)

    def show_file(self, path):
        picture = QPixmap.fromImage(read_image(path))
        if picture.isNull():
            return False
        self._picture = picture
        self._fit()
        return True

    def reset(self):
        self._picture = QPixmap()
        self.setPixmap(QPixmap())
        self.setText(self.placeholder)

    def _fit(self):
        if not self._picture.isNull():
            self.setPixmap(self._picture.scaled(
                self.contentsRect().size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()


class DropBox(ImageView):
    """Click or drop a file here to choose the input image."""

    def __init__(self):
        super().__init__("Drop an image here, or click to choose one")
        self.path = ""
        self.setAcceptDrops(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(180)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setObjectName("drop")

    def set_path(self, path):
        if Path(path).suffix.lower() not in IMAGE_TYPES or not self.show_file(path):
            QMessageBox.warning(self, "Image", "That file could not be opened as a "
                                "PNG, JPG, WEBP or BMP image.")
            return
        self.path = str(path)

    def clear_path(self):
        self.path = ""
        self.reset()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            path, _ = QFileDialog.getOpenFileName(
                self, "Choose an image", str(Path.home()),
                "Images (*.png *.jpg *.jpeg *.webp *.bmp)")
            if path:
                self.set_path(path)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if urls and urls[0].isLocalFile():
            self.set_path(urls[0].toLocalFile())
            event.acceptProposedAction()


class LiveBackground(QWidget):
    """The window's background: a muted, looping video under a tint, for live themes.

    Frames are drawn at most FPS times a second to keep the CPU cost down, and the
    video stops while anything has asked it to hold (a generation, a minimised window).
    """

    FPS = 30

    def __init__(self):
        super().__init__()
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.audio.setMuted(True)
        self.player.setAudioOutput(self.audio)
        self.sink = QVideoSink(self)
        self.player.setVideoSink(self.sink)
        self.player.setLoops(QMediaPlayer.Infinite)
        self.sink.videoFrameChanged.connect(self._new_frame)
        self.frame = QImage()
        self.clock = QElapsedTimer()
        self.holds = set()
        self.path = None

    def set_video(self, path):
        """Play this file behind the window, or nothing when path is None."""
        path = str(path) if path else None
        if path == self.path:
            return
        self.path = path
        self.player.stop()
        self.frame = QImage()
        self.player.setSource(QUrl.fromLocalFile(path) if path else QUrl())
        self._play_or_pause()
        self.update()

    def hold(self, reason, on):
        """Pause while any reason is on; resume once all are off."""
        (self.holds.add if on else self.holds.discard)(reason)
        self._play_or_pause()

    def _play_or_pause(self):
        if not self.path:
            return
        if self.holds:
            self.player.pause()
        else:
            self.player.play()

    def _new_frame(self, frame):
        if self.clock.isValid() and self.clock.elapsed() < 1000 // self.FPS - 5:  # a little slack for timer jitter
            return
        self.clock.start()
        image = frame.toImage()
        if not image.isNull():
            self.frame = image
            self.update()

    def paintEvent(self, event):
        if self.frame.isNull():
            return
        painter = QPainter(self)
        # Fill the window, cropping the video's edges rather than leaving bars.
        size = self.frame.size().scaled(self.size(), Qt.KeepAspectRatioByExpanding)
        target = QRect(QPoint(0, 0), size)
        target.moveCenter(self.rect().center())
        painter.drawImage(target, self.frame)
        tint = QColor(theme.BACKGROUND)
        tint.setAlphaF(theme.TINT_OPACITY)
        painter.fillRect(self.rect(), tint)


def block(title, *widgets):
    """A titled group of controls that can be hidden as one."""
    box = QWidget()
    layout = QVBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    if title:
        label = QLabel(title.upper())
        label.setObjectName("section")
        layout.addWidget(label)
    for widget in widgets:
        layout.addWidget(widget)
    layout.addStretch(1)
    return box


def button(text, name=""):
    widget = QPushButton(text)
    widget.setObjectName(name)
    widget.setCursor(Qt.PointingHandCursor)
    return widget


def card():
    """A rounded panel and the layout inside it."""
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(14, 14, 14, 14)
    layout.setSpacing(10)
    return frame, layout


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("AI Studio")
        self.resize(1250, 850)
        self.store = QSettings("AIStudio", "Studio")
        self.job = None
        self.mode = None
        self.current_file = ""
        self.stage_text = ""
        self.clock = QElapsedTimer()
        self.close_when_done = False
        self.chat_busy = False
        # What the phone page shows about the current or last job.
        self.phone_state = {"state": "idle", "stage": "", "value": 0, "max": 0,
                            "error": "", "result": "", "kind": "", "from_phone": False}

        self._make_widgets()
        self.phone = PhoneAccess(self, self.store)
        if self.store.value("phone/enabled", "false") == "true":
            try:
                self.phone.start()
            except OSError:
                pass  # turned on again from the Phone button
        self.update_phone_button()
        self._load_gallery()

        saved = self.store.value("mode", modes.MODES[0].key)
        index = max(self.mode_box.findData(saved), 0)
        self.mode_box.setCurrentIndex(index)
        self.mode_box.currentIndexChanged.connect(self._change_mode)
        self._change_mode()

        self.tick = QTimer(self)
        self.tick.timeout.connect(self._update_status)
        self.tick.start(1000)

        self.ping = Ping(self)
        self.ping.answered.connect(self._show_connection)
        self.ping_timer = QTimer(self)
        self.ping_timer.timeout.connect(self._check_connection)
        self.ping_timer.start(5000)
        self.launcher = Launcher()
        self._start_comfy()
        self._check_connection()

    # ---------- layout ----------
    def _make_widgets(self):
        self.url_edit = QLineEdit(self.store.value("url", DEFAULT_URL))
        self.url_edit.setFixedWidth(210)
        self.url_edit.setToolTip("ComfyUI address")
        self.url_edit.editingFinished.connect(self._check_connection)
        self.connection = QLabel("Checking ComfyUI...")
        self.connected = None
        self._style_connection()

        self.theme_box = QComboBox()
        self.theme_box.addItems(theme.available())
        self.theme_box.setCurrentText(theme.NAME)
        self.theme_box.setToolTip("Theme")
        self.theme_box.currentTextChanged.connect(self._change_theme)

        self.mode_box = QComboBox()
        for mode in modes.MODES:
            self.mode_box.addItem(mode.title, mode.key)
        self.hint = QLabel()
        self.hint.setObjectName("muted")
        self.hint.setWordWrap(True)

        self.drop = DropBox()
        clear = button("Remove image", "flat")
        clear.clicked.connect(self.drop.clear_path)
        self.image_block = block("Input image", self.drop, clear)

        self.prompt = QPlainTextEdit()
        self.prompt.setPlaceholderText("What do you want?")
        self.prompt.setFixedHeight(120)
        self.prompt_block = block("Prompt", self.prompt)

        self.negative = QPlainTextEdit(self.store.value("negative", modes.DEFAULT_NEGATIVE))
        self.negative.setFixedHeight(70)
        self.negative_block = block("Things to avoid", self.negative)

        self.improve = QCheckBox("Let the AI expand my prompt (slower)")
        self.improve.setChecked(self.store.value("improve", "true") == "true")

        self.size_box = QComboBox()
        self.size_block = block("Size", self.size_box)

        self.seconds = QSpinBox()
        self.seconds.setRange(1, 5)
        self.seconds.setValue(5)
        self.seconds.setSuffix(" seconds")
        self.length_block = block("Length", self.seconds)

        self.steps = QSpinBox()
        self.steps.setRange(1, 100)
        self.cfg = QDoubleSpinBox()
        self.cfg.setRange(1.0, 12.0)
        self.cfg.setSingleStep(0.5)
        self.cfg.setValue(5.0)
        self.cfg_block = block("CFG (prompt strength)", self.cfg)

        self.seed = QLineEdit("0")
        self.new_seed = QCheckBox("New seed every time")
        self.new_seed.setChecked(True)

        numbers = QHBoxLayout()
        numbers.setSpacing(10)
        self.steps_block = block("Steps", self.steps)
        numbers.addWidget(self.steps_block, 1)
        numbers.addWidget(self.cfg_block, 1)
        self.advanced = QWidget()
        advanced_layout = QVBoxLayout(self.advanced)
        advanced_layout.setContentsMargins(0, 0, 0, 0)
        advanced_layout.setSpacing(12)
        advanced_layout.addLayout(numbers)
        advanced_layout.addWidget(block("Seed", self.seed, self.new_seed))
        self.advanced_button = button("", "flat")
        self.advanced_button.setCheckable(True)
        self.advanced_button.toggled.connect(self._show_advanced)
        self.advanced_button.setChecked(self.store.value("advanced", "false") == "true")
        self._show_advanced(self.advanced_button.isChecked())

        self.generate_button = button("Generate", "primary")
        self.generate_button.setToolTip("Ctrl+Enter")
        self.generate_button.clicked.connect(self.generate)
        QShortcut(QKeySequence("Ctrl+Return"), self).activated.connect(self._shortcut_generate)
        self.cancel_button = button("Cancel", "danger")
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.hide()
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.hide()
        self.status = QLabel("Ready")
        self.status.setObjectName("muted")
        self.status.setAlignment(Qt.AlignCenter)
        self.status.setWordWrap(True)

        sizes = QHBoxLayout()
        sizes.setSpacing(10)
        sizes.addWidget(self.size_block, 3)
        sizes.addWidget(self.length_block, 2)

        form = QWidget()
        layout = QVBoxLayout(form)
        layout.setContentsMargins(0, 0, 8, 0)
        layout.setSpacing(16)
        for widget in (
            block("Mode", self.mode_box, self.hint), self.image_block,
            self.prompt_block, self.improve, self.negative_block,
        ):
            layout.addWidget(widget)
        layout.addLayout(sizes)
        layout.addWidget(self.advanced_button)
        layout.addWidget(self.advanced)
        layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(form)
        # Let the card behind show through.
        scroll.viewport().setAutoFillBackground(False)
        form.setAutoFillBackground(False)

        # Generate stays visible however small the window is.
        left, left_layout = card()
        left.setMinimumWidth(360)
        left_layout.addWidget(scroll, 1)
        for widget in (self.progress, self.generate_button, self.cancel_button, self.status):
            left_layout.addWidget(widget)

        self.empty = QLabel("Your results will appear here")
        self.empty.setObjectName("empty")
        self.empty.setAlignment(Qt.AlignCenter)
        self.image_view = ImageView()
        self.video_widget = QVideoWidget()
        self.player = QMediaPlayer(self)
        self.player.setVideoOutput(self.video_widget)
        self.player.setLoops(-1)
        self.player.errorOccurred.connect(self._video_error)
        play = button("Play / Pause")
        play.clicked.connect(self._toggle_play)
        video_page = QWidget()
        video_layout = QVBoxLayout(video_page)
        video_layout.setContentsMargins(0, 0, 0, 0)
        video_layout.addWidget(self.video_widget, 1)
        video_layout.addWidget(play, 0, Qt.AlignCenter)
        self.video_page = video_page
        self.model_view = ModelView()
        self.viewer = QStackedWidget()
        for page in (self.empty, self.image_view, video_page, self.model_view):
            self.viewer.addWidget(page)

        self.use_button = button("Use as input image")
        self.use_button.clicked.connect(self._use_as_input)
        self.open_button = button("Open file")
        self.open_button.clicked.connect(lambda: self._open(self.current_file))
        folder_button = button("Open results folder")
        folder_button.clicked.connect(self._open_folder)
        actions = QHBoxLayout()
        actions.addWidget(self.use_button)
        actions.addWidget(self.open_button)
        actions.addStretch(1)
        actions.addWidget(folder_button)

        self.gallery = QListWidget()
        self.gallery.setObjectName("gallery")
        self.gallery.setViewMode(QListView.IconMode)
        self.gallery.setFlow(QListView.LeftToRight)
        self.gallery.setWrapping(False)
        self.gallery.setMovement(QListView.Static)
        self.gallery.setIconSize(QSize(96, 96))
        self.gallery.setSpacing(4)
        self.gallery.setFixedHeight(142)
        self.gallery.setHorizontalScrollMode(QListView.ScrollPerPixel)
        self.gallery.currentItemChanged.connect(self._select)
        self._setup_delete_badge()

        view_card, view_layout = card()
        view_layout.addWidget(self.viewer, 1)
        view_layout.addLayout(actions)
        gallery_card, gallery_layout = card()
        history_title = QLabel("RECENT")
        history_title.setObjectName("section")
        # Picking several results to delete at once.
        self.select_button = button("Select", "flat")
        self.select_button.setCheckable(True)
        self.select_button.setToolTip("Pick several to delete. Ctrl+click and Shift+click work too.")
        self.select_button.toggled.connect(self._select_mode)
        self.select_all_button = button("Select all", "flat")
        self.select_all_button.clicked.connect(self.gallery.selectAll)
        self.delete_selected_button = button("Delete", "danger")
        self.delete_selected_button.clicked.connect(
            lambda: self._confirm_delete(self.gallery.selectedItems()))
        # Room for the longest label, so the count never gets cut off.
        self.delete_selected_button.setMinimumWidth(
            self.delete_selected_button.fontMetrics().horizontalAdvance("Delete (999)") + 40)
        header = QHBoxLayout()
        header.addWidget(history_title)
        header.addStretch(1)
        for widget in (self.select_all_button, self.delete_selected_button, self.select_button):
            header.addWidget(widget)
        gallery_layout.addLayout(header)
        gallery_layout.addWidget(self.gallery)
        self.gallery.setSelectionMode(QListView.ExtendedSelection)
        self.gallery.itemSelectionChanged.connect(self._update_selection_buttons)
        self._update_selection_buttons()

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(10)
        right_layout.addWidget(view_card, 1)
        right_layout.addWidget(gallery_card)

        splitter = QSplitter()
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setSizes([420, 830])
        splitter.setStretchFactor(1, 1)

        # The chatbot is its own page; it shares only the window and the graphics card.
        self.chat_page = ChatPage(self.store, self.url_edit.text)
        self.chat_page.busy_changed.connect(self._chat_busy)
        self.pages = QStackedWidget()
        self.pages.addWidget(splitter)
        self.pages.addWidget(self.chat_page)
        self.page_buttons = []
        for index, label in enumerate(("Create", "Chat")):
            page_button = button(label, "tab")
            page_button.setCheckable(True)
            page_button.clicked.connect(lambda _=False, i=index: self._show_page(i))
            self.page_buttons.append(page_button)

        title = QLabel("AI Studio")
        title.setObjectName("title")
        top = QHBoxLayout()
        top.addWidget(title)
        top.addSpacing(16)
        for page_button in self.page_buttons:
            top.addWidget(page_button)
        top.addStretch(1)
        top.addWidget(self.connection)
        top.addWidget(self.url_edit)
        self.phone_button = button("Phone")
        self.phone_button.setToolTip("Use AI Studio from your phone on the home Wi-Fi")
        self.phone_button.clicked.connect(self._show_phone_dialog)
        top.addWidget(self.phone_button)
        top.addWidget(self.theme_box)

        central = self.background = LiveBackground()
        central.set_video(theme.video(theme.NAME))
        outer = QVBoxLayout(central)
        outer.setContentsMargins(16, 12, 16, 16)
        outer.setSpacing(12)
        outer.addLayout(top)
        outer.addWidget(self.pages, 1)
        self.setCentralWidget(central)
        self._show_page(int(self.store.value("page", 0)))
        self._update_actions()

    def _show_phone_dialog(self):
        PhoneDialog(self.phone, self).exec()
        self.update_phone_button()

    def update_phone_button(self):
        on = bool(self.phone.server)
        self.phone_button.setText("●  Phone on" if on else "Phone")
        self.phone_button.setToolTip(self.phone.address if on else
                                     "Use AI Studio from your phone on the home Wi-Fi")

    def _show_page(self, index):
        index = index if index in (0, 1) else 0
        self.pages.setCurrentIndex(index)
        for i, page_button in enumerate(self.page_buttons):
            page_button.setChecked(i == index)
        self.store.setValue("page", index)

    def _chat_busy(self, busy):
        # A chat reply and a generation would fight over the graphics card.
        self.chat_busy = busy
        if not self.job:
            self.generate_button.setEnabled(not busy)
            self.generate_button.setToolTip(
                "Wait for the chat reply to finish" if busy else "Ctrl+Enter")

    def _show_advanced(self, shown):
        self.advanced.setVisible(shown)
        arrow = "\u25be" if shown else "\u25b8"
        self.advanced_button.setText(f"{arrow}  Advanced settings")

    # ---------- modes ----------
    def _remember_mode(self):
        if self.mode:
            key = self.mode.key
            self.store.setValue(f"{key}/prompt", self.prompt.toPlainText())
            self.store.setValue(f"{key}/steps", self.steps.value())
            if self.mode.sizes:
                self.store.setValue(f"{key}/size", self.size_box.currentText())

    def _change_mode(self, *_):
        self._remember_mode()
        mode = self.mode = modes.MODES_BY_KEY[self.mode_box.currentData()]
        self.hint.setText(mode.hint)
        self.image_block.setVisible(mode.image != "none")
        self.negative_block.setVisible(mode.video)
        self.length_block.setVisible(mode.video)
        self.cfg_block.setVisible(mode.video)
        self.improve.setVisible(mode.improve)
        self.prompt_block.setVisible(mode.prompt)
        self.steps_block.setVisible(mode.tunable)
        self.size_block.setVisible(bool(mode.sizes))
        self.size_box.clear()
        if mode.video:
            self.size_box.addItem("Match the input image", "match")
        for label, width, height in mode.sizes:
            self.size_box.addItem(label, (width, height))
        wanted = self.size_box.findText(self.store.value(f"{mode.key}/size", ""))
        self.size_box.setCurrentIndex(max(wanted, 0))
        self.prompt.setPlainText(self.store.value(f"{mode.key}/prompt", ""))
        self.steps.setValue(int(self.store.value(f"{mode.key}/steps", mode.steps)))

    # ---------- generating ----------
    def _settings(self):
        if self.new_seed.isChecked():
            self.seed.setText(str(modes.random_seed()))
        try:
            seed = int(self.seed.text().strip())
        except ValueError:
            raise ValueError("The seed has to be a whole number.")
        if not 0 <= seed <= modes.MAX_SEED:
            raise ValueError("That seed is out of range.")
        image = self.drop.path if self.mode.image != "none" else ""
        if image and not Path(image).is_file():
            raise ValueError("The input image no longer exists. Choose it again.")
        settings = modes.Settings(
            prompt=self.prompt.toPlainText(), seed=seed, steps=self.steps.value(),
            image=image, negative=self.negative.toPlainText(),
            seconds=self.seconds.value(), cfg=self.cfg.value(),
            improve=self.improve.isChecked())
        size = self.size_box.currentData() if self.mode.sizes else None
        if size == "match":
            if image:
                picture = read_image(image)
                size = modes.fit_size(picture.width(), picture.height())
            else:
                size = modes.VIDEO_SIZES[0][1:]
        if size:
            settings.width, settings.height = size
        return settings, image

    CHAT_BUSY = ("The chatbot is still writing a reply. Wait for it to finish, or press "
                 "Stop on the Chat page, then press Generate again.")

    def _shortcut_generate(self):
        # Ctrl+Enter belongs to the Create page only.
        if self.pages.currentIndex() == 0:
            self.generate()

    def generate(self):
        if self.job:
            return
        if self.chat_busy:
            QMessageBox.information(self, "AI Studio", self.CHAT_BUSY)
            return
        try:
            settings, image = self._settings()
            problem = modes.check(self.mode, settings)
            if problem:
                raise ValueError(problem)
        except ValueError as e:
            QMessageBox.information(self, "AI Studio", str(e))
            return
        if self.mode.model3d and gpu_programs_running():
            answer = QMessageBox.question(
                self, "Image to 3D",
                "Blender is open. Image to 3D needs nearly all of the graphics card's memory, "
                "so if Blender is rendering or using the card, the 3D job will probably run "
                "out of memory partway.\n\nStart anyway?")
            if answer != QMessageBox.Yes:
                return
        self._remember_mode()
        self._start_job(self.mode.key, settings, image, from_phone=False)

    def generate_from_phone(self, request):
        """Start a job sent by the phone page. Returns an error message, or ""."""
        if self.job:
            return "Your PC is already making something. Wait for it to finish."
        if self.chat_busy:
            return self.CHAT_BUSY
        mode = modes.MODES_BY_KEY[request["mode"]]
        image = ""
        if request["image"]:
            image = str(phone.save_upload(request["image"], PHONE_UPLOADS))
        key = mode.key
        settings = modes.Settings(
            prompt=request["prompt"], seed=modes.random_seed(),
            steps=int(self.store.value(f"{key}/steps", mode.steps)), image=image,
            negative=self.negative.toPlainText(), seconds=request["seconds"],
            cfg=self.cfg.value(), improve=request["improve"])
        size = request["size"]
        if size == "match":
            if image:
                picture = read_image(image)
                size = modes.fit_size(picture.width(), picture.height())
            else:
                size = modes.VIDEO_SIZES[0][1:]
        if size:
            settings.width, settings.height = size
        problem = modes.check(mode, settings)
        if problem:
            return problem
        self._start_job(key, settings, image, from_phone=True)
        return ""

    def _start_job(self, mode_key, settings, image, from_phone):
        self.phone_state = {"state": "running", "stage": "Sending to ComfyUI", "value": 0,
                            "max": 0, "error": "", "result": "", "kind": "",
                            "from_phone": from_phone}
        self.job = Job(self.url_edit.text(), mode_key, settings, image, self)
        self.job.from_phone = from_phone
        self.job.progress.connect(self._show_progress)
        self.job.succeeded.connect(self._succeeded)
        self.job.failed.connect(self._failed)
        self.job.stopped.connect(self._stopped)
        self.job.finished.connect(self._finished)
        self.generate_button.setEnabled(False)
        # Leave the GPU and CPU to ComfyUI while it works: pause the live background
        # and take the chat model out of the graphics card's memory.
        self.background.hold("generating", True)
        self.chat_page.set_generating(True)
        self.cancel_button.setEnabled(True)
        self.cancel_button.show()
        self.progress.setRange(0, 0)
        self.progress.show()
        self.stage_text = "Sending to ComfyUI"
        self.clock.start()
        self._update_status()
        self.job.start()

    def cancel(self):
        if self.job:
            self.job.cancel()
            self.cancel_button.setEnabled(False)
            self.stage_text = "Cancelling"
            self._update_status()

    def _show_progress(self, node, value, maximum):
        self.stage_text = STAGES.get(node, "Working")
        if node == "KSampler" and maximum > 0:
            self.progress.setRange(0, maximum)
            self.progress.setValue(value)
            self.stage_text += f" (step {value} of {maximum})"
            self.phone_state.update(value=value, max=maximum)
        else:
            self.progress.setRange(0, 0)
            self.phone_state.update(value=0, max=0)
        self.phone_state["stage"] = self.stage_text
        self._update_status()

    def _update_status(self):
        # Once the job has reported its end ("Done in ...", "Cancelled"), leave that text.
        if self.job and self.phone_state["state"] == "running":
            minutes, seconds = divmod(self.clock.elapsed() // 1000, 60)
            source = "From your phone: " if getattr(self.job, "from_phone", False) else ""
            self.status.setText(f"{source}{self.stage_text}  |  {minutes}:{seconds:02d}")

    def _end_text(self, text):
        self.progress.hide()
        self.status.setText(text)

    def _succeeded(self, paths):
        took = self.clock.elapsed() // 1000
        # Text to 3D returns a picture and a model: add the model last, so it is first
        # in Recent and the one shown (and the one the phone gets).
        paths = sorted(paths, key=lambda p: Path(p).suffix.lower() in MODEL_TYPES)
        for path in paths:
            self._add_to_gallery(Path(path), at_start=True)
        minutes, seconds = divmod(took, 60)
        self._end_text(f"Done in {minutes} min {seconds} s" if minutes else f"Done in {took} seconds")
        self.gallery.setCurrentRow(0)
        if paths:
            first = Path(paths[-1])
            self.phone_state.update(
                state="done", result=first.name,
                kind={"video": "video", "3D model": "model"}.get(self._kind(first), "image"))

    def _failed(self, message):
        self.phone_state.update(state="failed", error=message)
        if self.job and self.job.from_phone:
            # Nobody may be at the PC; the phone shows the message instead.
            self._end_text("A job from the phone failed: " + message.splitlines()[0])
            return
        self._end_text("Something went wrong")
        if not self.close_when_done:
            QMessageBox.warning(self, "Generation failed", message)

    def _stopped(self):
        self.phone_state.update(state="cancelled")
        self._end_text("Cancelled")

    def _finished(self):
        if self.phone_state["state"] == "running":
            self.phone_state["state"] = "idle"
        self.job.deleteLater()
        self.job = None
        self.generate_button.setEnabled(not self.chat_busy)
        self.background.hold("generating", False)
        self.chat_page.set_generating(False)
        self.cancel_button.hide()
        if self.close_when_done:
            self.close()

    # ---------- connection ----------
    def _check_connection(self):
        if not self.ping.isRunning() and not self.job:
            self.ping.url = self.url_edit.text()
            self.ping.start()

    def _show_connection(self, ok):
        self.connection.setToolTip("")
        if ok:
            self.comfy_starting = False
            self.connected = True
            self.connection.setText("\u25cf  Connected")
        elif self.comfy_starting and not self.launcher.exited():
            # AI Studio started ComfyUI and it is still loading.
            self.connected = None
            self.connection.setText("\u25cf  Starting ComfyUI...")
        elif self.launcher.pid and self.launcher.exited():
            self.connected = False
            self.connection.setText("\u25cf  ComfyUI stopped: see comfyui.log")
            self.connection.setToolTip(self.launcher.last_lines())
        else:
            self.connected = False
            self.connection.setText("\u25cf  Not reachable: start ComfyUI first")
        self._style_connection()

    # ---------- starting ComfyUI with the app ----------
    def _start_comfy(self):
        """Start ComfyUI hidden in the background, unless it is running already."""
        self.comfy_starting = False
        if self.store.value("comfy/autostart", "true") != "true":
            return
        host = urllib.parse.urlparse(self.url_edit.text()).hostname or "127.0.0.1"
        if host not in ("127.0.0.1", "localhost", "::1"):
            return  # ComfyUI on another computer: not ours to start
        self.comfy_starting = True
        self._comfy_task = Task(lambda: self.launcher.start(self.url_edit.text()), self)
        self._comfy_task.succeeded.connect(self._comfy_started)
        self._comfy_task.failed.connect(self._comfy_failed)
        self._comfy_task.start()

    def _comfy_started(self, what):
        self.comfy_starting = what in ("started", "adopted")
        self._check_connection()

    def _comfy_failed(self, message):
        self.comfy_starting = False
        self.connected = False
        self.connection.setText("\u25cf  ComfyUI could not start")
        self.connection.setToolTip(message)
        self._style_connection()

    def _style_connection(self):
        color = {None: theme.MUTED, True: theme.GOOD, False: theme.BAD}[self.connected]
        self.connection.setStyleSheet(theme.pill(color))

    # ---------- theme ----------
    def _change_theme(self, name):
        theme.apply(QApplication.instance(), name)
        self.store.setValue("theme", name)
        # The badge has its own style sheet, made from the old colours.
        self._style_connection()
        self.background.set_video(theme.video(name))
        self.model_view.restyle()

    def changeEvent(self, event):
        # No point playing the background while nobody can see it.
        if event.type() == QEvent.WindowStateChange:
            self.background.hold("minimised", self.isMinimized())
        super().changeEvent(event)

    # ---------- results ----------
    def _load_gallery(self):
        if not RESULTS.is_dir():
            return
        files = [p for p in RESULTS.iterdir()
                 if p.suffix.lower() in IMAGE_TYPES | VIDEO_TYPES | MODEL_TYPES]
        for path in sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)[:60]:
            self._add_to_gallery(path)

    def _add_to_gallery(self, path, at_start=False):
        if path.suffix.lower() in VIDEO_TYPES:
            item = QListWidgetItem(self.style().standardIcon(QStyle.SP_MediaPlay), "video")
        elif path.suffix.lower() in MODEL_TYPES:
            item = QListWidgetItem(model_icon(), "3D model")
        else:
            picture = QPixmap.fromImage(read_image(path, 192))
            icon = QIcon(picture)
            icon.addPixmap(picture, QIcon.Selected)
            item = QListWidgetItem(icon, "")
        item.setData(Qt.UserRole, str(path))
        item.setToolTip(path.name)
        if at_start:
            self.gallery.insertItem(0, item)
        else:
            self.gallery.addItem(item)

    # ---------- deleting results ----------
    def _setup_delete_badge(self):
        """A small x that appears over the result under the mouse in Recent."""
        self.gallery.setMouseTracking(True)
        self.delete_badge = QPushButton("✕", self.gallery.viewport())
        self.delete_badge.setObjectName("deleteBadge")
        self.delete_badge.setCursor(Qt.PointingHandCursor)
        self.delete_badge.setToolTip("Delete from this PC")
        self.delete_badge.setFixedSize(24, 24)
        self.delete_badge.hide()
        self.delete_badge.clicked.connect(self._delete_hovered)
        self.hovered_item = None
        self.gallery.viewport().installEventFilter(self)
        self.delete_badge.installEventFilter(self)
        self.gallery.horizontalScrollBar().valueChanged.connect(self._hide_badge)
        QShortcut(QKeySequence.Delete, self.gallery).activated.connect(
            lambda: self._confirm_delete(self.gallery.selectedItems()))

    def eventFilter(self, watched, event):
        if watched is self.gallery.viewport():
            if event.type() == QEvent.MouseMove:
                self._place_badge(self.gallery.itemAt(event.position().toPoint()))
            elif event.type() == QEvent.Leave and not self.delete_badge.underMouse():
                self._hide_badge()
        elif watched is self.delete_badge and event.type() == QEvent.Leave:
            if not self.gallery.viewport().rect().contains(
                    self.gallery.viewport().mapFromGlobal(QCursor.pos())):
                self._hide_badge()
        return super().eventFilter(watched, event)

    def _place_badge(self, item):
        if item is None:
            if not self.delete_badge.underMouse():
                self._hide_badge()
            return
        self.hovered_item = item
        rect = self.gallery.visualItemRect(item)
        self.delete_badge.move(rect.right() - self.delete_badge.width() - 2, rect.top() + 4)
        self.delete_badge.show()
        self.delete_badge.raise_()

    def _hide_badge(self, *_):
        self.delete_badge.hide()
        self.hovered_item = None

    def _delete_hovered(self):
        item = self.hovered_item
        self._hide_badge()
        self._confirm_delete(item)

    def _select_mode(self, on):
        """In select mode every click ticks or unticks a result."""
        self.gallery.setSelectionMode(QListView.MultiSelection if on
                                      else QListView.ExtendedSelection)
        self.select_button.setText("Done" if on else "Select")
        if not on:
            current = self.gallery.currentItem()
            self.gallery.clearSelection()
            if current:
                current.setSelected(True)
        self._update_selection_buttons()

    def _update_selection_buttons(self):
        count = len(self.gallery.selectedItems())
        picking = self.select_button.isChecked()
        self.select_all_button.setVisible(picking)
        self.delete_selected_button.setVisible(picking or count > 1)
        self.delete_selected_button.setEnabled(count > 0)
        self.delete_selected_button.setText(f"Delete ({count})" if count else "Delete")

    @staticmethod
    def _kind(path):
        suffix = Path(path).suffix.lower()
        if suffix in VIDEO_TYPES:
            return "video"
        return "3D model" if suffix in MODEL_TYPES else "image"

    def _confirm_delete(self, items):
        """Ask once, then permanently delete one result or several."""
        if items is None:
            return
        items = [items] if isinstance(items, QListWidgetItem) else [i for i in items if i]
        if not items:
            return
        paths = [Path(i.data(Qt.UserRole)) for i in items]
        kinds = [self._kind(p) for p in paths]
        with_original = sum(1 for p in paths if p.is_file() and results.find_original(p))
        if len(items) == 1:
            title = f"Delete {kinds[0]}"
            question = f"Are you sure you want to delete this {kinds[0]}?"
            names = paths[0].name
            where = ("AI Studio's results folder and ComfyUI's output folder"
                     if with_original else "AI Studio's results folder")
            detail = f"It will be removed from {where}. "
        else:
            parts = [f"{n} {word}{'s' if n != 1 else ''}"
                     for word in ("image", "video", "3D model")
                     for n in [kinds.count(word)] if n]
            title = f"Delete {len(items)} items"
            question = f"Are you sure you want to delete these {' and '.join(parts)}?"
            shown = [p.name for p in paths[:5]]
            if len(paths) > 5:
                shown.append(f"...and {len(paths) - 5} more")
            names = "\n".join(shown)
            detail = ("They will be removed from AI Studio's results folder"
                      + (" and ComfyUI's output folder. " if with_original else ". "))
        box = QMessageBox(QMessageBox.Warning, title, question, parent=self)
        box.setInformativeText(f"{names}\n\n{detail}They do not go to the Recycle Bin, so "
                               "this cannot be undone." if len(items) > 1 else
                               f"{names}\n\n{detail}It does not go to the Recycle Bin, so "
                               "this cannot be undone.")
        delete = box.addButton("Delete" if len(items) == 1 else f"Delete {len(items)}",
                               QMessageBox.DestructiveRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.Cancel)
        box.exec()
        if box.clickedButton() is not delete:
            return
        # Release the file first: Windows will not delete a video that is playing.
        showing = Path(self.current_file) if self.current_file else None
        if showing in paths:
            self.player.stop()
            self.player.setSource(QUrl())
            self.image_view.reset()
            self.model_view.reset()
        failed = []
        for item, path in zip(items, paths):
            try:
                if path.exists():
                    results.delete_result(path)
            except OSError as e:
                failed.append(f"{path.name}: {e}")
                continue
            self.gallery.takeItem(self.gallery.row(item))
        if showing in paths:
            self.current_file = ""
            self._select(self.gallery.currentItem())
        done = len(items) - len(failed)
        if failed:
            QMessageBox.warning(self, "Delete", "These could not be deleted (they may be open "
                                "in another program):\n\n" + "\n".join(failed))
        if len(items) == 1:
            self.status.setText(f"Deleted the {kinds[0]}" if done else "Nothing was deleted")
        else:
            self.status.setText(f"Deleted {done} of {len(items)} items" if failed
                                else f"Deleted {done} items")
        if self.select_button.isChecked() and self.gallery.count() == 0:
            self.select_button.setChecked(False)
        self._update_selection_buttons()

    def _select(self, item, _previous=None):
        self.player.stop()
        self.player.setSource(QUrl())
        self.current_file = item.data(Qt.UserRole) if item else ""
        if not self.current_file or not Path(self.current_file).is_file():
            self.current_file = ""
            self.viewer.setCurrentWidget(self.empty)
        elif Path(self.current_file).suffix.lower() in VIDEO_TYPES:
            self.viewer.setCurrentWidget(self.video_page)
            self.player.setSource(QUrl.fromLocalFile(self.current_file))
            self.player.play()
        elif Path(self.current_file).suffix.lower() in MODEL_TYPES:
            self.model_view.show_file(self.current_file)
            self.viewer.setCurrentWidget(self.model_view)
        else:
            self.image_view.show_file(self.current_file)
            self.viewer.setCurrentWidget(self.image_view)
        self._update_actions()

    def _update_actions(self):
        has_file = bool(self.current_file)
        self.open_button.setEnabled(has_file)
        self.use_button.setEnabled(
            has_file and Path(self.current_file).suffix.lower() in IMAGE_TYPES)

    def _toggle_play(self):
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def _video_error(self, *_):
        self.status.setText("The video could not be played here. Press 'Open file'.")

    def _use_as_input(self):
        if not self.current_file:
            return
        self.drop.set_path(self.current_file)
        if self.mode.image == "none":
            # Image creation modes take no input, so move to editing.
            self.mode_box.setCurrentIndex(self.mode_box.findData("flux3"))

    def _open(self, path):
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _open_folder(self):
        RESULTS.mkdir(exist_ok=True)
        self._open(str(RESULTS))

    # ---------- closing ----------
    def closeEvent(self, event):
        if self.job:
            if not self.close_when_done:
                answer = QMessageBox.question(
                    self, "AI Studio", "A generation is still running. Cancel it and close?")
                if answer != QMessageBox.Yes:
                    event.ignore()
                    return
                # The job may have ended while the question was open.
                if self.job:
                    self.close_when_done = True
                    self.cancel()
            if self.job:
                event.ignore()
                return
        self._remember_mode()
        self.store.setValue("mode", self.mode.key)
        self.store.setValue("url", self.url_edit.text())
        self.store.setValue("negative", self.negative.toPlainText())
        self.store.setValue("improve", "true" if self.improve.isChecked() else "false")
        self.store.setValue(
            "advanced", "true" if self.advanced_button.isChecked() else "false")
        self.player.stop()
        self.background.set_video(None)
        self.chat_page.shutdown()
        self.phone.stop(remember=False)
        # Stop ComfyUI only if AI Studio started it and it is not in the middle of a
        # job (one from the phone, say). A busy one is left to finish; the next AI
        # Studio adopts it.
        if not launcher_busy(self.url_edit.text()):
            self.launcher.stop()
        self.ping_timer.stop()
        self.ping.wait(6000)
        super().closeEvent(event)
