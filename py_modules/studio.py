"""Per-plugin capture, pairing and volatile text history. No shell commands."""
import os
import re
import secrets
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import asyncio
from aiohttp import web

import wetype_sync

RESERVE = 512 * 1024**2
MAX_SECONDS = 1800
VIDEO_NAME = re.compile(r"XClip_\d{8}_\d{6}_[a-f0-9]{6}\.(?:mp4|webm)")


def pipeline(env, fps, audio):
    def run(*args):
        return subprocess.check_output(args, env=env, timeout=4, stderr=subprocess.DEVNULL,
                                       text=True).strip()

    if not all(shutil.which(cmd, path=env["PATH"]) for cmd in ("gst-inspect-1.0", "gst-launch-1.0")):
        raise ValueError("缺少 GStreamer 工具 gst-inspect / gst-launch")
    elements = set(re.findall(r":\s+([\w-]+):", run("gst-inspect-1.0")))
    demo = fps == 10
    if demo and not os.access("/usr/bin/gamescopectl", os.X_OK):
        raise ValueError("演示录制需要 gamescopectl")
    source = {"fdsrc", "pngparse", "pngdec"} if demo else {"pipewiresrc", "videorate"}
    if source - elements:
        raise ValueError("缺少 GStreamer 组件 " + ", ".join(sorted(source - elements))
                         + ("" if demo else "，可改用侧边栏演示 10 FPS"))

    def available(names):
        return next((name for name in names if name in elements), None)

    aac = available(("avenc_aac", "fdkaacenc", "faac", "voaacenc"))
    opus = available(("opusenc", "vorbisenc"))
    if audio and not {"pulsesrc", "audioconvert"} <= elements:
        raise ValueError("缺少 pulsesrc 或 audioconvert，请关闭系统声音后重试")

    # Select a complete path, including the container's compatible audio codec.
    posts = {"vah264enc": "vapostproc", "vaapih264enc": "vaapipostproc"}
    convert = ["videoconvert", "!", "videoscale"]
    for encoder in ("vah264enc", "vaapih264enc", "x264enc", "openh264enc", "vp8enc", "vp9enc"):
        if encoder not in elements:
            continue
        post = posts.get(encoder)
        if not demo and post in elements:
            filters = [post]
        elif {"videoconvert", "videoscale"} <= elements:
            filters = convert
        else:
            continue
        webm = encoder.startswith("vp")
        if webm:
            if "webmmux" in elements and (not audio or (opus and "audioresample" in elements)):
                break
        elif {"h264parse", "mp4mux"} <= elements and (not audio or (aac and "aacparse" in elements)):
            break
    else:
        if audio:
            raise ValueError("没有匹配的音视频编码组合，请关闭系统声音后重试")
        raise ValueError("缺少可用录制组合，请检查视频转换组件及 H.264 + h264parse + mp4mux 或 VP8/VP9 + webmmux")
    cmd = ["gst-launch-1.0", "-e", "-q"]
    if demo:
        cmd += ["fdsrc", "!", "image/png,framerate=10/1", "!", "pngparse", "!", "pngdec"]
    else:
        cmd += ["pipewiresrc", "do-timestamp=true", "!", "queue", "!", "videorate",
                "drop-only=true", f"max-rate={fps}"]
    cmd += ["!", *filters]
    fmt = "I420" if webm or encoder == "openh264enc" else "NV12"
    cmd += ["!", f"video/x-raw,width=1280,height=800,format={fmt}", "!", encoder]
    if webm:
        cmd += ["deadline=1", "cpu-used=6", "threads=4", "target-bitrate=4000000",
                f"keyframe-max-dist={fps}", "!", "queue", "!", "webmmux", "name=mux"]
    else:
        if encoder == "openh264enc":
            cmd += ["bitrate=5000000", f"gop-size={fps}"]
        else:
            cmd += [f"bitrate={10000 if fps == 60 else 5000}"]
            if encoder == "x264enc":
                cmd += ["speed-preset=ultrafast", "tune=zerolatency"]
            key = "keyframe-period" if encoder == "vaapih264enc" else "key-int-max"
            cmd += [f"{key}={10 if demo else 60}"]
        cmd += ["!", "h264parse", "!", "queue", "!", "mp4mux", "name=mux", "fragment-duration=1000"]
    cmd += ["!", "filesink", "location=recording.part"]
    if audio:
        try:
            sink = run("pactl", "get-default-sink")
            monitors = run("pactl", "list", "short", "sources").split()
        except (OSError, subprocess.SubprocessError):
            raise ValueError("无法读取系统声音，请关闭声音后重试")
        if not re.fullmatch(r"[\w.:-]+", sink) or sink + ".monitor" not in monitors:
            raise ValueError("找不到系统输出监听源，请关闭声音后重试")
        cmd += ["pulsesrc", f"device={sink}.monitor", "!", "queue", "!", "audioconvert"]
        cmd += ["!", "audioresample", "!", opus] if webm else ["!", aac, "!", "aacparse"]
        cmd += ["!", "queue", "!", "mux.audio_0"]
    return cmd


