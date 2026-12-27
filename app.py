"""Start AI Studio."""
import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOG = ROOT / "error.log"
sys.path.insert(0, str(ROOT))


def record(text):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(text + "\n")
    except OSError:
        pass


def alert(text):
    """Show an error even when Qt itself is what failed."""
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "AI Studio", 0x10)
    elif sys.stderr:
        print(text, file=sys.stderr)


def main():
    try:
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication, QMessageBox
        from studio import theme
        if "--classic" in sys.argv:
            from studio.ui import MainWindow
        else:
            # Imported before QApplication exists, as Qt WebEngine requires.
            from studio.window import MainWindow

        app = QApplication(sys.argv)

        # Only one AI Studio at a time: a second copy would also control ComfyUI,
        # and closing it would stop ComfyUI under the first. Show the open one instead.
        from PySide6.QtNetwork import QLocalServer, QLocalSocket
        name = "AIStudio-" + os.environ.get("USERNAME", "user")
        other = QLocalSocket()
        other.connectToServer(name)
        if other.waitForConnected(500):
            other.write(b"show")
            other.flush()
            other.waitForBytesWritten(1000)
            return 0
        QLocalServer.removeServer(name)  # left over if AI Studio crashed
        server = QLocalServer()
        server.listen(name)

        theme.apply(app, QSettings("AIStudio", "Studio").value("theme", theme.DEFAULT))

        def on_error(kind, value, tb):
            record("".join(traceback.format_exception(kind, value, tb)))
            QMessageBox.critical(None, "AI Studio", f"{kind.__name__}: {value}\n\n"
                                 f"Details were saved to {LOG}")

        sys.excepthook = on_error
        window = MainWindow()
        window.show()

        def bring_to_front():
            server.nextPendingConnection()
            if window.isMinimized():
                window.showNormal()
            window.raise_()
            window.activateWindow()

        server.newConnection.connect(bring_to_front)
        return app.exec()
    except Exception as e:
        record(traceback.format_exc())
        alert(f"AI Studio could not start:\n{e}\n\nDetails were saved to {LOG}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
