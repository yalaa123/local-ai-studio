"""Starting ComfyUI in the background with AI Studio, and stopping it again.

ComfyUI runs with no window; what it prints goes to comfyui.log next to
app.py. If ComfyUI is already running (started by hand), it is left alone and
not stopped when AI Studio closes. Standard library only (no Qt).
"""
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
COMFY = APP.parent / "ComfyUI"
LOG = APP / "comfyui.log"
STATE = APP / ".comfyui_pid"  # the process AI Studio started, so a later run can stop it
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW


def reachable(url, timeout=2):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        opener.open(url.rstrip("/") + "/system_stats", timeout=timeout).read()
        return True
    except (OSError, ValueError):
        return False


def busy(url, timeout=3):
    """True if ComfyUI is running or has queued a job (from any program)."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url.rstrip("/") + "/queue", timeout=timeout) as r:
            queue = json.loads(r.read())
        return bool(queue.get("queue_running") or queue.get("queue_pending"))
    except (OSError, ValueError):
        return False


def _alive(pid):
    if not pid:
        return False
    if sys.platform == "win32":
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))  # query only
        if not handle:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def _created(pid):
    """When the process started (an opaque number), or None. With the pid it names one
    process for sure: Windows reuses pids, so a pid alone could be another program."""
    if not pid:
        return None
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return None
        times = [wintypes.FILETIME() for _ in range(4)]
        ok = ctypes.windll.kernel32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times])
        ctypes.windll.kernel32.CloseHandle(handle)
        if not ok:
            return None
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    try:
        return int(Path(f"/proc/{int(pid)}/stat").read_text().split()[21])
    except (OSError, ValueError, IndexError):
        return None


def _kill_tree(pid):
    """End a process and everything it started (the venv launcher starts the real Python)."""
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(int(pid)), "/T", "/F"],
                       capture_output=True, creationflags=NO_WINDOW)
    else:
        try:
            os.killpg(os.getpgid(int(pid)), 15)
        except OSError:
            pass


class Launcher:
    def __init__(self, comfy=COMFY, log=LOG, state=STATE, args=(), python=None):
        self.comfy, self.log, self.state = Path(comfy), Path(log), Path(state)
        self._python = Path(python) if python else None
        self.args = list(args)
        self.process = None
        self.pid = None  # set when AI Studio owns the running ComfyUI

    @property
    def python(self):
        if self._python:
            return self._python
        for name in ("venv/Scripts/python.exe", "venv/bin/python", ".venv/Scripts/python.exe"):
            path = self.comfy / name
            if path.is_file():
                return path
        return None

    def problem(self):
        """Why ComfyUI cannot be started from here, or ""."""
        if not (self.comfy / "main.py").is_file():
            return f"ComfyUI was not found in {self.comfy}."
        if not self.python:
            return f"ComfyUI's own Python was not found in {self.comfy / 'venv'}."
        return ""

    def _remembered_pid(self):
        """The ComfyUI an earlier AI Studio started, if that exact process still runs."""
        try:
            saved = json.loads(self.state.read_text())
            pid, created = int(saved["pid"]), saved["created"]
        except (OSError, ValueError, KeyError, TypeError):
            return None
        # Same start time AND still running: Windows keeps an ended process's details
        # while any program still holds a handle to it (an open AI Studio does).
        if created is not None and _created(pid) == created and _alive(pid):
            return pid
        return None

    def start(self, url):
        """Start ComfyUI unless it is already running. Returns what happened:
        "running" (someone else's), "adopted" (ours from an earlier run), "started"."""
        old = self._remembered_pid()
        if old:
            # AI Studio started it last time and did not get to stop it (it may
            # still be loading): use it rather than start a second copy.
            self.pid = old
            return "adopted"
        if reachable(url):
            return "running"
        problem = self.problem()
        if problem:
            raise RuntimeError(problem)
        self.log.parent.mkdir(parents=True, exist_ok=True)
        log = open(self.log, "w", encoding="utf-8", errors="replace")
        log.write(f"AI Studio started ComfyUI at {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
        log.flush()
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        self.process = subprocess.Popen(
            [str(self.python), "main.py", *self.args], cwd=str(self.comfy),
            stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            creationflags=NO_WINDOW, env=env)
        log.close()  # the child keeps its own copy of the handle
        self.pid = self.process.pid
        self.state.write_text(json.dumps({"pid": self.pid, "created": _created(self.pid)}))
        return "started"

    def exited(self):
        """True if the ComfyUI that AI Studio started has stopped by itself."""
        if self.process is not None:
            return self.process.poll() is not None
        return bool(self.pid) and not _alive(self.pid)

    def last_lines(self, count=8):
        try:
            lines = self.log.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return ""
        return "\n".join(lines[-count:])

    def stop(self, timeout=15):
        """Stop ComfyUI if AI Studio started it. Leaves a hand-started one running."""
        if not self.pid:
            return False
        try:
            if self.process is not None:
                # Only while it still runs: an ended process's number can be reused.
                if self.process.poll() is None:
                    _kill_tree(self.pid)
                try:
                    self.process.wait(timeout)
                except subprocess.TimeoutExpired:
                    self.process.kill()
            elif self._remembered_pid() == self.pid:  # still that exact process
                _kill_tree(self.pid)
        finally:
            # Remove the record only if it is still about our process: a newer
            # ComfyUI (started by a later AI Studio) must stay known, or nobody
            # stops it.
            try:
                if json.loads(self.state.read_text()).get("pid") == self.pid:
                    self.state.unlink()
            except (OSError, ValueError, AttributeError):
                pass
            self.pid = None
            self.process = None
        return True
