# Live Caption EN → VI

App Windows hiện phụ đề tiếng Anh + bản dịch tiếng Việt **trực tiếp** cho mọi cuộc họp
(Teams, Zoom, Google Meet, Lark, Webex, app hay trình duyệt đều được), vì app nghe thẳng
âm thanh đang phát ra loa/tai nghe của máy (WASAPI loopback). Không cần bot vào phòng họp,
không cần quyền admin của bên Singapore.

```
 Âm thanh họp ──► Loopback + AGC ──► gemini-3.5-transcribe-live ──► gemini-3.5-flash-lite (dịch) ──► Cửa sổ nổi
                  (audio.py)               (nghe + dịch cùng lúc)       (overlay.py)
                                                                        └─► transcripts/*.md
                                                                             └─► *.summary.md (biên bản VI)
```

## 1. Cài đặt (5 phút)

```powershell
cd tools\live-caption
pip install -r requirements.txt
pip install faster-whisper        # chỉ cần nếu dùng engine local hoặc --file
copy config.example.json config.json
```

Lấy API key cho engine bạn chọn, dán vào `config.json` hoặc đặt biến môi trường
(`GEMINI_API_KEY`, `SONIOX_API_KEY`, `GROQ_API_KEY`):

| Engine | Lấy key ở đâu | Chi phí | Ghi chú |
|---|---|---|---|
| **gemini-stable** (mặc định) | https://aistudio.google.com/apikey | Gói free dùng được nhưng có giới hạn (mục 6); gói trả phí: vài cent/giờ cho phần dịch | Chỉ dùng model **stable**. Chữ tiếng Anh hiện sau ~0.6 s, bản dịch ~1–3 s |
| **offline** | Không cần key | Miễn phí, **không gửi gì ra ngoài** | sherpa-onnx + Argos chạy trên máy. Nhanh (~1 s) nhưng nghe sai 23–33%, dịch kém (điểm 3/10). Chỉ dùng khi cuộc họp tuyệt đối không được gửi lên cloud |
| **gemini** | như trên | ~US$2.2/giờ | Model `live-translate-preview` (bản **preview**). Dịch kém hơn: "120 nghìn SGD" thành "120 SGD", "Changi project" thành "dự án thay đổi" |
| **soniox** | https://console.soniox.com | ~US$0.12–0.18/giờ | Có nhãn người nói `[S1]` |
| **groq** | https://console.groq.com/keys | Miễn phí, tối đa 8 giờ/ngày | Chữ hiện sau khi người nói ngừng 1–3 s |
| **local** | Không cần key | Miễn phí, chạy offline | Máy i5-3330 trễ 3–12 s, sai vài từ, chỉ để dự phòng |

**Chủ đề họp (template):** chọn ở màn hình chính (app nhớ cho lần sau) hoặc bấm Ctrl+K khi đang chạy.
- **Tự động:** app đếm từ khoá trong ~8 câu gần nhất rồi tự chọn IT / Kế toán / Thông thường (không tốn API).
- **IT / phần mềm:** giữ thuật ngữ IT tiếng Anh (deploy, staging, merge request…).
- **Kế toán / tài chính:** dùng thuật ngữ kế toán Việt (accrual = trích trước, reconciliation = đối chiếu…), giữ GST/SGD, số liệu chính xác.
- **Hội thoại thông thường:** dịch tự nhiên, chỉ giữ tên riêng.
Thêm chủ đề mới: thêm một mục vào `TOPICS` trong `live_caption/translate.py`.

**Mở app không có cửa sổ cmd:** double-click `run.bat`, hoặc chạy một lần `powershell -ExecutionPolicy Bypass -File make_shortcut.ps1`
để có shortcut "Live Caption" trên Desktop. Log và lỗi ghi vào `logs/live-caption.log`. Muốn xem log trực tiếp thì chạy
`python -m live_caption.launcher` trong cmd.

