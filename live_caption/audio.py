"""Capture what the PC is playing (WASAPI loopback) as 16 kHz mono int16 blocks.

Because it records the speaker output, it works with any meeting app:
Teams, Zoom, Google Meet, Lark, Webex, browser or desktop.
"""
import queue
import threading
import warnings

import numpy as np
import soundcard as sc

SAMPLE_RATE = 16000
BLOCK_MS = 100
BLOCK = SAMPLE_RATE * BLOCK_MS // 1000  # 1600 frames


def list_devices():
    spk = sc.default_speaker()
    print("Default speaker:", spk.name)
    print("Loopback-capable devices:")
    for m in sc.all_microphones(include_loopback=True):
        print("  -", m.name, "(loopback)" if m.isloopback else "(microphone)")


def _find_source(device_name, mic=False):
    if mic:
        if device_name:
            return sc.get_microphone(device_name)
        return sc.default_microphone()
    name = device_name or sc.default_speaker().name
    return sc.get_microphone(name, include_loopback=True)


class Capture(threading.Thread):
    """Puts np.int16 arrays of BLOCK samples into out_q until stop() is called."""

    def __init__(self, out_q: queue.Queue, device_name=None, mic=False, on_error=None, buffer_frames=BLOCK):
        super().__init__(daemon=True)
        self.out_q = out_q
        self.device_name = device_name
        self.mic = mic
        self.on_error = on_error
        self.buffer_frames = buffer_frames
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        warnings.filterwarnings("ignore", category=sc.SoundcardRuntimeWarning)
        try:
            src = _find_source(self.device_name, self.mic)
            # WASAPI buffer = one 100 ms block. A 20 ms buffer was tried (02/12/2026): no gain, since
            # the Gemini server sends interim text on a fixed ~0.48 s rhythm whatever the chunk size.
            with src.recorder(samplerate=SAMPLE_RATE, blocksize=int(self.buffer_frames)) as rec:
                while not self._stop.is_set():
                    data = rec.record(numframes=BLOCK)
                    mono = data.mean(axis=1) if data.ndim == 2 else data
                    pcm = (np.clip(mono, -1.0, 1.0) * 32767).astype(np.int16)
                    self.out_q.put(pcm)
        except Exception as e:  # device unplugged, no permission, ...
            if self.on_error:
                self.on_error(f"Audio capture failed: {e}")
            else:
                raise


def _read_wav_16k(path: str):
    """16 kHz 16-bit WAV (mono or stereo) as float32 mono, or None for anything else."""
    import wave
    if not path.lower().endswith(".wav"):
        return None
    with wave.open(path, "rb") as w:
        if w.getframerate() != SAMPLE_RATE or w.getsampwidth() != 2:
            return None
        x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
        return x.reshape(-1, w.getnchannels()).mean(axis=1)


class FileSource(threading.Thread):
    """Plays an audio/video file (wav, mp3, mp4, webm, …) into out_q at real-time speed,
    like a meeting would. Decoding uses PyAV, which faster-whisper already installs."""

    def __init__(self, out_q: queue.Queue, path: str, on_error=None, speed: float = 1.0):
        super().__init__(daemon=True)
        self.out_q, self.path, self.on_error, self.speed = out_q, path, on_error, speed
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        import time
        try:
            audio = _read_wav_16k(self.path)
            if audio is None:  # mp3/mp4/other: PyAV via faster-whisper (import takes 10-30 s cold)
                from faster_whisper.audio import decode_audio
                audio = decode_audio(self.path, sampling_rate=SAMPLE_RATE)  # float32 mono
        except Exception as e:
            if self.on_error:
                self.on_error(f"Cannot read {self.path}: {e}")
            return
        pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)
        t0 = time.time()
        for n, i in enumerate(range(0, len(pcm), BLOCK)):
            if self._stop.is_set():
                return
            self.out_q.put(pcm[i:i + BLOCK])
            delay = t0 + (n + 1) * BLOCK_MS / 1000 / self.speed - time.time()
            if delay > 0:
                time.sleep(delay)


class AutoGain:
    """Automatic gain control for quiet calls.

    Gemini's server-side voice detection ignores quiet speech: a phone-quality call at 35%
    volume produced no transcript at all for 20 s (test 02/12/2026), and a real YouTube
    interview was just as quiet. This brings the loud parts of speech to about `target` RMS.
    A peak follower sets the level, so pauses and noise are not pumped up between words.
    """

    def __init__(self, target=0.12, max_gain=8.0, min_gain=0.5, noise_floor=0.003):
        self.target, self.max_gain, self.min_gain, self.noise_floor = target, max_gain, min_gain, noise_floor
        self.level = target  # start at gain 1
        self.gain = 1.0

    def __call__(self, pcm: np.ndarray) -> np.ndarray:
        r = rms(pcm)
        if r > self.noise_floor:
            self.level = max(self.level * 0.98, r)  # peak follower, adapts in ~5 s
        want = min(self.max_gain, max(self.min_gain, self.target / max(self.level, 1e-4)))
        self.gain += (want - self.gain) * 0.1  # smooth, no sudden jumps
        if abs(self.gain - 1.0) < 0.02:
            return pcm
        return np.clip(pcm.astype(np.float32) * self.gain, -32768, 32767).astype(np.int16)


def rms(pcm: np.ndarray) -> float:
    """Root-mean-square level, 0..1."""
    if pcm.size == 0:
        return 0.0
    x = pcm.astype(np.float32) / 32768.0
    return float(np.sqrt(np.mean(x * x)))
