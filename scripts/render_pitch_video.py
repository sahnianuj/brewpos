#!/usr/bin/env python3
"""Render the narrated BrewPOS pitch video (1920 x 1080, H.264 + AAC) and a poster frame.

The script lives in pitch/script.json, one voiced beat at a time. Each beat is voiced by Google Chirp 3 HD (default voice
en-US-Chirp3-HD-Orus, the same male voice as the InStock and ContextLoop pitches), or by macOS `say` offline. The stage
(pitch/pitch.html) is captured frame by frame in headless Chromium with a transparent hole, and the demo recording is
composited underneath: each demo beat plays its slice of the recording, re-timed to fit the narration (0.5x to 2.5x, shown
on screen), so every highlight lands on its line.

Usage:
  python scripts/render_pitch_video.py --tts google            full render
  python scripts/render_pitch_video.py --tts google --draft    720p, 15 fps, fast
  python scripts/render_pitch_video.py --stills d-query+3,arch-4+2   PNG stills (seconds, or beat id + offset)
Options: --demo PATH (default ~/Desktop/MongoDB-Disco-Demo.mov, or DEMO_VIDEO), --voice en-US-Chirp3-HD-Orus
Google TTS uses your `gcloud auth login` and GOOGLE_TTS_PROJECT (environment or .env): a Google Cloud project with the
Text-to-Speech API enabled. The script text is sent to Google; the audio is cached in pitch/out/tts-cache.
Needs on the host: ffmpeg, and Playwright (`make pitch-video` creates .venv-pitch with it).
"""
from __future__ import annotations

import argparse
import array
import base64
import functools
import hashlib
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PITCH = ROOT / "pitch"
SCRIPT = PITCH / "script.json"
OUT = PITCH / "out"
CACHE = OUT / "tts-cache"
NAME = "brewpos-pitch"
RATE = 48_000
DEFAULT_DEMO = Path(os.environ.get("DEMO_VIDEO", Path.home() / "Desktop" / "MongoDB-Disco-Demo.mov"))
DEFAULT_VOICE = "en-US-Chirp3-HD-Orus"
# How the voice should say words it gets wrong (the narration text is otherwise sent as written).
SAY = {r"\bBrewPOS\b": "Brew P-O-S", r"\bKDS\b": "K-D-S"}
TRIM = "silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.05,areverse," \
       "silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.08,areverse"


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=True, capture_output=True, **kw)


def env_value(var: str) -> str:
    if os.environ.get(var):
        return os.environ[var]
    env = ROOT / ".env"
    for line in env.read_text().splitlines() if env.exists() else []:
        k, _, v = line.partition("=")
        if k.strip() == var and v.strip():
            return v.strip().strip('"').strip("'")
    return ""


def wav_seconds(p: Path) -> float:
    with wave.open(str(p)) as w:
        return w.getnframes() / w.getframerate()


# ---- voice -----------------------------------------------------------------------------------------------------------
def google_tts(text: str, voice: str, token: str, project: str) -> Path:
    for pat, rep in SAY.items():
        text = re.sub(pat, rep, text)
    digest = hashlib.sha256("|".join(["google", "chirp3-hd", voice, text]).encode()).hexdigest()[:20]
    dst = CACHE / "google" / f"{digest}.mp3"
    if dst.exists():
        return dst
    dst.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps({"input": {"text": text}, "voice": {"languageCode": voice[:5], "name": voice},
                       "audioConfig": {"audioEncoding": "MP3", "speakingRate": 1.0, "sampleRateHertz": 48000}}).encode()
    req = urllib.request.Request("https://texttospeech.googleapis.com/v1/text:synthesize", data=body, headers={
        "Content-Type": "application/json", "Authorization": f"Bearer {token}", "x-goog-user-project": project})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                dst.write_bytes(base64.b64decode(json.loads(r.read())["audioContent"]))
                return dst
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503) and attempt < 3:
                time.sleep(2 ** attempt * 2)
                continue
            sys.exit(f"Google TTS failed ({e.code}): {e.read().decode(errors='replace')[:300]}")
    raise RuntimeError("unreachable")


def voice_beats(beats: list[dict], tts: str, voice: str, work: Path) -> dict[str, Path]:
    """One 48 kHz mono WAV per beat, silence trimmed at both ends."""
    token = project = ""
    if tts == "google":
        project = env_value("GOOGLE_TTS_PROJECT")
        if not project:
            sys.exit("--tts google: set GOOGLE_TTS_PROJECT (environment or .env) to a project with the Text-to-Speech API enabled")
        token = run(["gcloud", "auth", "print-access-token"], text=True).stdout.strip()
    out = {}
    for b in beats:
        dst = work / f"{b['id']}.wav"
        if tts == "google":
            src, label = google_tts(b["text"], voice, token, project), voice
        else:
            src, label = work / f"{b['id']}.aiff", "say"
            run(["say", "-r", "172", "-o", str(src), b["text"]])
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-af", TRIM, "-ac", "1", "-ar", str(RATE), "-sample_fmt", "s16", str(dst)])
        out[b["id"]] = dst
        print(f"  {b['id']:<9} {wav_seconds(dst):5.1f}s  {label}")
    return out


