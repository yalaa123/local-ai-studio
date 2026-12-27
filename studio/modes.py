"""Turns the settings from the window into a ComfyUI API workflow.

The files in workflows/ are the graphs saved inside this PC's own ComfyUI
outputs. Nothing here depends on the GUI toolkit.
"""
import json
import math
import random
from dataclasses import dataclass, replace
from pathlib import Path

WORKFLOW_DIR = Path(__file__).parent / "workflows"
FPS = 24
MAX_SEED = 2**63 - 1

IMAGE_SIZES = [
    ("Square  1024 x 1024", 1024, 1024),
    ("Landscape  1344 x 768", 1344, 768),
    ("Portrait  768 x 1344", 768, 1344),
    ("Photo  1216 x 832", 1216, 832),
    ("Tall photo  832 x 1216", 832, 1216),
]
VIDEO_SIZES = [
    ("Landscape  1280 x 704", 1280, 704),
    ("Portrait  704 x 1280", 704, 1280),
]

DEFAULT_NEGATIVE = (
    "morphing, warping, distortion, flickering, blurry, deformed, "
    "extra limbs, text, watermark, low quality"
)


@dataclass(frozen=True)
class Mode:
    key: str
    title: str
    workflow: str
    hint: str
    steps: int
    image: str = "none"  # "none", "optional" or "required"
    sizes: tuple = ()
    video: bool = False
    improve: bool = False
    prompt: bool = True   # False: the mode works from the picture alone
    tunable: bool = True  # False: steps and CFG are fixed by the workflow
    model3d: bool = False  # the result is a 3D model (.glb)


MODES = [
    Mode("flux3", "Edit image: FLUX 3 Klein", "flux3_edit",
         "Say what to change, and what should stay the same.",
         16, image="required", improve=True),
    Mode("zimage", "Create image: Z-Image Turbo", "zimage",
         "Describe the picture in full sentences.",
         8, sizes=tuple(IMAGE_SIZES)),
    Mode("trellis", "Image to 3D: TRELLIS.2", "trellis2",
         "Turns one picture into a textured 3D model (.glb). Works best with one object on "
         "a plain background. Takes 3 to 7 minutes and nearly all of the graphics card.",
         12, image="required", prompt=False, tunable=False, model3d=True),
    Mode("text3d", "Text to 3D: picture + TRELLIS.2", "trellis2",
         "Describe one object. Z-Image draws it, then TRELLIS.2 turns the picture into a 3D "
         "model. Add a reference picture to have FLUX 3 change that instead. Takes 3 to 7 minutes.",
         8, image="optional", tunable=False, model3d=True),
    Mode("wan", "Video: Wan 2.2 5B", "wan_video",
         "Describe one subject, one simple movement and the camera. "
         "Add a starting image to animate it.",
         30, image="optional", sizes=tuple(VIDEO_SIZES), video=True),
]
MODES_BY_KEY = {m.key: m for m in MODES}


@dataclass
class Settings:
    prompt: str
    seed: int
    steps: int
    image: str = ""  # name returned by ComfyUI after upload
    negative: str = DEFAULT_NEGATIVE
    width: int = 1024
    height: int = 1024
    seconds: int = 5
    cfg: float = 5.0  # video only
    improve: bool = True  # FLUX 3 only


def random_seed():
    return random.randint(0, 2**50)


def frames_for(seconds):
    """Wan needs 4n+1 frames; whole seconds at 24 fps always satisfy that."""
    return int(seconds) * FPS + 1


def fit_size(width, height, area=1280 * 704, multiple=32):
    """Video size with the same shape as a picture and about the usual pixel count."""
    if width <= 0 or height <= 0:
        raise ValueError("The picture has no size.")
    ratio = min(max(width / height, 0.4), 2.5)
    w = round(math.sqrt(area * ratio) / multiple) * multiple
    h = round(math.sqrt(area / ratio) / multiple) * multiple
    return max(w, multiple), max(h, multiple)


def load_template(name):
    with open(WORKFLOW_DIR / f"{name}.json", encoding="utf-8") as f:
        return json.load(f)


def check(mode, s):
    """Return a message describing what is missing, or an empty string."""
    if mode.prompt and not s.prompt.strip():
        return "Type a prompt first."
    if mode.image == "required" and not s.image:
        return "Add the image you want to edit first."
    return ""