def demo_frame(path, env):
    subprocess.run(["/usr/bin/gamescopectl", "screenshot", str(path), "3"], env=env,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=2)
    for _ in range(100):
        if path.exists() and path.stat().st_size <= 8 * 1024**2:
            with path.open("rb") as f:
                if os.fstat(f.fileno()).st_size >= 20:
                    f.seek(-8, 2)
                    if f.read() == b"IEND\xaeB`\x82":
                        f.seek(0)
                        return f.read()
        time.sleep(.01)
    raise OSError("未收到合成截图")


def feed_demo(proc, stop, env):
    # Keep one temporary PNG and pace the encoder by elapsed wall time.
    try:
        with proc.stdin, tempfile.TemporaryDirectory(prefix="xclip-demo-") as folder:
            path = Path(folder) / "frame.png"
            start = time.monotonic()
            written = 0
            while not stop.is_set():
                data = demo_frame(path, env)
                path.unlink()
                target = int((time.monotonic()-start)*10)+1
                if target-written > 40:
                    raise OSError("编码速度不足")
                while written < target:
                    proc.stdin.write(data)
                    written += 1
                stop.wait(max(0, start + written/10 - time.monotonic()))
    except (OSError, subprocess.SubprocessError):
        # Closing stdin sends EOS. The monitor preserves any finalized video.
        return