**Chuyển sang máy mới:** code (gồm mọi chỉnh sửa, cải tiến) nằm trên git. Model offline thì tải lại bằng nút trong app.
Riêng `config.json` (từ riêng Họp/Game, tuỳ chỉnh, key) không lên git: vào Cài đặt → **Xuất cài đặt…** ở máy cũ,
rồi **Nhập…** ở máy mới. Nếu chọn kèm key thì giữ file đó cẩn thận, đừng đưa lên git.

**Model offline** (không bắt buộc, khoảng 400 MB, không có trong git). Lần đầu mở app, màn hình chính hỏi
**Tải model offline** hoặc **Không tải, dùng Gemini**. Không tải thì app dịch hoàn toàn bằng Gemini (bản dịch
đầu chậm hơn khoảng 1 s, engine `offline` không dùng được). Đổi ý sau: Cài đặt → Tải…
Tải bằng dòng lệnh: `python -m live_caption.models`. Hoặc tải tay:

```powershell
pip install sherpa-onnx sentencepiece ctranslate2
cd models
curl -L -o en_vi.zip https://argos-net.com/v1/translate-en_vi-1_9.argosmodel
python -c "import zipfile; zipfile.ZipFile('en_vi.zip').extractall('argos_en_vi')"
curl -L -o zf.tar.bz2 https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-streaming-zipformer-en-2023-06-26.tar.bz2
tar xjf zf.tar.bz2
```

**Cách dịch của `gemini-stable` (chế độ lai, mặc định khi đã có model offline):**
- Trong lúc người ta đang nói: dòng tiếng Việt được dịch **offline** ngay trên máy, cập nhật khoảng mỗi 0.7 s.
- Khi người nói dứt câu: bản dịch offline hiện **sau ~1 s**. Sau đó Gemini dịch lại câu đó cho hay hơn và
  **thay vào đúng dòng đó** (sau 2–6 s, nếu còn quota).
- Đổi `"translator": "offline"` để không dùng Gemini cho phần dịch nữa: nhanh và riêng tư hơn, nhưng dịch kém hơn.

**Chọn chế độ khi mở** (double-click `run.bat` sẽ hỏi; hoặc dùng `run_meeting.bat` / `run_game.bat`):

| Chế độ | Dùng khi | Khác biệt |
|---|---|---|
| 🗣 **meeting** (họp / hội thoại) | Họp với đối tác, nghe người nói chuyện | Dịch lịch sự, giữ thuật ngữ IT, hiểu Singlish; dùng `vocabulary`; tạo biên bản khi tắt |
| 🎮 **game** | Chơi game hoặc xem cắt cảnh | Dịch kiểu phụ đề lời thoại, giữ xưng hô nhất quán và giọng điệu nhân vật; dùng `game_vocabulary` (tên nhân vật, địa danh); không tạo biên bản |

Đang chạy vẫn đổi được: **Ctrl+G** đổi chế độ, **Ctrl+M** đổi kiểu dịch tạm:
- Nhanh: ~0.9 s nhưng phần đuôi hay đổi chữ.
- Cân bằng: ~1.15 s.
- Ổn định: ~1.4 s, ít nhảy chữ.

## 2. Chạy

```powershell
python -m live_caption                 # dùng thật (engine trong config.json)
python -m live_caption --demo          # xem thử cửa sổ, không cần key
python -m live_caption --test-audio    # mở YouTube rồi xem có thanh mức âm không
python -m live_caption --file talk.mp4 # test bằng file audio/video thay cho loa
python -m live_caption --engine soniox
python -m live_caption --summarize transcripts\2026-12-02_0930.md   # làm lại biên bản
```
Hoặc double-click `run.bat`.

Phím tắt trên cửa sổ: `Ctrl +` / `Ctrl -` đổi cỡ chữ · `Ctrl+E` ẩn/hiện dòng tiếng Anh ·
`Ctrl+T` bật/tắt luôn-trên-cùng · `Ctrl+L` xoá màn hình · `Esc` thoát.

