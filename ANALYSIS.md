# Phân tích 6 extension live caption/dịch có sẵn (12/2026)

Cách làm: tải file CRX từ Chrome Web Store, giải nén rồi **đọc code tĩnh** (không cài, không chạy).
Phân tích `manifest.json`, quyền, các endpoint gọi tới, model và cách lấy âm thanh.

## 1. Bảng tổng hợp

| Extension | Lấy âm thanh | Nghe giọng nói (STT) / dịch | Ai trả tiền | Ghi chú |
|---|---|---|---|---|
| **Live Caption Translator** 1.7.0 | `tabCapture` → offscreen → AudioWorklet → PCM16 16 kHz | **Tự nhập key (BYOK)**: Groq Whisper, OpenAI Realtime, **Gemini Live `gemini-3.5-live-translate-preview`**, Qwen LiveTranslate | Bạn (key riêng) | Có "bản nháp": hiện dịch tạm rồi sửa lại khi câu chốt |
| **Intercall** 0.1.4 | `tabCapture` + mic, mã hoá Opus | **Soniox** (`stt-rt.soniox.com`) | Gói của Intercall | Hiện câu gốc và bản dịch song song |
| **Interpreter** 0.5.57 | `tabCapture` + **`getDisplayMedia`** (chia sẻ màn hình kèm âm thanh hệ thống, nên nghe được cả app desktop) | **Soniox `stt-rt-v6`**: phân biệt người nói, tự nhận diện ngôn ngữ, dịch hai chiều, chỉnh được độ nhạy ngắt câu | Gói của Interpreter | Có gửi analytics qua PostHog |
| **SonicMeet** (Live Captions & Translation) 1.5.1 | `tabCapture` → offscreen | Server riêng `wss://ws.sonicmeet.app/realtime` | Stripe subscription | Đăng nhập Google, có PostHog |
| **TransLive** (VoiceTube) 1.0.0 | `tabCapture` → AudioWorklet | Server riêng `translive.voicetube.com` | Gói VoiceTube | Chỉ chạy trên Meet, Teams, Zoom web |
| **Felo Subtitles** 3.1.7 | **Ghi đè `RTCPeerConnection`** để lấy luồng âm thanh WebRTC của từng người, cùng `tabCapture` | Azure Speech (qua server Felo) | Gói Felo | Script chạy trên **mọi trang https**, cần quyền rất rộng |

## 2. Khung chung (5/6 extension)

```
chrome.tabCapture.getMediaStreamId(tab)
  → offscreen document: getUserMedia({chromeMediaSource: "tab"})
  → AudioWorklet chuyển sang PCM Int16 16 kHz mono (hoặc Opus)
  → WebSocket streaming tới dịch vụ STT (Soniox / Gemini Live / OpenAI Realtime / server riêng)
  → nhận chữ tạm và chữ đã chốt, kèm bản dịch
  → content script vẽ phụ đề đè lên trang họp, hoặc hiện ở side panel
```

**Giới hạn chung của extension:** chỉ nghe được **tab Chrome**. Teams/Zoom bản desktop thì phải
nhờ `getDisplayMedia` như Interpreter: người dùng phải bấm chia sẻ màn hình và tích "chia sẻ âm thanh hệ thống"
mỗi lần họp. App desktop của mình nghe qua loopback nên không gặp giới hạn này.

## 3. Bài học áp dụng vào app

| Phát hiện | Áp dụng |
|---|---|
| 2/6 extension trả phí (Intercall, Interpreter) dùng **Soniox** bên dưới | Chứng thực lựa chọn Soniox. Nâng default lên `stt-rt-v6` ✅ |
| Interpreter bật `enable_speaker_diarization` và `enable_language_identification` | Đã bật. Phụ đề hiện `[S1]`, `[S2]` khi đổi người nói ✅ |
| Interpreter chỉnh `endpoint_sensitivity` / `endpoint_latency_adjustment_level` để ngắt câu nhanh hay chậm | Chỉnh được qua `soniox_extra` trong config |
| Gemini có model real-time riêng: **`gemini-3.5-live-translate-preview`** (Live API, WebSocket `BidiGenerateContent`, `translationConfig.targetLanguageCode`) | Gọi chat completion thường qua tunnel mất **77 s/câu**, không dùng được cho live. Muốn dùng Gemini thì phải gọi Live API (backlog) |
| Live Caption Translator hiện **bản dịch nháp** rồi sửa lại khi câu chốt | Engine Groq của mình đang chờ hết câu mới dịch. Có thể thêm bản nháp sau |
| Felo ghi đè WebRTC để có âm thanh **riêng từng người** | Hay nhưng mong manh (vỡ mỗi khi Meet/Teams cập nhật) và cần quyền trên mọi trang. Không áp dụng |

## 4. Rủi ro bảo mật khi cài extension của người khác

- Felo xin quyền `https://*/*` và `cookies`: đọc được nội dung **mọi trang** bạn mở.
- SonicMeet và Interpreter gửi analytics lên PostHog. Âm thanh họp đi qua server của bên thứ ba.
- Live Caption Translator chỉ gọi thẳng tới nhà cung cấp mà bạn nhập key, ít rủi ro nhất.
  Nếu muốn dùng extension có sẵn thay vì app, đây là lựa chọn nên thử.
