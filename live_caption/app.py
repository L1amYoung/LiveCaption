"""Live Caption EN -> VI for meetings.

    python -m live_caption.launcher        # start window (run.bat / desktop shortcut)
    python -m live_caption                 # engine from config.json
    python -m live_caption --engine gemini-stable
    python -m live_caption --mic           # caption your microphone instead (testing)
    python -m live_caption --list-devices
    python -m live_caption --test-audio    # show input level for 10 s
    python -m live_caption --demo          # fake captions, to try the window
"""
import argparse
import datetime as dt
import json
import os
import queue
import sys
import threading
import time
from pathlib import Path

# Folder for user data (config.json, models/, transcripts/, logs/): the repo folder, or the folder of
# LiveCaption.exe when packaged with PyInstaller (bundled files live elsewhere, in a read-only temp dir).
ROOT = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent


def load_config(path: Path) -> dict:
    cfg = {}
    if path.exists():
        cfg = json.loads(path.read_text(encoding="utf-8"))
    # Env vars win over the file, so keys need not be stored on disk.
    for key, env in (("deepgram_api_key", "DEEPGRAM_API_KEY"), ("gemini_api_key", "GEMINI_API_KEY")):
        if os.environ.get(env):
            cfg[key] = os.environ[env]
    return cfg


MODES = {
    # Meetings: polite/IT translation style, Singlish hints, minutes written when the app closes.
    "meeting": {"label": "🗣 Họp / hội thoại"},
    # Games: character-dialogue style with consistent pronouns and 6 lines of context
    # (tested 02/12/2026 on a Cyberpunk 2077 scene: judge score 5/4 -> 7/6), no minutes.
    "game": {"label": "🎮 Game"},
}


def apply_mode(cfg: dict, mode: str):
    """Set the translation profile, name list and minutes for `mode`. Ctrl+G switches live."""
    cfg.setdefault("_vocab", {"meeting": cfg.get("vocabulary", ""), "game": cfg.get("game_vocabulary", "")})
    cfg.setdefault("_summary_meeting", bool(cfg.get("summarize_on_exit", True)))
    cfg["mode"] = cfg["profile"] = mode
    cfg["summarize_on_exit"] = cfg["_summary_meeting"] if mode == "meeting" else bool(cfg.get("game_summarize", False))
    if mode == "game" and cfg["_vocab"]["game"]:
        cfg["vocabulary"] = cfg["_vocab"]["game"]
    elif mode == "meeting":
        cfg["vocabulary"] = cfg["_vocab"]["meeting"]


class Transcript:
    def __init__(self, folder: Path):
        self.folder = folder
        self.en, self.vi = [], []
        self.vi_lines: dict = {}
        self.started = dt.datetime.now()
        self.lock = threading.Lock()

    def add(self, kind, text):
        with self.lock:
            if kind == "vi_line":  # (line id, text): the latest version of a line wins
                self.vi_lines[text[0]] = text[1]
            elif kind == "en_fix":  # (old, new) from the second listening pass
                old, new = text
                for i in range(len(self.en) - 1, -1, -1):
                    if old in self.en[i]:
                        self.en[i] = self.en[i].replace(old, new)
                        break
            else:
                (self.en if kind == "en_final" else self.vi).append(text)

    def save(self) -> Path | None:
        with self.lock:
            en = "".join(self.en).strip()
            vi = ("".join(self.vi) + "".join(t + "\n" for _, t in sorted(self.vi_lines.items()) if t)).strip()
        if not en and not vi:
            return None
        self.folder.mkdir(parents=True, exist_ok=True)
        p = self.folder / f"{self.started:%Y-%m-%d_%H%M}.md"
        p.write_text(f"# Meeting {self.started:%Y-%m-%d %H:%M}\n\n## English\n\n{en}\n\n## Tiếng Việt\n\n{vi}\n",
                     encoding="utf-8")
        return p


def test_audio(mic: bool, device: str | None):
    from .audio import Capture, rms
    q = queue.Queue()
    cap = Capture(q, device, mic)
    cap.start()
    print("Play something (YouTube, a meeting…) — level for 10 s:")
    end = time.time() + 10
    while time.time() < end:
        try:
            lvl = rms(q.get(timeout=0.5))
        except queue.Empty:
            lvl = 0.0
        print(f"{lvl:6.3f} " + "#" * int(min(lvl, 0.2) * 300))
    cap.stop()


def demo(ui_q):
    lines = [
        ("Hi everyone, can you hear me? Okay, let's start lah.", "Chào mọi người, nghe rõ không? Rồi, bắt đầu nhé."),
        ("For the sprint review, the payment API is already deployed to staging.", "Về sprint review, API thanh toán đã deploy lên staging rồi."),
        ("Can or not we push to production by Friday?", "Thứ Sáu mình đẩy lên production được không?"),
    ]
    time.sleep(1)
    ui_q.put(("status", "demo mode"))
    for en, vi in lines * 3:
        words = en.split()
        for i in range(1, len(words) + 1):
            ui_q.put(("en_partial", " ".join(words[:i])))
            time.sleep(0.12)
        ui_q.put(("en_partial", ""))
        ui_q.put(("en_final", en + "\n"))
        time.sleep(0.4)
        ui_q.put(("vi_final", vi + "\n"))
        time.sleep(1.2)


ENGINES = {
    "deepgram": "Deepgram nova-3 (khuyên dùng: chính xác nhất, 99% trong test)",
    "gemini-stable": "Gemini transcribe-live (nhanh hơn ~0.2 s, kém chính xác hơn)",
    "offline": "Offline trên máy (không gửi dữ liệu, chất lượng thấp)",
}


