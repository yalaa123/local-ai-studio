"""A 3D model viewer for results from Image to 3D: drag to spin, scroll to zoom."""
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtQuickWidgets import QQuickWidget

from . import theme

QML = Path(__file__).with_name("model_view.qml")



class ModelView(QQuickWidget):
    def __init__(self, see_through=False):
        super().__init__()
        self.see_through = see_through
        if see_through:
            # Blend with the page underneath.
            self.setAttribute(Qt.WA_AlwaysStackOnTop)
            self.setAttribute(Qt.WA_TranslucentBackground)
            self.setClearColor(Qt.transparent)
        self.setResizeMode(QQuickWidget.SizeRootObjectToView)
        self.setMinimumSize(200, 150)
        self.setSource(QUrl.fromLocalFile(str(QML)))
        if self.status() == QQuickWidget.Error:
            raise RuntimeError("; ".join(e.toString() for e in self.errors()))
        self.root = self.rootObject()
        self.restyle()

    def restyle(self):
        c = theme.colors(theme.NAME)
        self.root.setProperty("background", QColor(Qt.transparent) if self.see_through
                              else QColor(c["FIELD"]))
        self.root.setProperty("hintColor", QColor(c["MUTED"]))

    def show_file(self, path):
        self.restyle()
        self.root.setProperty("modelUrl", QUrl.fromLocalFile(str(path)))

    def reset(self):
        self.root.setProperty("modelUrl", QUrl())


def model_icon(size=192):
    """The thumbnail for a 3D model in Recent."""
    c = theme.colors(theme.NAME)
    picture = QPixmap(size, size)
    picture.fill(QColor(c["FIELD"]))
    painter = QPainter(picture)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QColor(c["ACCENT"]))
    font = QFont("Segoe UI", int(size * 0.22))
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(picture.rect(), Qt.AlignCenter, "3D")
    painter.end()
    return QIcon(picture)