**Sau buổi họp:** transcript Anh + Việt được lưu vào `transcripts/YYYY-MM-DD_HHMM.md` (tự lưu mỗi 60 giây).
Khi đóng app, nếu `summarize_on_exit` đang bật thì app viết thêm `…summary.md`: biên bản tiếng Việt gồm
tóm tắt, quyết định, bảng action items (việc, ai, hạn) và câu hỏi còn mở.

**Mẹo:**
- Tắt nhạc và các tab khác đang phát tiếng khi họp, vì app nghe **mọi âm thanh** phát ra loa.
- Điền tên người, tên dự án và thuật ngữ vào `vocabulary` (cách nhau bằng dấu phẩy) để app nghe đúng hơn.

## 3. Research: các lựa chọn (12/2026)

> Phân tích code của 6 extension có sẵn (Live Caption Translator, Intercall, Interpreter, SonicMeet,
> TransLive, Felo) nằm ở [ANALYSIS.md](ANALYSIS.md).

### A. Dùng sẵn, không phải code

| Lựa chọn | Dịch sang tiếng Việt? | Chi phí | Nhận xét |
|---|---|---|---|
| Teams Premium, live translated captions | Có | ~US$10/user/tháng; **người tổ chức họp** phải có licence | Bên Singapore tổ chức họp thì mình không bật được |
| Google Meet translated captions | Có (một số cặp ngôn ngữ) | Cần Workspace bản Business Plus trở lên | Chỉ chạy trên Meet |
| Zoom translated captions | Có | Add-on trả phí, chủ phòng bật | Chỉ chạy trên Zoom |
| Chrome Live Caption + "Translate captions" | Chưa xác nhận có tiếng Việt, cần tự kiểm tra trong Settings › Accessibility › Captions | Miễn phí | Chỉ nghe được âm thanh trong Chrome; Teams/Zoom bản desktop thì không |
| Windows 11 Live Captions | Chỉ dịch **sang tiếng Anh**, cần máy Copilot+ | Miễn phí | Không dùng được cho EN→VI |
| Otter / Fireflies / tl;dv | Dịch sau buổi họp, không có real-time tiếng Việt | US$10–20/tháng | Bot vào phòng, bên kia nhìn thấy |

→ Không có lựa chọn miễn phí nào dùng được cho **mọi app họp** và dịch **EN→VI real-time**.
Đó là lý do làm app riêng.

### B. Làm app riêng: so sánh engine nhận giọng nói

| Engine | Kiểu | Độ trễ | Giá | Giọng Singapore | Có trong app |
|---|---|---|---|---|---|
| **Groq Whisper large-v3-turbo** | Gửi từng câu | 1–3 s sau khi người nói ngừng | **Free**: 20 req/phút, 8 h/ngày | Tốt | ✅ `groq` |
| **Soniox real-time** | Streaming, tự dịch luôn | <1 s, chữ hiện ngay khi đang nói | ~$0.12/h STT, ~$0.18/h kèm dịch | Tốt, nhận được câu trộn Anh/Hoa/Mã | ✅ `soniox` |
| Deepgram Nova-3 | Streaming | <1 s | $200 credit miễn phí (~400 h), sau đó ~$0.29–0.46/h | Tốt | Thêm sau nếu cần |
| Azure Speech Translation | Streaming, tự dịch | <1 s | 5 h/tháng free, sau đó ~$2.5/h | Tốt | Đắt hơn |
| Whisper chạy local (faster-whisper) | Trên máy | Chậm | Free, offline | Tốt | ❌ Máy i5-3330 không GPU, không chạy kịp real-time |

### C. Extension Chrome hay app desktop?
- Extension chỉ bắt được âm thanh của **tab** trình duyệt, nên không dùng được với Teams/Zoom bản desktop,
  mà Chrome Web Store còn có quy định riêng cho extension ghi âm.
