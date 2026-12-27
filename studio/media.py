"""Small copies of results for the window: thumbnails, and videos it can play.

The window's browser engine has no H.264, so MP4s are converted once to WebM
(VP9) with PyAV from ComfyUI's own Python. Copies live in .cache/ and are deleted
with their result. Run as a script (by ComfyUI's Python): media.py SOURCE TARGET JPG
"""
import subprocess
import sys
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
CACHE = APP / ".cache"


def convert(source, target, still):
    """Runs inside ComfyUI's Python, which has PyAV."""
    import av
    part = str(target) + ".part"
    with av.open(source) as src, av.open(part, "w", format="webm") as dst:
        video = src.streams.video[0]
        video.thread_type = "AUTO"
        out = dst.add_stream("libvpx-vp9", rate=video.average_rate or 24)
        scale = min(1, 1920 / max(video.width, video.height))
        out.width = int(video.width * scale) // 2 * 2
        out.height = int(video.height * scale) // 2 * 2
        out.pix_fmt = "yuv420p"
        out.options = {"crf": "30", "b": "0", "deadline": "realtime", "cpu-used": "6",
                       "row-mt": "1", "threads": "8"}
        for i, frame in enumerate(src.decode(video)):
            if i == 0 and still:
                frame.to_image().convert("RGB").save(still, "JPEG", quality=88)
            frame = frame.reformat(out.width, out.height, "yuv420p")
            frame.pict_type = 0
            for packet in out.encode(frame):
                dst.mux(packet)
        for packet in out.encode():
            dst.mux(packet)
    Path(part).replace(target)


def cached(result):
    """(thumbnail, playable video) paths for a result; either may not exist yet."""
    name = Path(result).name
    return CACHE / (name + ".jpg"), CACHE / (name + ".webm")


def forget(result):
    for path in cached(result):
        path.unlink(missing_ok=True)


def to_webm(source, target, still, python):
    """Convert a video with ComfyUI's Python. Raises RuntimeError if it cannot."""
    if not python:
        raise RuntimeError("ComfyUI's Python was not found, so this video cannot be shown here.")
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(
        [str(python), str(Path(__file__).resolve()), str(source), str(target), str(still or "")],
        capture_output=True, text=True, errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if done.returncode or not Path(target).is_file():
        raise RuntimeError("This video could not be prepared.\n" + done.stderr.strip()[-300:])
    return Path(target)


if __name__ == "__main__":
    convert(*sys.argv[1:4])