def build(mode_key, s):
    mode = MODES_BY_KEY[mode_key]
    problem = check(mode, s)
    if problem:
        raise ValueError(problem)
    g = load_template(mode.workflow)
    prompt = s.prompt.strip()
    seed = int(s.seed)
    steps = int(s.steps)

    if mode_key == "flux3":
        if "<ref_image_0>" not in prompt:
            prompt = "In <ref_image_0>, " + prompt
        g["11"]["inputs"]["image"] = s.image
        g["7"]["inputs"].update(seed=seed, steps=steps)
        if s.improve:
            g["47"]["inputs"]["prompt"] = prompt
        else:
            g["4"]["inputs"]["text"] = prompt
            for node in ("46", "47", "48", "50"):
                del g[node]

    elif mode_key == "zimage":
        g["57:27"]["inputs"]["text"] = prompt
        g["57:13"]["inputs"].update(width=s.width, height=s.height, batch_size=1)
        g["57:3"]["inputs"].update(seed=seed, steps=steps)

    elif mode_key == "trellis":
        g["122"]["inputs"]["image"] = s.image
        # Four sampling stages (structure, shape, detail, texture); each gets its own seed.
        for offset, node in enumerate(("18", "23", "3", "12")):
            g[node]["inputs"]["seed"] = (seed + offset) % (MAX_SEED + 1)

    elif mode_key == "text3d":
        return _text_to_3d(prompt, seed, s)

    elif mode_key == "wan":
        g["6"]["inputs"]["text"] = prompt
        g["7"]["inputs"]["text"] = s.negative.strip()
        g["55"]["inputs"].update(
            width=s.width, height=s.height, length=frames_for(s.seconds))
        g["3"]["inputs"].update(seed=seed, steps=steps, cfg=float(s.cfg))
        if s.image:
            g["studio_start"] = {"class_type": "LoadImage", "inputs": {"image": s.image}}
            g["55"]["inputs"]["start_image"] = ["studio_start", 0]
        else:
            g["55"]["inputs"].pop("start_image", None)

    return g


# What makes a picture work well for TRELLIS.2: one whole object on a plain background.
SHAPE_HINT_NEW = ("A single object, centered, the whole object in view, on a plain white "
                  "background, soft studio lighting.")
SHAPE_HINT_EDIT = "Show it as one whole object, centered, on a plain white background."


def _prefixed(graph, prefix):
    """The same graph with every node id (and every link to it) renamed."""
    out = {}
    for key, node in graph.items():
        node = json.loads(json.dumps(node))
        for name, value in node["inputs"].items():
            if isinstance(value, list) and len(value) == 2 and isinstance(value[0], str):
                node["inputs"][name] = [prefix + value[0], value[1]]
        out[prefix + key] = node
    return out


def _text_to_3d(prompt, seed, s):
    """One graph: make the picture (Z-Image, or FLUX 3 from a reference), then TRELLIS.2."""
    said = prompt.rstrip(" .")
    if s.image:
        picture = build("flux3", replace(s, prompt=f"{said}. {SHAPE_HINT_EDIT}", improve=False,
                                         steps=MODES_BY_KEY["flux3"].steps))
    else:
        picture = build("zimage", replace(s, prompt=f"{said}. {SHAPE_HINT_NEW}",
                                          width=1024, height=1024,
                                          steps=MODES_BY_KEY["zimage"].steps))
    shape = build("trellis", replace(s, image="unused.png",
                                     seed=(seed + 1) % (MAX_SEED + 1)))
    g = _prefixed(picture, "pic:")
    g.update(_prefixed(shape, "3d:"))
    # Feed the decoded picture straight into TRELLIS.2 instead of loading a file.
    save = next(k for k, n in g.items() if k.startswith("pic:") and n["class_type"] == "SaveImage")
    g[save]["inputs"]["filename_prefix"] = "text_to_3d"
    decoded = g[save]["inputs"]["images"]
    del g["3d:122"]
    for node in g.values():
        for name, value in node["inputs"].items():
            if value == ["3d:122", 0]:
                node["inputs"][name] = list(decoded)
    return g