class Studio:
    def __init__(self, plugin):
        self.plugin = plugin
        self.lock = threading.RLock()
        self.history_lock = threading.Lock()
        self.items = []
        self.paused = False
        self.code = self.token = ""
        self.expiry = self.deadline = 0
        self.proc = None
        self.closed = False
        self.error = ""
        self.folder = Path(plugin.data_dir) / "recordings"

    def remember(self, text, source):
        if not isinstance(text, str) or not text.strip() or len(text) > 16384:
            return
        with self.history_lock:
            if self.paused:
                return
            old = next((i for i in self.items if i["text"] == text), None)
            if old:
                self.items.remove(old)
            elif len(self.items) == 30:
                victim = next((i for i in reversed(self.items) if not i["pin"]), None)
                if not victim:
                    return
                self.items.remove(victim)
            self.items.insert(0, dict(id=old["id"] if old else secrets.token_hex(8),
                                      text=text, source=source, pin=bool(old and old["pin"])))

    def history(self, action, key):
        with self.history_lock:
            if action == "clear":
                self.items.clear()
            elif action in ("pause", "resume"):
                self.paused = action == "pause"
            elif action in ("pin", "delete"):
                item = next((i for i in self.items if i["id"] == key), None)
                if item:
                    if action == "pin":
                        item["pin"] = not item["pin"]
                    else:
                        self.items.remove(item)
            return dict(paused=self.paused, items=sorted([i.copy() for i in self.items],
                                                         key=lambda i: not i["pin"]))

    def local(self, action):
        with self.lock:
            if action == "pair":
                self.code = f"{secrets.randbelow(10**8):08}"
                self.deadline = time.monotonic() + 120
                self.attempts = 5
            elif action == "revoke":
                self.token = self.code = ""
            elif action == "stop":
                self.stop()
            return dict(code=self.code if time.monotonic() < self.deadline else "",
                        paired=bool(self.token and time.monotonic() < self.expiry),
                        recording=self.proc is not None, error=self.error)

    def pair(self, code):
        with self.lock:
            if not self.code or time.monotonic() >= self.deadline or self.attempts <= 0:
                raise web.HTTPForbidden()
            self.attempts -= 1
            if not isinstance(code, str) or code != self.code:
                raise web.HTTPForbidden()
            self.code = ""
            self.token = secrets.token_urlsafe(32)
            self.expiry = time.monotonic() + 3600
            return self.token

    def check(self, request):
        if not self.token or time.monotonic() >= self.expiry or request.cookies.get("xcd") != self.token:
            raise web.HTTPUnauthorized()

    def start(self, fps, audio):
        with self.lock:
            if self.closed or self.proc or fps not in (10, 30, 60) or (fps == 10 and audio) or type(audio) is not bool:
                raise ValueError("正在录制或参数无效")
            self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            if shutil.disk_usage(self.folder).free < RESERVE:
                raise ValueError("可用空间不足 512 MB")
            env = wetype_sync.build_env(self.plugin)
            env.update(GST_VAAPI_ALL_DRIVERS="1", XDG_SESSION_TYPE="wayland")
            if fps == 10:
                env["GAMESCOPE_WAYLAND_DISPLAY"] = os.getenv("GAMESCOPE_WAYLAND_DISPLAY") or "gamescope-0"
            cmd = pipeline(env, int(fps), audio)
            self.extension = ".webm" if "webmmux" in cmd else ".mp4"
            self.work = self.folder / (time.strftime("XClip_%Y%m%d_%H%M%S_") + secrets.token_hex(3))
            self.work.mkdir(mode=0o700)
            self.part = self.work / "recording.part"
            self.error = ""
            try:
                self.proc = subprocess.Popen(cmd, cwd=self.work, env=env, start_new_session=True,
                                             stdout=subprocess.DEVNULL, stdin=subprocess.PIPE if fps == 10 else subprocess.DEVNULL)
            except OSError:
                self.work.rmdir()
                raise
            self.started = time.monotonic()
            self.demo_stop = threading.Event() if fps == 10 else None
            if self.demo_stop:
                threading.Thread(target=feed_demo, args=(self.proc, self.demo_stop, env), daemon=True).start()
            threading.Thread(target=self.monitor, args=(self.proc,), daemon=True).start()

    def monitor(self, proc):
        while True:
            time.sleep(1)
            with self.lock:
                if self.proc is not proc:
                    return
                try:
                    elapsed = time.monotonic() - self.started
                    if proc.poll() is not None:
                        self.error = ("全图层录制退出，请检查 gamescopectl 和编码器" if self.demo_stop else "录制进程退出，请检查 PipeWire 视频源和编码器")
                    elif elapsed >= MAX_SECONDS or shutil.disk_usage(self.folder).free < RESERVE:
                        self.error = "已达到时长或磁盘空间限制"
                    elif elapsed > 12 and not self.ready():
                        self.error = "未收到画面，请检查 Gamescope 捕获源"
                    else:
                        continue
                except OSError:
                    self.error = "无法访问录制目录"
                self.stop()
                return

    def ready(self):
        return self.part.is_file() and self.part.stat().st_size > 4096

    def stop(self, closing=False):
        with self.lock:
            if closing:
                self.closed = True
                self.token = self.code = ""
            proc = self.proc
            if proc is None:
                return
            if proc.poll() is None:
                if self.demo_stop:
                    self.demo_stop.set()
                else:
                    proc.send_signal(signal.SIGINT)
                try:
                    proc.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2)
            self.proc = None
            if proc.returncode == 0 and self.ready():
                self.part.replace(self.folder / (self.work.name + self.extension))
                self.work.rmdir()
            else:
                self.error = self.error or "录制未正常完成，未生成可播放文件"
                if not self.part.exists() or not self.part.stat().st_size:
                    self.part.unlink(missing_ok=True)
                    self.work.rmdir()

    def video(self, name):
        if not isinstance(name, str) or not VIDEO_NAME.fullmatch(name):
            raise web.HTTPNotFound()
        path = self.folder / name
        if path.is_symlink() or not path.is_file():
            raise web.HTTPNotFound()
        return path

    def dispatch(self, request, data):
        with self.lock:
            self.check(request)
            action = data.get("action")
            if action == "start":
                self.start(data.get("fps"), data.get("audio"))
            elif action == "stop":
                self.stop()
            elif action == "remove":
                self.video(data.get("id")).unlink()
            elif action in ("history", "pause", "resume", "pin", "clear", "delete"):
                return self.history(action, data.get("id"))
            elif action != "status":
                raise web.HTTPBadRequest()
            files = [dict(name=p.name, size=p.stat().st_size)
                     for p in sorted(self.folder.glob("XClip_*.*"), reverse=True)
                     if VIDEO_NAME.fullmatch(p.name) and p.is_file() and not p.is_symlink()]
            return dict(recording=bool(self.proc), ready=bool(self.proc and self.ready()),
                        elapsed=int(time.monotonic()-self.started) if self.proc else 0,
                        error=self.error, files=files)


def routes(app, plugin):
    studio = plugin.studio

    async def control(request):
        if request.headers.get("X-XClip") != "1" or not 0 < (request.content_length or 0) <= 1024:
            raise web.HTTPBadRequest()
        try:
            data = await request.json()
            if not isinstance(data, dict):
                raise web.HTTPBadRequest()
            if data.get("action") == "pair":
                token = await asyncio.to_thread(studio.pair, data.get("code"))
                response = web.json_response({})
                response.set_cookie("xcd", token, httponly=True, samesite="Strict",
                                    path="/api/studio", max_age=3600)
                return response
            result = await asyncio.to_thread(studio.dispatch, request, data)
            return web.json_response(result, headers={"Cache-Control": "no-store"})
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            return web.json_response({"error": str(exc)}, status=400)

    async def media(request):
        studio.check(request)
        path = studio.video(request.match_info["name"])
        disposition = "attachment" if "download" in request.query else "inline"
        return web.FileResponse(path, headers={"Content-Type": "video/" + path.suffix[1:],
                                             "Cache-Control": "private, no-store",
                                             "Content-Disposition": f'{disposition}; filename="{path.name}"'})

    app.router.add_post("/api/studio", control)
    app.router.add_get("/api/studio/{name}", media)
