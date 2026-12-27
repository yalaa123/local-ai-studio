"""Finding and deleting results everywhere they are kept on this PC.

Each result exists twice: the copy in AI Studio's results folder, and the
original ComfyUI saved in its own output folder. Deleting removes both. The
original is only deleted after checking it is byte-for-byte the same file, so
a different picture that happens to share a name is never touched.
Standard library only (no Qt).
"""
import hashlib
import json
import re
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
RESULTS = APP / "results"
COMFY_OUTPUT = APP.parent / "ComfyUI" / "output"
SOURCES = ".sources.json"  # in RESULTS: copy name -> original path relative to COMFY_OUTPUT
STAMP = re.compile(r"^\d{8}-\d{6}_(.+?)(?:_\d+)?$")  # "20261130-195625_name" or "..._name_2"


def _digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _same(a, b):
    try:
        return a.stat().st_size == b.stat().st_size and _digest(a) == _digest(b)
    except OSError:
        return False


def _load_sources(results):
    try:
        return json.loads((results / SOURCES).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_sources(results, sources):
    target = results / SOURCES
    temp = target.with_suffix(".tmp")
    temp.write_text(json.dumps(sources, indent=1), encoding="utf-8")
    temp.replace(target)


def record_source(copy, info, results=None):
    """Remember which ComfyUI file a downloaded copy came from."""
    relative = "/".join(p for p in (info.get("subfolder", ""), info["filename"]) if p)
    results = Path(results or RESULTS)
    sources = _load_sources(results)
    sources[Path(copy).name] = relative.replace("\\", "/")
    _save_sources(results, sources)


def find_original(copy, results=None, output=None):
    """ComfyUI's original of this copy, or None. Always checks the contents match."""
    copy, output = Path(copy), Path(output or COMFY_OUTPUT)
    results = Path(results or RESULTS)
    if not output.is_dir() or not copy.is_file():
        return None
    known = _load_sources(results).get(copy.name)
    if known:
        candidate = (output / known).resolve()
        # Never follow a recorded path out of ComfyUI's output folder.
        if output.resolve() in candidate.parents and _same(copy, candidate):
            return candidate
    # Older copies have no record: look for a file with the same name, then any
    # file of the same size, and keep the first one whose contents are identical.
    match = STAMP.match(copy.stem)
    name = (match.group(1) if match else copy.stem) + copy.suffix
    size = copy.stat().st_size
    same_size = [p for p in output.rglob("*" + copy.suffix)
                 if p.is_file() and p.stat().st_size == size]
    same_size.sort(key=lambda p: p.name != name)  # same name first
    for candidate in same_size:
        if _same(copy, candidate):
            return candidate
    return None


def delete_result(copy, results=None, output=None):
    """Permanently delete a result and its ComfyUI original. Returns the paths deleted.

    Raises OSError if the copy itself cannot be deleted (for example, it is open
    in another program); nothing is deleted in that case.
    """
    copy, results = Path(copy), Path(results or RESULTS)
    original = find_original(copy, results, output)
    copy.unlink()
    deleted = [copy]
    if original:
        try:
            original.unlink()
            deleted.append(original)
        except OSError:
            pass  # the copy is gone; the original can be removed by hand
    sources = _load_sources(results)
    if sources.pop(copy.name, None) is not None:
        _save_sources(results, sources)
    return deleted
