"""build.py <scenario.json> -> <name>.wav + <name>.ref.json (line ends, texts). Optional degrade."""
import json, sys, wave, subprocess, os
import numpy as np
sc_path = sys.argv[1]; sc = json.load(open(sc_path, encoding="utf-8"))
name = os.path.splitext(sc_path)[0]; d = name + "_lines"
subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "tts_lines.ps1", sc_path, d], check=True)
sr = 16000; out = [np.zeros(int(0.8 * sr), np.int16)]; ends = []; pos = 0.8
for i, l in enumerate(sc["lines"]):
    w = wave.open(os.path.join(d, f"{i:03d}.wav")); a = np.frombuffer(w.readframes(w.getnframes()), np.int16)
    # trim TTS leading/trailing silence so the end time is the real end of speech
    nz = np.nonzero(np.abs(a) > 300)[0]; a = a[nz[0]:nz[-1] + 1] if len(nz) else a
    out.append(a); pos += len(a) / sr; ends.append(round(pos, 2))
    p = int(l.get("pause", 500)); out.append(np.zeros(int(p / 1000 * sr), np.int16)); pos += p / 1000
out.append(np.zeros(5 * sr, np.int16))
x = np.concatenate(out).astype(np.float32)
deg = sc.get("degrade")
if deg:  # phone line: 8 kHz band limit, quieter, background noise (babble-ish)
    from numpy.fft import rfft, irfft
    X = rfft(x); f = np.fft.rfftfreq(len(x), 1 / sr); X[(f < 300) | (f > 3400)] = 0; x = irfft(X, len(x))
    x *= deg.get("gain", 0.5)
    rng = np.random.default_rng(1); noise = rng.standard_normal(len(x))
    noise = np.convolve(noise, np.ones(30) / 30, "same")  # low-passed noise sounds like room hum
    sig_rms = np.sqrt(np.mean(x[x != 0] ** 2)); noise *= sig_rms / (10 ** (deg.get("snr_db", 12) / 20)) / np.sqrt(np.mean(noise ** 2))
    x += noise
pcm = np.clip(x, -32768, 32767).astype(np.int16)
with wave.open(name + ".wav", "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(pcm.tobytes())
json.dump({"ends": ends, "texts": [l["text"] for l in sc["lines"]], "voices": [l["voice"] for l in sc["lines"]]},
          open(name + ".ref.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(f"{name}.wav {len(pcm)/sr:.1f}s, {len(ends)} lines")
