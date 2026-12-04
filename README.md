# Live Caption EN → VI

App Windows hiện phụ đề tiếng Anh + bản dịch tiếng Việt **trực tiếp** cho mọi cuộc họp
(Teams, Zoom, Google Meet, Lark, Webex, app hay trình duyệt đều được) và cho game, vì app nghe thẳng
âm thanh đang phát ra loa/tai nghe của máy (WASAPI loopback). Không cần bot vào phòng họp,
không cần quyền admin của bên Singapore.

```
 Âm thanh ──► Loopback + AGC ──► Deepgram nova-3 (nghe) ──► Argos offline (bản dịch tạm, ~1 s)
              (audio.py)          engine_deepgram.py         └─► Gemini flash-lite (dịch lại, thay vào đúng dòng)
                                                                  └─► Cửa sổ nổi (overlay.py)
 Khi tắt app: Deepgram nghe lại cả buổi (tách người nói) ──► transcripts/*.accurate.md ──► *.summary.md (biên bản VI)
```

## 1. Cài đặt

**Cách 1, không cần Python:** tải [`LiveCaption.zip`](https://github.com/L1amYoung/LiveCaption/releases/latest/download/LiveCaption.zip)
(bản .exe, mục [Releases](https://github.com/L1amYoung/LiveCaption/releases)), giải nén, double-click `LiveCaption.exe`.

**Cách 2, từ mã nguồn này** (Code › Download ZIP, hoặc `git clone`): double-click **`run.bat`**. Không cần gõ lệnh gì:
- chưa có Python → tự cài Python 3.12 (winget);
- lần đầu mở → cửa sổ "Đang chuẩn bị lần đầu…" tự cài thư viện (và WebView2 nếu máy thiếu);
- model offline tự tải ngầm (~150 MB), có thanh % ở màn hình chính;
- chưa có key → app mở thẳng Cài đặt › Kết nối, có hướng dẫn lấy key từng bước.

Muốn có shortcut "Live Caption" trên Desktop: chuột phải `make_shortcut.ps1` › *Run with PowerShell* (một lần).

Key cần dán (nút **Kiểm tra** để thử key):

| Key | Lấy ở đâu | Dùng cho |
|---|---|---|
| **Deepgram** | https://console.deepgram.com | Nghe tiếng Anh (99% đúng trong test), nghe lại để tự sửa, transcript chính xác khi tắt app. $200 credit miễn phí |
| **Gemini** | https://aistudio.google.com/apikey | Dịch sang tiếng Việt, biên bản sau họp |

Key cũng có thể đặt bằng biến môi trường `DEEPGRAM_API_KEY`, `GEMINI_API_KEY`.

**Engine nghe** (chọn trong Cài đặt):

| Engine | Ghi chú |
|---|---|
| **deepgram** (mặc định) | Chính xác nhất: 99.0–99.8% trong các bài test |
| **gemini-stable** | Gemini transcribe-live, nhanh hơn ~0.2 s nhưng kém chính xác hơn (97% trên bài IELTS) |
| **offline** | sherpa-onnx + Argos trên máy, **không gửi gì ra ngoài**, nhưng nghe sai 23–33%, dịch kém. Chỉ dùng khi cuộc họp tuyệt đối không được gửi lên cloud |

**Model offline** (không có trong git; tải ~400 MB, giữ lại ~145 MB) được app tự tải ở lần mở đầu. Trong lúc chờ,
app vẫn dịch bằng Gemini. Dòng lệnh: `python -m live_caption.models`. Build lại bản .exe: `tools\build_exe.bat`.

## 2. Dùng

Màn hình chính: chọn **Họp** hoặc **Game**, và **Chủ đề họp**.

| Chế độ | Dùng khi | Khác biệt |
|---|---|---|
| 🗣 **Họp** | Họp với đối tác, nghe người nói chuyện | Dịch lịch sự, hiểu Singlish; dùng danh sách từ riêng "Họp"; tạo biên bản khi tắt |
| 🎮 **Game** | Chơi game hoặc xem cắt cảnh | Dịch kiểu phụ đề lời thoại, giữ xưng hô và giọng điệu nhân vật; dùng danh sách từ riêng "Game"; không tạo biên bản |

**Chủ đề họp (template):** app nhớ lựa chọn cho lần sau.
- **Tự động:** app đếm từ khoá trong ~8 câu gần nhất rồi tự chọn IT / Kế toán / Thông thường (không tốn API).
- **IT / phần mềm:** giữ thuật ngữ IT tiếng Anh (deploy, staging, merge request…).
- **Kế toán / tài chính:** dùng thuật ngữ kế toán Việt (accrual = trích trước, reconciliation = đối chiếu…), giữ GST/SGD, số liệu chính xác.
- **Hội thoại thông thường:** dịch tự nhiên, chỉ giữ tên riêng.

Thêm chủ đề mới: thêm một mục vào `TOPICS` trong `live_caption/translate.py`.

**Phím tắt trên cửa sổ phụ đề:**
- `Ctrl+G` Họp/Game · `Ctrl+K` đổi chủ đề · `Ctrl+M` kiểu dịch tạm (Nhanh ~0.9 s / Cân bằng / Ổn định ~1.4 s, ít nhảy chữ)
- `Ctrl +` / `Ctrl -` cỡ chữ · `Ctrl+E` ẩn/hiện tiếng Anh · `Ctrl+T` luôn-trên-cùng · `Ctrl+L` xoá màn hình
- Lăn chuột để xem lại, `End` để chạy tiếp · `Esc` thoát (về màn hình chính)

**Sau buổi họp** (thư mục `transcripts/`):
- `YYYY-MM-DD_HHMM.md`: transcript Anh + Việt lúc chạy (tự lưu mỗi 60 giây).
- `….accurate.md`: Deepgram nghe lại cả buổi, có tách người nói. File ghi âm tạm bị xoá sau đó.
- `….summary.md`: biên bản tiếng Việt (tóm tắt, quyết định, action items, câu hỏi còn mở).

**Không có cửa sổ cmd:** app chạy bằng `pythonw`; log và lỗi ghi vào `logs/live-caption.log`.
Muốn xem log trực tiếp thì chạy `python -m live_caption.launcher` trong cmd.

**Chuyển sang máy mới:** code nằm trên git. Model offline tải lại bằng nút trong app.
`config.json` (từ riêng, tuỳ chỉnh, key) không lên git: Cài đặt → **Xuất cài đặt…** ở máy cũ, rồi **Nhập…** ở máy mới.
Nếu chọn kèm key thì giữ file đó cẩn thận, đừng đưa lên git.

**Dòng lệnh (để test):**
```powershell
python -m live_caption --demo          # xem thử cửa sổ, không cần key
python -m live_caption --test-audio    # mở YouTube rồi xem có thanh mức âm không
python -m live_caption --file talk.mp4 # test bằng file audio/video thay cho loa
python -m live_caption --summarize transcripts\2026-12-02_0930.md   # làm lại biên bản
```

**Mẹo:**
- Tắt nhạc và các tab khác đang phát tiếng khi họp, vì app nghe **mọi âm thanh** phát ra loa.
- Điền tên người, tên dự án và thuật ngữ vào danh sách từ riêng (Cài đặt) để app nghe và dịch đúng hơn.

## 3. Research: các lựa chọn (12/2026)

> Phân tích code của 6 extension có sẵn (Live Caption Translator, Intercall, Interpreter, SonicMeet,
> TransLive, Felo) nằm ở [ANALYSIS.md](ANALYSIS.md). Lịch sử đo đạc chi tiết: [NOTES.md](NOTES.md).

### A. Dùng sẵn, không phải code

| Lựa chọn | Dịch sang tiếng Việt? | Chi phí | Nhận xét |
|---|---|---|---|
| Teams Premium, live translated captions | Có | ~US$10/user/tháng; **người tổ chức họp** phải có licence | Bên Singapore tổ chức họp thì mình không bật được |
| Google Meet translated captions | Có (một số cặp ngôn ngữ) | Cần Workspace bản Business Plus trở lên | Chỉ chạy trên Meet |
| Zoom translated captions | Có | Add-on trả phí, chủ phòng bật | Chỉ chạy trên Zoom |
| Chrome Live Caption + "Translate captions" | Chưa xác nhận có tiếng Việt | Miễn phí | Chỉ nghe được âm thanh trong Chrome; Teams/Zoom bản desktop thì không |
| Windows 11 Live Captions | Chỉ dịch **sang tiếng Anh**, cần máy Copilot+ | Miễn phí | Không dùng được cho EN→VI |
| Otter / Fireflies / tl;dv | Dịch sau buổi họp, không có real-time tiếng Việt | US$10–20/tháng | Bot vào phòng, bên kia nhìn thấy |

→ Không có lựa chọn miễn phí nào dùng được cho **mọi app họp** và dịch **EN→VI real-time**. Đó là lý do làm app riêng.

### B. Engine nhận giọng nói đã thử

| Engine | Kết quả | Trạng thái |
|---|---|---|
| **Deepgram nova-3** (streaming) | 99.0–99.8%, chữ VI hiện sau ~0.6 s (p50) | ✅ mặc định |
| Gemini 3.5 transcribe-live | 97.2% trên IELTS | ✅ engine phụ |
| sherpa-onnx (offline) | sai 23–33% | ✅ chỉ khi cần offline |
| Gemini Live Translate (preview) | Dịch kém ("120 nghìn SGD" → "120 SGD"), ~US$2.2/giờ | ❌ đã bỏ (chỉ dùng model stable) |
| Groq Whisper, Soniox, Whisper local | Groq chặn đăng ký; Soniox trả phí; máy không GPU chạy không kịp | ❌ đã bỏ |
| 9router / Antigravity | Tài khoản bị khoá | ❌ đã bỏ |

### C. Extension Chrome hay app desktop?
- Extension chỉ bắt được âm thanh của **tab** trình duyệt, nên không dùng được với Teams/Zoom bản desktop.
- **App desktop với loopback** dùng được với mọi app → chọn hướng này.

## 4. Lưu ý

- **Key Gemini ở gói FREE** có giới hạn: `gemini-3.5-flash-lite` (dịch) 15 lần/phút và **500 lần/ngày**; một giờ họp nói
  nhiều có thể cần 600–900 lần. Hết quota thì app chuyển sang `gemini-3.1-flash-lite`, rồi bản dịch offline/Google.
  `gemini-3.5-flash` (biên bản): 20 lần/ngày.
- **Quyền riêng tư:** ở gói free, Google được dùng nội dung gửi lên để cải thiện sản phẩm. **Nên bật billing** trong
  AI Studio trước khi dùng cho họp với đối tác (dữ liệu không bị dùng để train, quota lớn hơn, chỉ tốn vài cent/giờ).
- **Báo cho người tham gia biết** khi bạn lưu transcript. Audio được gửi tới Deepgram và Google (Gemini),
  nên đừng dùng cho cuộc họp có NDA cấm gửi dữ liệu ra ngoài (khi đó dùng engine `offline`).
- Tên model có thể bị nhà cung cấp đổi. Nếu báo lỗi model, sửa `gemini_stt_model`, `gemini_translate_models`,
  `gemini_summary_model`, `deepgram_live_model` trong `config.json`.
- Có tiếng nhưng không ra chữ: chạy `--test-audio`. Nếu mức âm luôn bằng 0 thì chọn đúng loa trong Cài đặt → "Nghe từ".