def mix(tl: dict, wavs: dict[str, Path], dst: Path) -> None:
    total = int(tl["total"] * RATE) + RATE
    buf = array.array("h", bytes(2 * total))
    for bid, p in wavs.items():
        start = int(tl["beats"][bid]["start"] * RATE)
        with wave.open(str(p)) as w:
            s = array.array("h", w.readframes(w.getnframes()))
        n = min(len(s), total - start)
        buf[start:start + n] = s[:n]
    with wave.open(str(dst), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(buf.tobytes())


# ---- footage ---------------------------------------------------------------------------------------------------------
def footage_track(tl: dict, demo: Path, fps: int, work: Path) -> Path:
    """One video the length of the pitch, FOOT-sized: black outside the demo, each demo window playing its re-timed slice
    of the recording (holding its last frame if the narration runs longer). Frame boundaries use one global clock."""
    fw, fh = tl["foot"]["w"], tl["foot"]["h"]
    fr = lambda s: round(s * fps)  # noqa: E731
    segs, cur = [], 0.0
    common = ["-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "12", "-pix_fmt", "yuv420p", "-r", str(fps)]

    def black(a: float, b: float) -> None:
        n = fr(b) - fr(a)
        if n <= 0:
            return
        p = work / f"seg{len(segs):03d}.mp4"
        run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c=black:s={fw}x{fh}:r={fps}", "-frames:v", str(n), *common, str(p)])
        segs.append(p)

    for w in sorted(tl["windows"], key=lambda x: x["start"]):
        black(cur, w["start"])
        n = fr(w["end"]) - fr(w["start"])
        src_len = w["srcEnd"] - w["from"]
        p = work / f"seg{len(segs):03d}.mp4"
        vf = (f"setpts=(PTS-STARTPTS)/{w['speed']:.5f},fps={fps},scale={fw}:{fh}:flags=lanczos,"
              f"tpad=stop_mode=clone:stop_duration={n / fps + 2:.2f},trim=end_frame={n},setpts=PTS-STARTPTS")
        run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{w['from']:.3f}", "-t", f"{src_len + 0.2:.3f}", "-i", str(demo),
             "-vf", vf, "-frames:v", str(n), *common, str(p)])
        segs.append(p)
        cur = w["end"]
    black(cur, tl["total"])
    lst = work / "segs.txt"
    lst.write_text("".join(f"file '{p}'\n" for p in segs))
    dst = work / "footage.mp4"
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(dst)])
    return dst


def src_at(tl: dict, t: float) -> float | None:
    for w in tl["windows"]:
        if w["start"] <= t < w["end"]:
            return min(w["srcEnd"], w["from"] + (t - w["start"]) * w["speed"])
    return None


# ---- browser ---------------------------------------------------------------------------------------------------------
def serve(directory: Path) -> tuple[http.server.ThreadingHTTPServer, int]:
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):  # noqa: D401
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(directory)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


def launch(p):
    try:
        browser = p.chromium.launch()
    except Exception:  # noqa: BLE001  Playwright's Chromium not installed: use Google Chrome
        browser = p.chromium.launch(channel="chrome")
    return browser, browser.new_page(viewport={"width": 1920, "height": 1080})