def make_engine(name, cfg, audio_q, emit, translator):
    if name == "deepgram":
        from .engine_deepgram import DeepgramEngine
        return DeepgramEngine(cfg, audio_q, emit, translator)
    if name == "offline":
        from .engine_offline import OfflineEngine
        return OfflineEngine(cfg, audio_q, emit)
    from .engine_gemini_stable import GeminiStableEngine
    return GeminiStableEngine(cfg, audio_q, emit, translator)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Live meeting captions, English -> Vietnamese")
    ap.add_argument("--config", default=str(ROOT / "config.json"))
    ap.add_argument("--engine", choices=list(ENGINES))
    ap.add_argument("--mode", choices=list(MODES),
                    help="meeting: conversation/meeting style + minutes; game: character dialogue style, no minutes")
    ap.add_argument("--file", help="play an audio/video file into the app instead of capturing (for testing)")
    ap.add_argument("--device", help="speaker/mic name (default: system default)")
    ap.add_argument("--mic", action="store_true", help="capture microphone instead of speaker output")
    ap.add_argument("--list-devices", action="store_true")
    ap.add_argument("--test-audio", action="store_true")
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--summarize", metavar="TRANSCRIPT_MD",
                    help="write Vietnamese minutes + action items for a saved transcript, then exit")
    args = ap.parse_args(argv)

    if args.summarize:
        from .summarize import summarize_file
        cfg = load_config(Path(args.config))
        if not cfg.get("gemini_api_key"):
            sys.exit("Missing gemini_api_key")
        print("Summary saved:", summarize_file(cfg, Path(args.summarize)))
        return

    if args.list_devices:
        from .audio import list_devices
        return list_devices()
    if args.test_audio:
        return test_audio(args.mic, args.device)

    cfg = load_config(Path(args.config))
    apply_mode(cfg, args.mode or cfg.get("mode", "meeting"))
    engine_name = args.engine or cfg.get("engine", "deepgram")
    key = f"{engine_name.split('-')[0]}_api_key"
    if not args.demo and engine_name != "offline" and not cfg.get(key):
        print(f"Missing {key}: set env var {key.upper()} or put it in {args.config}", file=sys.stderr)
        sys.exit(2)
    from .overlay import Overlay

    ui_q: queue.Queue = queue.Queue()
    transcript = Transcript(ROOT / cfg.get("transcript_dir", "transcripts"))

    def emit(kind, text):
        if kind in ("en_final", "vi_final", "vi_line", "en_fix"):
            transcript.add(kind, text)
        ui_q.put((kind, text))

    stoppers = []
    engine_ref: dict = {}  # filled once the engine exists (the demo mode has none)

    def on_close():
        for s in stoppers:
            s()
        p = transcript.save()
        rec = getattr(engine_ref.get("engine"), "recording_path", None)
        if p:
            print("Transcript saved:", p)

            # Non-daemon thread: the window closes at once, the slow steps still finish.
            def job():
                src = p
                if rec is not None and rec.exists() and rec.stat().st_size > 32000 and cfg.get("deepgram_api_key"):
                    # Accurate transcript: the whole recording heard again (99.2-99.4% in tests).
                    from .accurate import write_accurate
                    from .translate import make_translator
                    try:
                        out = write_accurate(cfg, rec, p.with_suffix(".accurate.md"), make_translator(cfg),
                                             transcript.started)
                        print("Accurate transcript saved:", out)
                        src = out
                        rec.unlink()  # do not keep the meeting audio
                    except Exception as e:
                        print("Accurate transcript failed (recording kept at", rec, "):", e)
                if cfg.get("summarize_on_exit") and (cfg.get("gemini_api_key") or (cfg.get("custom_enabled") and cfg.get("custom_model"))):
                    from .summarize import summarize_file
                    try:
                        print("Summary saved:", summarize_file(cfg, src))
                    except Exception as e:
                        print("Summary failed:", e)
            engine_ref["job"] = threading.Thread(target=job)
            engine_ref["job"].start()
        elif rec is not None and rec.exists():
            rec.unlink()  # nothing was said: drop the recording

    overlay = Overlay(ui_q, cfg, on_close)

    if args.demo:
        threading.Thread(target=demo, args=(ui_q,), daemon=True).start()
        overlay.run()
        return

    from .audio import Capture
    from .translate import make_translator

    audio_q: queue.Queue = queue.Queue(maxsize=600)  # 60 s buffer
    if args.file:
        from .audio import FileSource
        cap = FileSource(audio_q, args.file, on_error=lambda m: emit("error", m))
    else:
        cap = Capture(audio_q, args.device or cfg.get("device"), args.mic, on_error=lambda m: emit("error", m))
    engine = make_engine(engine_name, cfg, audio_q, emit, make_translator(cfg))
    engine_ref["engine"] = engine
    stoppers += [cap.stop, engine.stop]

    def start_all():
        try:
            engine.start()  # the local engine loads a model here: keep it off the UI thread
            cap.start()
        except Exception as e:
            emit("error", f"Engine failed to start: {e}")
    threading.Thread(target=start_all, daemon=True).start()

    def autosave():
        while True:
            time.sleep(60)
            transcript.save()
    threading.Thread(target=autosave, daemon=True).start()

    overlay.run()
    # The window is closed; wait for the accurate transcript and minutes (their translators use
    # thread pools, which refuse work once Python starts shutting down).
    job = engine_ref.get("job")
    if job is not None:
        print("Finishing the accurate transcript and minutes…")
        job.join()


if __name__ == "__main__":
    main()