- **App desktop với loopback** dùng được với mọi app → chọn hướng này.

## 4. Kế hoạch triển khai

| Giai đoạn | Nội dung | Trạng thái |
|---|---|---|
| 0. Research | So sánh các option (mục 3) và phân tích 6 extension có sẵn ([ANALYSIS.md](ANALYSIS.md)) | ✅ |
| 1. MVP | Bắt loopback, cửa sổ nổi, lưu transcript, engine groq/soniox/local | ✅ |
| 2. Gemini Live (preview) | Nghe + dịch streaming | ✅, nay là engine phụ |
| 3. Biên bản | Tóm tắt + action items tiếng Việt sau họp | ✅ |
| 4. Chuyển sang model stable | `gemini-stable`: transcribe-live + flash-lite, app tự quản lý lượt nói, AGC, quota, dự phòng song song | ✅, đã test với 8 bài (mục 5) |
| 5. Dùng thử họp thật | Họp với bên Singapore, bổ sung `vocabulary`; **nên bật billing** trước (mục 6) | ⏭ Bạn làm |
| 6. Tuỳ chọn | Bắt thêm mic để có cả lời của mình · đóng gói `.exe` | Backlog |

## 5. Kết quả test (02/12/2026): engine `gemini-stable`

8 bài test, phát theo đúng tốc độ thật vào app.
- **4 buổi họp mô phỏng** bằng 2 giọng TTS (nam và nữ), có kịch bản gốc để so.
- **4 đoạn video YouTube thật**, mỗi đoạn 2.5–3 phút, so với phụ đề tự động của YouTube. Bản phụ đề này cũng có lỗi, nên WER chỉ mang tính tương đối.
- Điểm dịch do Gemini chấm (đúng nghĩa / tự nhiên, thang 10).

| Bài test | Tỉ lệ nghe sai (WER) | Chữ EN hiện sau | Điểm dịch |
|---|---|---|---|
| A. Standup 2 người, có Singlish ("can or not", "jialat") | 6% | 0.6 s | 9/8 |
| B. Một người nói liền 40 giây, nói nhanh | 0.6% | 0.6 s | 8/9 |
| C. Như A, nhưng chất lượng điện thoại: nhỏ tiếng, băng tần hẹp, có tiếng ồn | 10% | 0.6 s | 9/8 |
| D. Họp khách hàng: ngày, tiền, giờ, tên riêng | 1.7% | 0.5 s | 9/9 |
| V1. Straits Times: kỹ sư Singapore nói về lương ngành IT | 3% | 0.6 s | 8/9 |
| V2. Podcast tech Singapore, 2 người | 11% | 0.5 s | 8/9 |
| V3. Video luyện nghe "daily stand-up meeting" | 3% | 0.6 s | 8/9 |
| V4. Hài Singlish nặng, xen tiếng Nhật | 19% | 0.7 s | 6/7 |

**Lỗi tìm ra khi test, đã sửa:**
- **Mất chữ đầu của người nói sau** ("Yes, can hear you"). Server chờ ~1.1 s mới đóng lượt nói. Nay app tự đóng/mở lượt (`gemini_vad_mode: client`) và chờ server xác nhận trước khi mở lượt mới.
- **Câu chốt của server bị cắt mất câu đầu hoặc câu cuối.** App lấy bản đầy đủ hơn giữa câu chốt và chữ tạm.
- **Gọi điện nhỏ tiếng và ồn: mất 70% nội dung**, vì server không nhận ra là có người nói. Đã thêm tự cân bằng âm lượng (AGC) và để app tự quản lý lượt nói: WER từ 74% còn 10%.
  Video thật V1 cũng nhỏ tiếng y như vậy.