def composite_still(tl: dict, demo: Path, t: float, overlay: Path, dst: Path) -> None:
    f = tl["foot"]
    src = src_at(tl, t)
    if src is None:
        run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=1920x1080", "-i", str(overlay),
             "-filter_complex", "[0][1]overlay=0:0", "-frames:v", "1", str(dst)])
        return
    run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{src:.3f}", "-i", str(demo), "-i", str(overlay), "-filter_complex",
         f"[0:v]scale={f['w']}:{f['h']}:flags=lanczos,pad=1920:1080:{f['x']}:{f['y']}:black[b];[b][1:v]overlay=0:0",
         "-frames:v", "1", str(dst)])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tts", choices=["say", "google"], default="say")
    ap.add_argument("--voice", default=DEFAULT_VOICE)
    ap.add_argument("--demo", default=str(DEFAULT_DEMO), help="the screen recording of the demo")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--crf", type=int, default=17)
    ap.add_argument("--draft", action="store_true", help="720p at 15 fps, for checking timing")
    ap.add_argument("--stills", help="comma-separated seconds or beat ids with an offset (d-query+3): PNG stills instead of a video")
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()
    from playwright.sync_api import sync_playwright

    demo = Path(a.demo).expanduser()
    if not demo.exists():
        sys.exit(f"demo recording not found: {demo} (pass --demo or set DEMO_VIDEO)")
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg not found")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    script = json.loads(SCRIPT.read_text())
    beats = [b for sc in script["scenes"] for b in sc["beats"]]
    work = Path(tempfile.mkdtemp(prefix="brewpos-pitch-"))
    print(f"Voicing {len(beats)} beats ({a.voice if a.tts == 'google' else 'macOS say'})")
    wavs = voice_beats(beats, a.tts, a.voice, work)
    durations = {k: wav_seconds(v) for k, v in wavs.items()}

    srv, port = serve(ROOT)
    with sync_playwright() as p:
        browser, page = launch(p)
        page.goto(f"http://127.0.0.1:{port}/pitch/pitch.html")
        tl = page.evaluate("d => window.__init(d)", durations)
        total = tl["total"]
        print(f"Timeline: {total:.1f}s ({total / 60:.1f} min), {len(tl['scenes'])} scenes, {len(tl['windows'])} demo clips")
        for w in tl["windows"]:
            print(f"  {w['beat']:<9} {w['start']:6.1f}-{w['end']:6.1f}s  src {w['from']:6.1f}-{w['srcEnd']:6.1f}  {w['speed']:.2f}x")
        (out / f"{NAME}-timeline.json").write_text(json.dumps(tl, indent=1))

        if a.stills:
            for tok in a.stills.split(","):
                bid, _, off = tok.partition("+")
                s = tl["beats"][bid]["start"] + float(off or 0) if bid in tl["beats"] else float(tok)
                for k in range(20, -1, -1):  # play the second before it, so transitions are where they'd be in the video
                    page.evaluate("t => window.__render(t)", max(0.0, s - k / 20))
                ov = work / f"ov-{s:06.1f}.png"
                page.screenshot(path=str(ov), omit_background=True)
                dst = out / f"still-{s:06.1f}.png"
                composite_still(tl, demo, s, ov, dst)
                print(f"  {dst}")
            browser.close()
            srv.shutdown()
            return

        fps = 15 if a.draft else a.fps
        print("Building the footage track…")
        foot = footage_track(tl, demo, fps, work)
        mix(tl, wavs, work / "voice.wav")
        f = tl["foot"]
        size = "1280:720" if a.draft else "1920:1080"
        dst = out / (f"{NAME}-draft.mp4" if a.draft else f"{NAME}.mp4")
        enc = subprocess.Popen(
            ["ffmpeg", "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(fps), "-c:v", "png", "-i", "-",
             "-i", str(foot), "-i", str(work / "voice.wav"),
             "-filter_complex", f"[1:v]pad=1920:1080:{f['x']}:{f['y']}:black[b];[b][0:v]overlay=0:0:format=auto:shortest=1,"
                                f"scale={size}:flags=lanczos,format=yuv420p[v];[2:a]loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000[a]",
             "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast" if a.draft else "slow",
             "-crf", str(a.crf + (6 if a.draft else 0)), "-profile:v", "high", "-r", str(fps), "-g", str(fps * 2),
             "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-t", f"{total:.3f}", "-movflags", "+faststart",
             "-metadata", "title=BrewPOS: the store never stops", str(dst)],
            stdin=subprocess.PIPE)
        # Chrome's fast PNG capture with a transparent default background: ~2.5x quicker than page.screenshot
        cdp = page.context.new_cdp_session(page)
        cdp.send("Emulation.setDefaultBackgroundColorOverride", {"color": {"r": 0, "g": 0, "b": 0, "a": 0}})
        grab = lambda: base64.b64decode(cdp.send("Page.captureScreenshot", {"format": "png", "optimizeForSpeed": True})["data"])  # noqa: E731
        frames = round(total * fps)
        t0 = time.time()
        for n in range(frames):
            page.evaluate("t => window.__render(t)", n / fps)
            enc.stdin.write(grab())
            if n % (fps * 15) == 0:
                done = (n + 1) / frames
                print(f"  frame {n:>5}/{frames} · {n / fps:6.1f}s · eta {(time.time() - t0) / done * (1 - done) / 60:4.1f} min", flush=True)
        enc.stdin.close()
        if enc.wait():
            sys.exit("ffmpeg failed")
        if not a.draft:  # poster: the title card once the agenda is up
            pt = tl["beats"]["open-3"]["start"] + tl["beats"]["open-3"]["dur"]
            page.evaluate("t => window.__render(t)", pt)
            page.screenshot(path=str(work / "poster.png"), omit_background=True)
            run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=1920x1080", "-i", str(work / "poster.png"),
                 "-filter_complex", "[0][1]overlay=0:0", "-frames:v", "1", "-q:v", "3", str(out / f"{NAME}-poster.jpg")])
        browser.close()
    srv.shutdown()
    print(f"Wrote {dst.relative_to(ROOT)} ({total / 60:.1f} min, {dst.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
