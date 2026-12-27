"""Exercise the workflow builder and client against a stand-in ComfyUI server."""
import base64, hashlib, json, struct, sys, tempfile, threading, time, unittest, uuid
import os, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from studio import modes
from studio.comfy import ComfyClient, ComfyError, Cancelled

STATE = {}

def frame(payload, opcode=1, fin=True):
    head = bytes([(0x80 if fin else 0) | opcode]); n = len(payload)
    if n < 126: head += bytes([n])
    elif n < 65536: head += bytes([126]) + struct.pack(">H", n)
    else: head += bytes([127]) + struct.pack(">Q", n)
    return head + payload

class Fake(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def reply(self, body, code=200, kind="application/json"):
        if not isinstance(body, bytes): body = json.dumps(body).encode()
        self.send_response(code); self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/ws":
            if STATE.get("no_ws"): return self.reply({}, 404)
            cid = parse_qs(u.query)["clientId"][0]
            accept = base64.b64encode(hashlib.sha1((self.headers["Sec-WebSocket-Key"]+"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
            self.send_response(101); self.send_header("Upgrade","websocket"); self.send_header("Connection","Upgrade")
            self.send_header("Sec-WebSocket-Accept", accept); self.end_headers(); self.wfile.flush()
            STATE.setdefault("sockets", {})[cid] = self.wfile
            self.wfile.write(frame(json.dumps({"type":"status","data":{"sid":cid}}).encode()))
            self.connection.settimeout(0.1)
            while not STATE.get("closed"):
                try:
                    if not self.connection.recv(1024): break
                except OSError: pass
            self.close_connection = True; return
        if u.path == "/system_stats": return self.reply({})
        if u.path.startswith("/history/"):
            pid = u.path.rsplit("/",1)[1]
            return self.reply({pid: STATE["history"][pid]} if pid in STATE["history"] else {})
        if u.path == "/view":
            STATE["view"] = parse_qs(u.query, keep_blank_values=True)
            return self.reply(b"FILEBYTES"*30000, kind="video/mp4")
        self.reply({}, 404)
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/upload/image":
            STATE["upload"] = (self.headers["Content-Type"], body)
            name = body.split(b'filename="')[1].split(b'"')[0].decode()
            return self.reply({"name": name, "subfolder": "", "type": "input"})
        data = json.loads(body)
        if self.path == "/prompt":
            if STATE["scenario"] == "reject":
                return self.reply({"error":{"message":"Prompt outputs failed validation","details":""},
                    "node_errors":{"1":{"class_type":"UNETLoader","errors":[{"message":"Value not in list","details":"unet_name: 'x'"}]}}}, 400)
            pid = str(uuid.uuid4()); STATE["graph"] = data["prompt"]
            threading.Thread(target=work, args=(data["client_id"], pid), daemon=True).start()
            return self.reply({"prompt_id": pid, "number": 1, "node_errors": {}})
        STATE.setdefault("posts", []).append((self.path, data)); self.reply(b"")

def work(cid, pid):
    time.sleep(0.1); sc = STATE["scenario"]; ws = STATE.get("sockets", {}).get(cid)
    def send(kind, **d):
        if not ws: return
        raw = frame(json.dumps({"type":kind,"data":d}).encode())
        for i in range(0, len(raw), 7):  # split across packets
            ws.write(raw[i:i+7]); ws.flush()
    sampler = next(k for k,v in STATE["graph"].items() if v["class_type"]=="KSampler")
    if ws:
        ws.write(frame(b"\x00"*100000, opcode=2)); ws.write(frame(b"hi", opcode=9))
        text = json.dumps({"type":"progress","data":{"prompt_id":"someone-else","node":sampler,"value":9,"max":9}}).encode()
        ws.write(frame(text[:10], 1, False)); ws.write(frame(text[10:], 0, True))
    send("executing", node=sampler, prompt_id=pid)
    for i in (1,2,3): send("progress", node=sampler, value=i, max=3, prompt_id=pid)
    if sc == "hang": return
    if sc == "drop": ws.write(frame(b"", 8)); time.sleep(0.5)
    if sc == "error":
        STATE["history"][pid] = {"outputs":{}, "status":{"status_str":"error","messages":[["execution_error",{"node_type":"KSampler","exception_message":"CUDA out of memory","exception_type":"torch.OutOfMemoryError"}]]}}
    else:
        STATE["history"][pid] = {"status":{"status_str":"success"}, "outputs":{
            "58":{"images":[{"filename":"ComfyUI_00003_.mp4","subfolder":"video","type":"output"}],"animated":[True]},
            "x":{"images":[{"filename":"temp.png","subfolder":"","type":"temp"}]}}}
    send("executing", node=None, prompt_id=pid)

def settings(**kw):
    d = dict(prompt="a red car", seed=5, steps=3); d.update(kw); return modes.Settings(**d)

class Builder(unittest.TestCase):
    def check_links(self, g):
        for node in g.values():
            for v in node["inputs"].values():
                if isinstance(v, list) and len(v)==2 and isinstance(v[0], str): self.assertIn(v[0], g)
    def test_every_mode_applies_settings(self):
        for m in modes.MODES:
            if m.model3d: continue  # several samplers and no prompt: see test_trellis
            for improve in (True, False):
                for image in (["", "in.png"] if m.image!="required" else ["in.png"]):
                    g = modes.build(m.key, settings(image=image, improve=improve, width=768, height=1344, seed=123, steps=7))
                    self.check_links(g)
                    k = [n for n in g.values() if n["class_type"]=="KSampler"]
                    self.assertEqual(len(k),1); self.assertEqual((k[0]["inputs"]["seed"],k[0]["inputs"]["steps"]),(123,7))
                    text = json.dumps(g); self.assertIn("a red car", text); self.assertNotIn("sports car", text)
                    if image and m.image!="none": self.assertIn("in.png", text)
                    self.assertEqual(sum(n["class_type"].startswith("Save") and n["class_type"]!="CreateVideo" for n in g.values()),1)
    def test_flux3(self):
        on = modes.build("flux3", settings(image="a.png"))
        self.assertEqual(on["47"]["inputs"]["prompt"], "In <ref_image_0>, a red car")
        self.assertEqual(on["4"]["inputs"]["text"], ["47",0])
        off = modes.build("flux3", settings(image="a.png", improve=False, prompt="In <ref_image_0>, go"))
        self.assertEqual(off["4"]["inputs"]["text"], "In <ref_image_0>, go")
        self.assertFalse({"46","47","48","50"} & set(off))
    def test_trellis(self):
        with self.assertRaises(ValueError): modes.build("trellis", settings(prompt=""))  # needs a picture
        g = modes.build("trellis", settings(prompt="", image="cat.png", seed=10))   # but no prompt
        self.check_links(g)
        self.assertEqual(g["122"]["inputs"]["image"], "cat.png")
        seeds = [n["inputs"]["seed"] for n in g.values() if n["class_type"] == "KSampler"]
        self.assertEqual(sorted(seeds), [10, 11, 12, 13])
        self.assertEqual([n["class_type"] for n in g.values() if n["class_type"].startswith("Save")], ["SaveGLB"])
        self.assertEqual(g["94"]["inputs"]["target_resolution"], 1024)  # 1536 runs out of memory on 12 GB
        # The colour bake must not use the raw mesh (60M+ faces on some seeds overflows 12 GB).
        self.assertEqual(g["147"]["inputs"]["reference_mesh"], ["241", 0])
        self.assertEqual(g["288"]["inputs"]["value"], 2048)
        text = json.dumps(g)
        for missing in ("pixal3d", "moge", "Save3DAdvanced", "ComfySwitchNode"): self.assertNotIn(missing, text)
        for name in ("trellis_2_int8_convrot", "trellis_2_shape_vae_bf16", "trellis_2_texture_vae_bf16",
                     "dino_v3_L_naf_fp32", "birefnet"): self.assertIn(name, text)
    def test_text_to_3d(self):
        g = modes.build("text3d", settings(prompt="a toy robot.", seed=5))
        self.check_links(g)
        saves = sorted(n["class_type"] for n in g.values() if n["class_type"].startswith("Save"))
        self.assertEqual(saves, ["SaveGLB", "SaveImage"])                    # picture and model kept
        self.assertNotIn("3d:122", g)                                          # no file loading step
        self.assertEqual(g["3d:192"]["inputs"]["image"], g["pic:9"]["inputs"]["images"])  # picture feeds 3D
        self.assertIn("a toy robot. A single object", g["pic:57:27"]["inputs"]["text"])
        self.assertEqual(g["pic:57:3"]["inputs"]["seed"], 5)
        self.assertEqual(sorted(n["inputs"]["seed"] for k, n in g.items()
                                if k.startswith("3d:") and n["class_type"] == "KSampler"), [6, 7, 8, 9])
        r = modes.build("text3d", settings(prompt="make it red", image="chair.png"))  # with a reference
        self.check_links(r)
        self.assertEqual(r["pic:11"]["inputs"]["image"], "chair.png")
        self.assertIn("In <ref_image_0>, make it red. Show it as one whole object", r["pic:4"]["inputs"]["text"])
        self.assertEqual(r["pic:7"]["inputs"]["steps"], modes.MODES_BY_KEY["flux3"].steps)
        with self.assertRaises(ValueError): modes.build("text3d", settings(prompt=" "))
    def test_wan(self):
        t = modes.build("wan", settings(seconds=3, width=704, height=1280, negative="blur"))
        self.assertEqual((t["55"]["inputs"]["length"], t["55"]["inputs"]["width"]), (73,704))
        self.assertNotIn("start_image", t["55"]["inputs"]); self.assertEqual(t["7"]["inputs"]["text"],"blur")
        i = modes.build("wan", settings(image="a.png"))
        self.assertEqual(i["55"]["inputs"]["start_image"], ["studio_start",0])
        for s in range(1,6): self.assertEqual((modes.frames_for(s)-1)%4, 0)
    def test_missing(self):
        with self.assertRaises(ValueError): modes.build("flux3", settings())  # needs an image
        with self.assertRaises(ValueError): modes.build("zimage", settings(prompt="  "))
    def test_mode_list(self):
        # Kontext and Schnell were removed with their model files on 2026-11-30.
        self.assertEqual([m.key for m in modes.MODES], ["flux3", "zimage", "trellis", "text3d", "wan"])
        for m in modes.MODES: self.assertTrue((modes.WORKFLOW_DIR / f"{m.workflow}.json").is_file())
        # Every workflow file is used, and nothing else is there (Text to 3D reuses TRELLIS.2's).
        self.assertEqual({p.stem for p in modes.WORKFLOW_DIR.glob("*.json")},
                         {m.workflow for m in modes.MODES})
    def test_fit(self):
        for w,h in [(1,1),(1920,1080),(1080,1920),(5000,100),(100,5000),(1360,752)]:
            a,b = modes.fit_size(w,h); self.assertEqual((a%32,b%32),(0,0)); self.assertLess(a*b, 1280*704*1.1)
        self.assertEqual(modes.fit_size(1280,704),(1280,704))

class Client(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1",0), Fake); cls.server.daemon_threads=True
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.client = ComfyClient(f"127.0.0.1:{cls.server.server_port}")
    @classmethod
    def tearDownClass(cls): STATE["closed"]=True; cls.server.shutdown()
    def setUp(self): STATE.update(history={}, posts=[], sockets={}, scenario="ok", no_ws=False)
    def go(self, scenario="ok", **kw):
        STATE["scenario"]=scenario; seen=[]
        files = self.client.run(modes.build("wan", settings()), lambda *a: seen.append(a), **kw)
        return files, seen
    def test_success_progress_download(self):
        t=time.time(); files, seen = self.go(poll_seconds=30); self.assertLess(time.time()-t, 5)
        self.assertEqual([f["filename"] for f in files], ["ComfyUI_00003_.mp4"])
        self.assertEqual(seen[-1], ("KSampler",3,3)); self.assertNotIn(("KSampler",9,9), seen)
        with tempfile.TemporaryDirectory() as d:
            a = self.client.download(files[0], d); b = self.client.download(files[0], d)
            self.assertNotEqual(a,b); self.assertEqual(a.read_bytes(), b"FILEBYTES"*30000)
        self.assertEqual(STATE["view"]["subfolder"], ["video"])
    def test_without_websocket(self):
        STATE["no_ws"]=True; files,_ = self.go(poll_seconds=0.2); self.assertTrue(files)
    def test_websocket_drops(self):
        files,_ = self.go("drop", poll_seconds=0.2); self.assertTrue(files)
    def test_error(self):
        with self.assertRaisesRegex(ComfyError, "ran out of memory"): self.go("error")
    def test_rejected(self):
        with self.assertRaisesRegex(ComfyError, "UNETLoader: Value not in list"): self.go("reject")
    def test_cancel(self):
        start=time.time()
        with self.assertRaises(Cancelled): self.go("hang", cancelled=lambda: time.time()-start>0.6)
        self.assertEqual([p for p,_ in STATE["posts"]], ["/queue","/interrupt"])
        self.assertEqual(STATE["posts"][0][1]["delete"][0], STATE["posts"][1][1]["prompt_id"])
    def test_upload(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"my photo é.PNG"; p.write_bytes(b"\x89PNG\r\n123")
            name = self.client.upload_image(p)
        self.assertRegex(name, r"^studio_[0-9a-f]{16}\.png$")
        from email.parser import BytesParser; from email.policy import default
        msg = BytesParser(policy=default).parsebytes(b"Content-Type: "+STATE["upload"][0].encode()+b"\r\n\r\n"+STATE["upload"][1])
        parts = {x.get_param("name", header="content-disposition"): x.get_payload(decode=True) for x in msg.iter_parts()}
        self.assertEqual(parts, {"image": b"\x89PNG\r\n123", "type": b"input"})
        with self.assertRaises(ComfyError): self.client.upload_image("a.gif")
    def test_not_running(self):
        with self.assertRaisesRegex(ComfyError, "Is it running"):
            ComfyClient("http://127.0.0.1:1").run(modes.build("zimage", settings()))
    def test_bad_address(self):
        for bad in ("https://x", "http://127.0.0.1:abc"):
            with self.assertRaises(ComfyError): ComfyClient(bad)

class Themes(unittest.TestCase):
    def test_every_theme_builds(self):
        import re
        from studio import theme
        for name, row in theme.THEMES.items():
            with self.subTest(name):
                self.assertEqual(len(row), 7)
                for color in row: self.assertRegex(color, r"^#[0-9a-f]{6}$")
                sheet = theme.style_sheet(name)
                self.assertNotRegex(sheet, r"\{[A-Z_]+\}")  # every colour filled in
                for path in re.findall(r"url\(([^)]+)\)", sheet): self.assertTrue(Path(path).is_file())
                self.assertEqual(theme.colors(name)["LIGHT"], "light" in name)
                self.assertEqual(name in theme.VIDEOS, "(live)" in name)
                if name in theme.VIDEOS: self.assertIn("rgba(", sheet)  # cards let the video through
    def test_switching_keeps_settings(self):
        # Applying a live theme once must not break the next one.
        from PySide6.QtWidgets import QApplication
        from studio import theme
        app = QApplication.instance() or QApplication([])
        for name in list(theme.THEMES) * 2: theme.apply(app, name)
        self.assertEqual(theme.NAME, name)
        self.assertIsInstance(theme.PANEL_OPACITY, float)
    def test_live_themes_need_their_video(self):
        from unittest import mock
        from studio import theme
        with mock.patch.object(theme, "VIDEO_FOLDER", Path(tempfile.mkdtemp())):
            self.assertEqual([n for n in theme.available() if n in theme.VIDEOS], [])
            self.assertIsNone(theme.video("Deep Ocean (live)"))
            (theme.VIDEO_FOLDER / "1080p").mkdir()
            small = theme.VIDEO_FOLDER / "1080p" / theme.VIDEOS["Deep Ocean (live)"]
            small.write_bytes(b""); (theme.VIDEO_FOLDER / small.name).write_bytes(b"")
            self.assertEqual(theme.video("Deep Ocean (live)"), small)  # the small copy wins

class DeletingResults(unittest.TestCase):
    def setUp(self):
        from studio import results
        self.r = results
        base = Path(tempfile.mkdtemp())
        self.res, self.out = base / "results", base / "output"
        (self.out / "video").mkdir(parents=True); self.res.mkdir()
    def make(self, where, name, data):
        p = where / name; p.write_bytes(data); return p
    def test_recorded_original_is_deleted_too(self):
        orig = self.make(self.out / "video", "wan_00001_.mp4", b"video bytes")
        copy = self.make(self.res, "20261130-120000_wan_00001_.mp4", b"video bytes")
        self.r.record_source(copy, {"filename": "wan_00001_.mp4", "subfolder": "video"}, self.res)
        self.assertEqual(self.r.find_original(copy, self.res, self.out), orig.resolve())
        gone = self.r.delete_result(copy, self.res, self.out)
        self.assertEqual(len(gone), 2); self.assertFalse(copy.exists() or orig.exists())
        self.assertNotIn(copy.name, json.loads((self.res / self.r.SOURCES).read_text()))
    def test_unrecorded_copy_found_by_contents_only(self):
        # Same name but different picture: must never be deleted.
        other = self.make(self.out, "z-image-turbo_00003_.png", b"a different picture")
        real = self.make(self.out, "z-image-turbo_00004_.png", b"the picture!!")
        copy = self.make(self.res, "20261130-195625_z-image-turbo_00003_.png", b"the picture!!")
        self.assertEqual(self.r.find_original(copy, self.res, self.out), real)
        self.r.delete_result(copy, self.res, self.out)
        self.assertTrue(other.exists()); self.assertFalse(real.exists() or copy.exists())
    def test_no_original_or_no_comfy_folder(self):
        keep = self.make(self.out, "x_00001_.png", b"1234")
        copy = self.make(self.res, "20261130-120000_x_00001_.png", b"5678")
        self.assertIsNone(self.r.find_original(copy, self.res, self.out))
        self.assertEqual(self.r.delete_result(copy, self.res, self.out), [copy])
        self.assertTrue(keep.exists())
        lone = self.make(self.res, "20261130-120000_y.png", b"y")
        self.assertEqual(self.r.delete_result(lone, self.res, self.out / "missing"), [lone])
    def test_recorded_path_cannot_leave_output_folder(self):
        outside = self.make(self.res.parent, "secret.png", b"same")
        copy = self.make(self.res, "20261130-120000_secret.png", b"same")
        self.r.record_source(copy, {"filename": "../secret.png"}, self.res)
        self.assertIsNone(self.r.find_original(copy, self.res, self.out))
        self.r.delete_result(copy, self.res, self.out); self.assertTrue(outside.exists())

class NewWindow(unittest.TestCase):
    def test_only_results_can_be_named(self):
        from unittest import mock
        from studio import results, window
        folder = Path(tempfile.mkdtemp()) / "results"; folder.mkdir()
        (folder / "a.png").write_bytes(b"x"); (folder / ".sources.json").write_text("{}"); (folder / "b.txt").write_text("")
        (folder.parent / "secret.png").write_bytes(b"s")
        with mock.patch.object(results, "RESULTS", folder):
            self.assertEqual(window.result_path("a.png"), folder / "a.png")
            for bad in ("../secret.png", "..\\secret.png", str(folder.parent / "secret.png"), ".sources.json", "b.txt", "", "gone.png"):
                with self.assertRaises(ValueError): window.result_path(bad)
    def test_one_3d_mode_picks_the_right_engine(self):
        from studio import window
        self.assertEqual(window.mode_for("3d", " ").key, "trellis")       # just a photo
        self.assertEqual(window.mode_for("3d", "a robot").key, "text3d")
        self.assertEqual(window.mode_for("wan", "x").key, "wan")
        with self.assertRaises(ValueError): window.mode_for("kontext", "x")
    def test_every_action_exists_and_page_only_uses_listed_ones(self):
        import re
        from studio import window
        for name in window.ACTIONS: self.assertTrue(hasattr(window.MainWindow, "do_" + name), name)
        script = (window.PAGE.parent / "app.js").read_text(encoding="utf-8")
        self.assertEqual(set(re.findall(r'\bcall\("(\w+)"', script)) - window.ACTIONS, set())
    def test_deleting_removes_the_small_copies_too(self):
        from unittest import mock
        from studio import media
        with mock.patch.object(media, "CACHE", Path(tempfile.mkdtemp())):
            thumb, webm = media.cached("a.mp4"); thumb.write_bytes(b"t"); webm.write_bytes(b"w")
            media.forget("a.mp4"); media.forget("a.mp4")
            self.assertFalse(thumb.exists() or webm.exists())
    def test_chat_ids_stay_in_the_chats_folder(self):
        from unittest import mock
        from studio import chat, web_chat
        folder = Path(tempfile.mkdtemp()) / "chats"; folder.mkdir()
        (folder / "a.json").write_text("{}"); (folder.parent / "x.json").write_text("{}")
        with mock.patch.object(chat, "CHATS", folder):
            self.assertEqual(web_chat.ChatCore._path("a.json"), folder / "a.json")
            for bad in ("../x.json", "a", "gone.json", ""):
                with self.assertRaises(ValueError): web_chat.ChatCore._path(bad)
    def test_chat_text_cannot_add_html(self):
        from PySide6.QtWidgets import QApplication
        from PySide6.QtQml import QJSEngine
        from studio import window
        app = QApplication.instance() or QApplication([])
        js = QJSEngine(); js.evaluate((window.PAGE.parent / "markdown.js").read_text(encoding="utf-8"))
        def md(text):
            out = js.evaluate(f"markdown({json.dumps(text)})"); self.assertFalse(out.isError(), out.toString()); return out.toString()
        self.assertEqual(md("**hi** `a<b`"), "<p><strong>hi</strong> <code>a&lt;b</code></p>")
        self.assertIn("<li>two</li>", md("1. one\n2. two")); self.assertIn("<td>2</td>", md("|a|b|\n|-|-|\n|1|2|"))
        for evil in ("<img src=x onerror=alert(1)>", "[x](javascript:alert(1))", '[x](https://a"onmouseover="x)', "```\n<script>\n```", "# <b>x"):
            for tag in ("<img", "<script", "<b>", 'href="javascript', '" onmouseover', '"onmouseover'): self.assertNotIn(tag, md(evil))

class FakeStudio:
    """Stands in for the window behind the phone server."""
    def __init__(self): self.sent, self.cancelled = [], 0
    def modes(self): return [{"key": "zimage"}]
    def generate(self, body):
        from studio import phone
        try: request = phone.parse_request(body, modes.MODES)
        except ValueError as e: return str(e)
        self.sent.append(request); return ""
    def cancel(self): self.cancelled += 1
    def status(self): return {"state": "idle"}
    def result_file(self, name): return None
    def colors(self): return {"ACCENT": "#7c6cff", "LIVE": False}

class PhoneAccessTests(unittest.TestCase):
    def setUp(self):
        from studio import phone
        self.p = phone
        self.app = FakeStudio()
        self.saved = []
        self.access = phone.Access("4321", on_tokens=self.saved.append)
        self.server = phone.PhoneServer(self.app, self.access, port=0, host="127.0.0.1")
        self.server.start()
        self.base = f"http://127.0.0.1:{self.server.port}"
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    def tearDown(self): self.server.stop()
    def call(self, path, body=None, cookie="", header=True):
        headers = {"Content-Type": "application/json"}
        if header: headers["X-Studio"] = "1"
        if cookie: headers["Cookie"] = cookie
        data = json.dumps(body).encode() if body is not None else None
        try:
            with self.opener.open(urllib.request.Request(self.base + path, data, headers), timeout=5) as r:
                return r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers
    def login(self):
        code, _, headers = self.call("/api/login", {"pin": "4321"})
        self.assertEqual(code, 200)
        return headers["Set-Cookie"].split(";")[0]
    def test_page_and_pin(self):
        code, page, _ = self.call("/")
        self.assertEqual(code, 200); self.assertIn(b"--accent:#7c6cff;", page)
        self.assertEqual(self.call("/api/state")[0], 401)            # no PIN yet
        self.assertEqual(self.call("/api/login", {"pin": "0000"})[0], 401)
        cookie = self.login()
        self.assertIn("HttpOnly", self.call("/api/login", {"pin": "4321"})[2]["Set-Cookie"])
        code, body, _ = self.call("/api/state", cookie=cookie)
        self.assertEqual((code, json.loads(body)["modes"]), (200, [{"key": "zimage"}]))
        self.assertEqual(len(self.saved[-1]), 2)                      # remembered phones saved
        self.access.forget_all()
        self.assertEqual(self.call("/api/state", cookie=cookie)[0], 401)
    def test_lockout_after_wrong_pins(self):
        for _ in range(self.p.MAX_TRIES): self.call("/api/login", {"pin": "1111"})
        code, body, _ = self.call("/api/login", {"pin": "4321"})       # even the right one waits
        self.assertEqual(code, 429); self.assertIn(b"Try again", body)
    def test_generate_and_cancel(self):
        cookie = self.login()
        self.assertEqual(self.call("/api/generate", {"mode": "zimage", "prompt": "x", "size": 0}, cookie, header=False)[0], 403)
        code, _, _ = self.call("/api/generate", {"mode": "zimage", "prompt": " a cat ", "size": 1}, cookie)
        self.assertEqual(code, 200)
        self.assertEqual((self.app.sent[0]["prompt"], self.app.sent[0]["size"]), ("a cat", (1344, 768)))
        code, body, _ = self.call("/api/generate", {"mode": "flux3", "prompt": "hat"}, cookie)
        self.assertEqual(code, 400); self.assertIn(b"photo", body)   # FLUX 3 needs a photo
        self.call("/api/cancel", {}, cookie); self.assertEqual(self.app.cancelled, 1)
        self.assertEqual(self.call("/api/file?name=x.png", cookie=cookie)[0], 404)
    def test_requests_are_checked(self):
        p = self.p
        png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 20).decode()
        r = p.parse_request({"mode": "flux3", "prompt": "hat", "image": "data:image/png;base64," + png}, modes.MODES)
        self.assertTrue(r["image"].startswith(b"\x89PNG"))
        self.assertEqual(p.parse_request({"mode": "wan", "prompt": "go", "size": "match", "seconds": 9}, modes.MODES)["seconds"], 5)
        self.assertIsNone(p.parse_request({"mode": "zimage", "prompt": "a", "size": 0, "image": png}, modes.MODES)["image"])
        self.assertEqual(p.parse_request({"mode": "trellis", "image": png}, modes.MODES)["mode"], "trellis")  # no prompt needed
        for bad in ({"mode": "nope", "prompt": "a"}, {"mode": "zimage", "prompt": "  "},
                    {"mode": "zimage", "prompt": "a", "size": 99}, {"mode": "zimage", "prompt": "a", "size": "match"},
                    {"mode": "flux3", "prompt": "a", "image": base64.b64encode(b"GIF89a....").decode()}):
            with self.assertRaises(ValueError): p.parse_request(bad, modes.MODES)
    def test_only_home_network(self):
        for ok in ("127.0.0.1", "192.168.1.20", "10.0.0.5", "172.16.3.4", "::1", "fe80::1", "::ffff:192.168.1.2"):
            self.assertTrue(self.p.allowed_client(ok), ok)
        for bad in ("8.8.8.8", "1.2.3.4", "2001:4860:4860::8888", "not an ip"):
            self.assertFalse(self.p.allowed_client(bad), bad)
    def test_result_files_only_from_results(self):
        from unittest import mock
        from studio import phone_ui, results
        folder = Path(tempfile.mkdtemp()); (folder / "a.png").write_bytes(b"x"); (folder / ".sources.json").write_text("{}")
        (folder.parent / "secret.png").write_bytes(b"s")
        with mock.patch.object(results, "RESULTS", folder):
            api = phone_ui.PhoneApi(None, None)
            self.assertEqual(api.result_file("a.png"), folder / "a.png")
            for bad in ("../secret.png", ".sources.json", "", "missing.png", "..\\secret.png"):
                self.assertIsNone(api.result_file(bad), bad)

FAKE_COMFY = '''
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        body = json.dumps({"system": {}}).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
print("fake ComfyUI ready", flush=True)
HTTPServer(("127.0.0.1", int(open("port.txt").read())), H).serve_forever()
'''

class StartingComfy(unittest.TestCase):
    def setUp(self):
        from studio import launcher
        import socket
        self.l = launcher
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / "main.py").write_text(FAKE_COMFY)
        s = socket.socket(); s.bind(("127.0.0.1", 0)); self.port = s.getsockname()[1]; s.close()
        (self.dir / "port.txt").write_text(str(self.port))
        self.url = f"http://127.0.0.1:{self.port}"
    def make(self):
        return self.l.Launcher(self.dir, self.dir / "comfyui.log", self.dir / "pid.json", python=sys.executable)
    def wait_up(self):
        for _ in range(100):
            if self.l.reachable(self.url, 0.3): return True
            time.sleep(0.1)
        return False
    def test_start_log_and_stop(self):
        a = self.make()
        self.assertEqual(a.start(self.url), "started")
        self.assertTrue(self.wait_up()); self.assertFalse(a.exited())
        self.assertIn("fake ComfyUI ready", (self.dir / "comfyui.log").read_text())
        b = self.make()                                   # a second AI Studio (after a crash)
        self.assertEqual(b.start(self.url), "adopted")    # uses it instead of starting another
        self.assertTrue(a.stop()); time.sleep(0.5)
        self.assertFalse(self.l.reachable(self.url, 0.5)); self.assertFalse((self.dir / "pid.json").exists())
    def test_leaves_a_hand_started_comfy_alone(self):
        import subprocess
        mine = subprocess.Popen([sys.executable, "main.py"], cwd=self.dir, stdout=subprocess.DEVNULL)
        try:
            self.assertTrue(self.wait_up())
            a = self.make()
            self.assertEqual(a.start(self.url), "running")
            self.assertFalse(a.stop())                    # not ours: not stopped
            self.assertTrue(self.l.reachable(self.url, 1))
        finally:
            mine.kill(); mine.wait()
    def test_ended_comfy_is_not_adopted(self):
        a = self.make()
        self.assertEqual(a.start(self.url), "started"); self.assertTrue(self.wait_up())
        self.l._kill_tree(a.pid); a.process.wait(10)   # it ends while `a` still holds its handle
        b = self.make()
        self.assertIsNone(b._remembered_pid())         # so a new AI Studio starts a fresh one
        self.assertEqual(b.start(self.url), "started"); self.assertTrue(self.wait_up())
        b.stop()
    def test_stop_keeps_a_newer_record(self):
        a = self.make()
        self.assertEqual(a.start(self.url), "started"); self.assertTrue(self.wait_up())
        self.l._kill_tree(a.pid); a.process.wait(10)
        b = self.make(); self.assertEqual(b.start(self.url), "started"); self.assertTrue(self.wait_up())
        a.stop()                                       # the old one closing late...
        self.assertTrue((self.dir / "pid.json").exists())  # ...leaves b's record alone
        self.assertEqual(self.make()._remembered_pid(), b.pid)
        b.stop(); self.assertFalse((self.dir / "pid.json").exists())
    def test_reused_pid_is_never_stopped(self):
        # A saved pid whose start time does not match is some other program now.
        (self.dir / "pid.json").write_text(json.dumps({"pid": os.getpid(), "created": 12345}))
        a = self.make()
        self.assertIsNone(a._remembered_pid())
        self.assertFalse(a.stop())
    def test_missing_comfy(self):
        a = self.l.Launcher(self.dir / "nowhere", self.dir / "log", self.dir / "pid")
        self.assertIn("not found", a.problem())
        with self.assertRaises(RuntimeError): a.start(self.url)

CHAT = {}

class FakeOllama(BaseHTTPRequestHandler):
    """Stands in for Ollama (and for ComfyUI's /queue and /free)."""
    def log_message(self, *a): pass
    def reply(self, body, code=200):
        data = json.dumps(body).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        if self.path == "/api/tags": self.reply({"models": [{"name": "qwen3.5:9b"}, {"name": "gemma4:12b"}]})
        elif self.path == "/api/ps": self.reply({"models": [{"name": m} for m in CHAT["loaded"]]})
        elif self.path == "/queue": self.reply({"queue_running": CHAT["comfy_busy"], "queue_pending": []})
        else: self.reply({"error": "not found"}, 404)
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
        CHAT["posts"].append((self.path, body))
        if self.path == "/free": self.reply({}); return
        if body.get("keep_alive") == 0:
            CHAT["loaded"].discard(body["model"]); self.reply({"done": True, "done_reason": "unload"}); return
        if CHAT["scenario"] == "missing":
            self.reply({"error": f"model '{body['model']}' not found"}, 404); return
        self.send_response(200); self.send_header("Content-Type", "application/x-ndjson"); self.end_headers()
        lines = [{"message": {"role": "assistant", "content": w}, "done": False} for w in ("Hello", " there", "!")]
        if CHAT["scenario"] == "error": lines.insert(1, {"error": "out of memory"})
        lines.append({"message": {"role": "assistant", "content": ""}, "done": True, "done_reason": "stop"})
        for line in lines:
            self.wfile.write(json.dumps(line).encode() + b"\n"); self.wfile.flush()
            time.sleep(0.05)

class Chatbot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama); cls.server.daemon_threads = True
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}"
    @classmethod
    def tearDownClass(cls): cls.server.shutdown()
    def setUp(self): CHAT.update(loaded={"qwen3.5:9b"}, posts=[], scenario="ok", comfy_busy=[])
    def client(self):
        from studio import chat
        return chat, chat.OllamaClient(self.url)
    def test_models_and_streaming(self):
        chat, c = self.client()
        self.assertEqual(c.models(), ["gemma4:12b", "qwen3.5:9b"])
        pieces = []
        full = c.chat("qwen3.5:9b", [{"role": "user", "content": "hi"}], pieces.append, think=True)
        self.assertEqual((full, pieces), ("Hello there!", ["Hello", " there", "!"]))
        path, sent = CHAT["posts"][-1]
        self.assertEqual((path, sent["stream"], sent["think"]), ("/api/chat", True, True))
    def test_stop_and_errors(self):
        chat, c = self.client()
        got = []
        with self.assertRaises(chat.Stopped):
            c.chat("qwen3.5:9b", [], got.append, stopped=lambda: bool(got))
        CHAT["scenario"] = "error"
        with self.assertRaisesRegex(chat.ChatError, "out of memory"): c.chat("qwen3.5:9b", [], lambda t: None)
        CHAT["scenario"] = "missing"
        with self.assertRaisesRegex(chat.ChatError, "not found"): c.chat("nope", [], lambda t: None)
        with self.assertRaisesRegex(chat.ChatError, "not running"):
            chat.OllamaClient("http://127.0.0.1:1").models()
    def test_unload(self):
        chat, c = self.client()
        self.assertEqual(c.loaded(), {"qwen3.5:9b"})
        c.unload("qwen3.5:9b")
        self.assertEqual(c.loaded(), set())
        self.assertEqual(CHAT["posts"][-1][1]["keep_alive"], 0)
    def test_free_comfy_only_when_idle(self):
        chat, _ = self.client()
        self.assertTrue(chat.free_comfy_memory(self.url))
        self.assertEqual(CHAT["posts"][-1], ("/free", {"unload_models": True, "free_memory": True}))
        CHAT["posts"].clear(); CHAT["comfy_busy"] = [["job"]]
        self.assertFalse(chat.free_comfy_memory(self.url)); self.assertEqual(CHAT["posts"], [])
        self.assertFalse(chat.free_comfy_memory("http://127.0.0.1:1"))  # never raises
    def test_saved_chats(self):
        chat, _ = self.client()
        folder = Path(tempfile.mkdtemp())
        image = folder / "cat.png"; image.write_bytes(b"\x89PNG fake")
        a = chat.Chat(model="qwen3.5:9b")
        a.add("user", "one two three four five six seven eight nine", [image]); a.add("assistant", "ok")
        a.save(folder)
        self.assertEqual(a.title, "one two three four five six seven eight...")
        sent = a.for_ollama()
        self.assertEqual(sent[0]["role"], "system")
        self.assertEqual(base64.b64decode(sent[1]["images"][0]), image.read_bytes())
        chat.Chat().save(folder)  # an empty chat is not saved
        (folder / "broken.json").write_text("{not json")
        time.sleep(0.05); b = chat.Chat(); b.add("user", "newer"); b.save(folder)
        found = chat.saved_chats(folder)
        self.assertEqual([c.title for c in found], ["newer", a.title])  # newest first, broken skipped
        self.assertEqual(found[1].messages, a.messages)
        found[0].delete(); self.assertEqual(len(chat.saved_chats(folder)), 1)

unittest.main(verbosity=1)