- **Dịch chậm hoặc hỏng khi model bận.** Thêm "dự phòng song song": sau 1.5 s chưa có kết quả thì hỏi thêm model thứ hai; sau 3.5 s vẫn chưa có thì dùng Google.
- **Prompt dịch tự thêm chữ** ("staging và UAT", "email") vào câu bị cắt dở. Đã sửa prompt, và thêm nghĩa của các từ Singlish (shiok, jialat, sian, paiseh…).

**Giới hạn còn lại:**
- Tên riêng lạ (Lily, Ashanti, Triusen) hay bị nghe sai → điền vào `vocabulary`.
- Singlish rất nặng hoặc câu xen ngôn ngữ khác: WER khoảng 19%.
- Câu dài không ngừng nghỉ bị cắt mỗi tối đa 15 s nên bản dịch đi theo từng khúc. Trong lúc nói, bản dịch tạm vẫn cập nhật khoảng mỗi 1.5 s (khi còn quota).

### Đo lại tốc độ sau khi chuyển sang dịch lai (02/12/2026 chiều)

Người dùng gặp tình trạng bản dịch trễ khoảng 10 s khi xem video nói liên tục. Nguyên nhân: app chờ hết lượt nói
mới dịch, cộng thêm việc hết quota gói free nên phần dịch tạm bị tắt.

| | Trước | Sau (lai) |
|---|---|---|
| Kịch bản A: bản dịch hiện sau khi dứt câu | ~5.7 s | **1.1 s** (bản Gemini thay vào sau 2.2 s) |
| Video V1 nói liên tục: khoảng cách giữa các lần dòng VI được cập nhật | có lúc 10–15 s | **trung bình 0.7 s**, 90% dưới 1 s, lâu nhất 3 s |
| Điểm dịch V1 | 8/9 (khi còn quota) | 7/8 (hôm đó gói free hay lỗi 503 nên 10/23 câu giữ bản offline) |

Phần dịch offline (Argos) mất 0.15–0.2 s mỗi câu trên i5-3330. Thuật ngữ IT và các từ trong `vocabulary` được giữ nguyên tiếng Anh.

## 6. Lưu ý

- **Key Gemini hiện đang ở gói FREE.** Đã đo được các giới hạn sau:
  - `gemini-3.5-flash-lite` (dịch): 15 lần/phút và **500 lần/ngày**. Một giờ họp nói nhiều có thể cần 600–900 lần.
    Hết quota thì app tự chuyển sang `gemini-3.1-flash-lite`, rồi Google (dịch kém thuật ngữ: "blockers" thành "chất chặn").
  - `gemini-3.5-flash` (biên bản): **20 lần/ngày**.
  - **Quyền riêng tư:** ở gói free, Google được dùng nội dung gửi lên (audio, transcript) để cải thiện sản phẩm, và người
    của Google có thể đọc nội dung đó (Gemini API Additional Terms). **Nên bật billing** trong AI Studio trước khi dùng
    cho họp với đối tác. Bật xong thì dữ liệu không bị dùng để train, quota lớn hơn nhiều, và phần dịch chỉ tốn vài cent/giờ.
- **Báo cho người tham gia biết** khi bạn lưu transcript, nhất là với đối tác bên ngoài.
  Audio được gửi tới Google (Gemini), Soniox hoặc Groq để xử lý, nên đừng dùng cho cuộc họp có NDA cấm gửi dữ liệu ra ngoài.
- Tên model có thể bị nhà cung cấp đổi. Nếu báo lỗi model, kiểm tra danh sách model của nhà cung cấp rồi sửa
  `gemini_model`, `gemini_summary_model`, `soniox_model`, `groq_stt_model` trong `config.json`.
- Có tiếng nhưng không ra chữ: chạy `--test-audio`. Nếu mức âm luôn bằng 0 thì chọn đúng loa bằng
  `--list-devices` và `--device "Tên loa"`. Nếu nhạc nền làm app bắt nhầm thì tăng `vad_threshold`.
