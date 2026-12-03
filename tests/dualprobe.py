"""Do two transcribe-live sessions, fed the same audio but with turns opened 240 ms apart,
send their interim updates at interleaved times? If yes, merging them halves the wait."""
import asyncio, base64, json, sys, time, wave
import websockets

ROOT = str(__import__("pathlib").Path(__file__).resolve().parent.parent)
k = json.load(open(ROOT + r"\config.json", encoding="utf-8"))["gemini_api_key"]
URL = ("wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta."
       "GenerativeService.BidiGenerateContent?key=" + k)
w = wave.open(sys.argv[1]); pcm = w.readframes(16000 * 25)
OFFSET = float(sys.argv[2]) if len(sys.argv) > 2 else 0.24
SETUP = {"setup": {"model": "models/gemini-3.5-transcribe-live", "inputAudioTranscription": {"languageCodes": ["en-US"]},
                   "realtimeInputConfig": {"automaticActivityDetection": {"disabled": True}}}}


async def session(name, delay, t0, out):
    async with websockets.connect(URL, max_size=None) as ws:
        await ws.send(json.dumps(SETUP)); await ws.recv()
        async def send():
            await asyncio.sleep(max(0, t0 + delay - time.time()))
            await ws.send(json.dumps({"realtimeInput": {"activityStart": {}}}))
            start_block = int(delay / 0.1)
            for n, i in enumerate(range(start_block * 3200, len(pcm), 3200)):
                await ws.send(json.dumps({"realtimeInput": {"audio": {"data": base64.b64encode(pcm[i:i + 3200]).decode(),
                                                                         "mimeType": "audio/pcm;rate=16000"}}}))
                await asyncio.sleep(max(0, t0 + (start_block + n + 1) * 0.1 - time.time()))
        st = asyncio.create_task(send())
        try:
            while time.time() - t0 < 22:
                m = json.loads(await asyncio.wait_for(ws.recv(), 6))
                it = (m.get("serverContent") or {}).get("interimInputTranscription")
                if it:
                    out.append((round(time.time() - t0, 2), name, len(it["text"].split())))
        except Exception:
            pass
        st.cancel()


async def main():
    out = []
    t0 = time.time() + 1.5
    await asyncio.gather(session("A", 0.0, t0, out), session("B", OFFSET, t0, out))
    out.sort()
    a = [t for t, n, _ in out if n == "A"]; b = [t for t, n, _ in out if n == "B"]
    merged = sorted(a + b)
    ga = sorted(y - x for x, y in zip(a, a[1:])); gm = sorted(y - x for x, y in zip(merged, merged[1:]))
    phase = sorted(min(abs(x - y) for y in a) for x in b)
    print(f"A updates {len(a)} gap p50 {ga[len(ga)//2]:.2f} | B {len(b)} | merged gap p50 {gm[len(gm)//2]:.2f} p90 {gm[int(len(gm)*.9)]:.2f}"
          f" | B-to-nearest-A distance p50 {phase[len(phase)//2]:.2f}")
    print(out[:16])

asyncio.run(main())
