# Live Caption → Vietnamese

A Windows app that shows **live captions translated into Vietnamese** for anything your PC plays: meetings
(Teams, Zoom, Google Meet, Lark, Webex, desktop or browser), videos and games. It listens to the speaker /
headphone output (WASAPI loopback), so no bot joins the call and no admin rights are needed.
Speakers can talk **English, Chinese or Japanese**.

```
PC audio ─► loopback + auto gain ─► Deepgram Nova-3 (live text, ~0.4 s)
                                      ├─► offline draft translation on the PC (~0.2 s)
                                      ├─► full translation (your endpoint or Gemini) replaces the draft
                                      └─► re-listen: Gemini + Deepgram fix recent lines (Chinese/Japanese: majority vote)
On close: Deepgram hears the whole meeting again ─► transcripts/*.accurate.md ─► *.summary.md (minutes)
```

## Models

| Step | Model |
|---|---|
| Speech to text (live) | Deepgram Nova-3 streaming |
| Re-listen and fix | English: Deepgram Nova-3 · Chinese/Japanese: Gemini 3.1 Flash-Lite (3.5 Flash backup) + Deepgram, majority vote |
| Instant draft translation (offline) | English: Argos en→vi · Chinese: OPUS-MT zh→vi · Japanese: OPUS-MT ja→en, then Argos |
| Final translation | Your own OpenAI-compatible endpoint if set (Settings › Advanced / *Nâng cao*), otherwise Gemini Flash-Lite |
| Speaker language (Auto) | Deepgram, best of en / zh / ja by confidence × speech covered |
| Accurate transcript and minutes | Deepgram (whole recording) + Gemini |

## Accuracy and speed

Measured against human subtitles; accuracy after correction (Japanese compared by kana reading). Speed = time
until the Vietnamese appears, for the slowest 10% of sentences.

| Speaker language | Accuracy | Vietnamese shown within |
|---|---|---|
| English (meetings, IELTS) | 99.0–99.8% | ~1 s (median 0.6 s) |
| Japanese (talks, JLPT) | 97–98.5% | 0.7–1.4 s |
| Chinese (talks, HSK) | 95–99%; hard talks 96–97% while the free Gemini quota lasts, ~95% on Deepgram alone | 0.6–1.4 s |

How it was measured: `tests/cjk_eval.py`, `tests/cjk_live.py`; full history in [NOTES.md](NOTES.md).

## Install

**Without Python:** download [`LiveCaption.zip`](https://github.com/L1amYoung/LiveCaption/releases/latest/download/LiveCaption.zip),
unzip, run `LiveCaption.exe`.

**From source:** double-click `run.bat`. It installs Python (winget) and the libraries if missing, downloads
the offline models in the background (progress bar on the home screen), and opens Settings › Connections
(*Kết nối*) when a key is missing. The app's own screens are in Vietnamese. Optional desktop shortcut: right-click `make_shortcut.ps1` › *Run with PowerShell*.

| Key | Get it at | Used for |
|---|---|---|
| **Deepgram** | https://console.deepgram.com ($200 free credit) | Listening, re-listening, accurate transcript |
| **Gemini** | https://aistudio.google.com/apikey | Translation, Chinese/Japanese re-listening, minutes |

Keys can also come from `DEEPGRAM_API_KEY` / `GEMINI_API_KEY`. Rebuild the .exe: `tools\build_exe.bat`.

## Use

On the home screen pick **Meeting** or **Game**, the **speaker language** (Auto / English / Chinese /
Japanese / Traditional Chinese) and, for meetings, the **topic** (Auto, IT, Accounting, Everyday).
Put names and terms in Settings › Vocabulary (*Từ riêng*): they are heard and translated correctly more often,
in every language.

Caption window keys: `Ctrl+H` history window (search `Ctrl+F`, export .srt/.txt) · `Ctrl+G` meeting/game ·
`Ctrl+K` topic · `Ctrl +` / `Ctrl -` text size · `Ctrl+E` show/hide source line · `Ctrl+T` always on top ·
`Ctrl+L` clear · `Esc` back to the home screen.

**Summary any time:** the *Tóm tắt* button in the history window writes a Vietnamese summary of everything so
far, in sections: topic (*Chủ đề*), goal (*Mục tiêu*), what was decided, by whom and when (*Đã chốt*), action
items (*Việc cần làm*) and open questions (*Còn mở*). It uses your own endpoint if set, otherwise Gemini (~5-10 s).

After a meeting, in `transcripts/`: the live transcript (`YYYY-MM-DD_HHMM.md`), an accurate one from the whole
recording (`….accurate.md`, the temporary recording is then deleted) and Vietnamese minutes (`….summary.md`).
Logs: `logs/live-caption.log`.

## Notes

- **Privacy:** audio goes to Deepgram and Google (Gemini). On Gemini's free tier Google may use the content to
  improve its products. Tell participants when you keep transcripts, and do not use it for meetings that forbid
  sending data out (the `offline` engine in Settings keeps everything on the PC, at much lower accuracy).
- **Free Gemini quota** is limited per model and per day; the app rotates models and falls back to Deepgram /
  offline drafts when it runs out.
- No text but sound is playing: run `python -m live_caption --test-audio` and pick the right output device in
  Settings.
- Research behind the choices (other apps and engines tried): [ANALYSIS.md](ANALYSIS.md), [NOTES.md](NOTES.md).
