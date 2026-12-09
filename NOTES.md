# Ghi chú tiến độ (cập nhật 2026-12-02 chiều)

## Trạng thái
- Engine mặc định: **`gemini-stable`**, chỉ dùng model stable:
  - Nghe: `gemini-3.5-transcribe-live` qua Live API.
  - Dịch: `gemini-3.5-flash-lite` → `gemini-3.1-flash-lite` → Google.
  - Biên bản: `gemini-3.5-flash` → flash-lite.
- Engine `gemini` (live-translate-**preview**) vẫn còn, làm phương án phụ.
- Kết quả test với 8 bài (4 mô phỏng, 4 video YouTube thật): xem README mục 5. Bộ test nằm trong `tests/`.

## Hiểu biết quan trọng về transcribe-live (đã kiểm chứng)
- Server gửi `interimInputTranscription` (chữ tạm, cộng dồn) và `inputTranscription` (câu chốt).
  Câu chốt đôi khi **bị cắt mất câu đầu hoặc câu cuối**, nên app lấy bản dài hơn giữa câu chốt và chữ tạm.
- Bộ phát hiện giọng nói của server: (1) chờ ~1.1 s mới đóng lượt nên mất chữ đầu của người nói sau;
  (2) **không nhận ra** giọng nhỏ, nhiễu kiểu điện thoại.
  → App tự quản lý lượt nói (`gemini_vad_mode: client`, `automaticActivityDetection.disabled`).
  **Phải chờ server báo ACTIVITY_END rồi mới gửi activityStart**, nếu không server bỏ qua lệnh Start và mất câu kế tiếp.
- AGC (`audio.AutoGain`) cần cho cuộc gọi nhỏ tiếng. Video thật V1 cũng nhỏ tiếng như vậy.

## Key Gemini: gói FREE
- Giới hạn của `gemini-3.5-flash-lite`: 15 lần/phút, 500 lần/ngày. `gemini-3.5-flash`: 20 lần/ngày.
  `gemini-3.1-flash-lite` có tốc độ thất thường (0.6 s đến hơn 30 s) nên translator gửi dự phòng song song (1.5 s / 3.5 s).
- Ngày 02/12, các bài test đã dùng hết quota trong ngày của 3.5-flash-lite và 3.5-flash.
  Vì vậy kết quả dịch cuối ngày có nhiều câu phải dùng Google.
- Ở gói free, Google được dùng dữ liệu gửi lên → đã khuyên người dùng bật billing trước khi họp với đối tác.

## Dịch lai offline + Gemini (thêm 02/12 chiều)
- Người dùng than bản dịch trễ khoảng 10 s, và hỏi có cách offline không.
- Đã thêm `ArgosTranslator`: offline, khoảng 0.2 s mỗi câu, giữ thuật ngữ bằng placeholder `<n>`.
  Model dịch hay làm rơi số trong placeholder thành `<>`, nên app điền lại theo thứ tự.
- `gemini-stable` giờ chạy lai:
  - Dịch tạm offline mỗi 0.6 s trong lúc đang nói.
  - Câu chốt hiện ngay bằng sự kiện `vi_line(id, text)`, rồi Gemini thay vào cùng id
    (hedge 2.5 s, bỏ cuộc sau 8 s).
  - Luồng offline và luồng Gemini tách riêng, để Gemini chậm không chặn câu kế tiếp.
- Thêm engine `offline` (sherpa-onnx zipformer + Argos). Chất lượng kém: WER 33%, điểm dịch 3/2.
  Chỉ dùng khi cần riêng tư tuyệt đối.
- Đã thử nhận giọng nói offline bằng sherpa: WER 23–33%, chỉ tốn 15% CPU, không có dấu câu. Kém xa Gemini (2–10%).

## Độ mượt + chống mất chữ (02/12 chiều, test với video người dùng đưa: Eminem "Rap God", 5.6 từ/s)
- Nhạc hoặc nói liền làm lượt nói kéo 30 s. Server reset chữ tạm mà không gửi câu chốt nên mất 133 từ:
  WER 69%, cả 150 s chỉ có 2 câu chốt.
  → Cắt lượt ở chỗ âm lượng trầm xuống sau 7 s (`max_turn_ms`), tối đa 12 s (`hard_turn_ms`).
  → Phát hiện reset chữ tạm (`_is_reset`) thì chốt luôn phần cũ (`_commit`); nếu câu chốt của server lặp lại phần đó thì cắt bỏ (`_drop_committed`).
  Kết quả: WER 34%, 20 câu chốt.
- Overlay hiện chữ dần từng từ (`TICK_MS` 60): chữ tạm hiện từng từ thay vì nhảy cụm 2–7 từ mỗi 0.5 s.
  So sánh bỏ qua dấu câu và hoa/thường để không chớp khi server sửa dấu.
- Dịch tạm offline theo câu, có bộ nhớ đệm (`_fast_by_sentence`): câu đã xong giữ nguyên bản dịch, chỉ dịch lại câu đang nói.
  Chu kỳ cập nhật 0.4 s.
- Argos: bỏ tiểu từ Singlish trước khi dịch; sửa placeholder bị biến dạng (`"0"`, `<0`, `<h`);
  thêm bug/ticket/task/deadline/release vào danh sách giữ nguyên.
- Đo bằng `tests/uxeval.py`:
  - A: từ hiện sau 0.75 s; dòng VI cập nhật mỗi 0.5 s; bản dịch hiện 0.22 s sau khi chốt câu.
  - V1: từ hiện sau 0.56 s; VI mỗi 0.51 s.
- Lưu ý khi sửa code bằng Bash heredoc trên máy này: `\\` bị gộp thành `\` (đã làm hỏng `\n`, `\b`).
  Với regex hoặc escape thì dùng Edit tool.

## 9router (Google AI Plus qua Antigravity), thêm 02/12 chiều
- 9router chạy trên máy ở `http://127.0.0.1:20128/v1` (định dạng OpenAI).
  Key lưu trong `config.json` (`router_api_key`), hoặc đặt qua env `ROUTER_API_KEY`.
- Với tài khoản AI Plus, chỉ `ag/gemini-4-hydrogen` chạy được. Các model `ag/*` khác báo 404.
- **Biên bản**: gọi router trước (`router_summary_model`), lỗi thì quay về key Gemini. Mất khoảng 10–14 s, chất lượng tốt.
- **Dịch**: `router:ag/gemini-4-hydrogen` đứng cuối `gemini_translate_models`.
  Translator chỉ gửi tới 2 model còn quota, nên router chỉ được dùng khi một model Gemini đã hết quota.
  Mỗi câu mất 4–18 s (trung vị 6.8 s), vượt mốc bỏ cuộc 8 s khá thường xuyên, khi đó app giữ bản Argos.
- STT live **không** đi qua router được: router không proxy Live API. STT của router chỉ nhận file và dùng key Gemini thường.
- Rủi ro: Google đang khóa tài khoản dùng Antigravity qua proxy (issue decolua/9router#5695).
  Nội dung họp sẽ đi qua tài khoản Google cá nhân.
- Bản sao lưu file trước khi sửa nằm trong scratchpad của session đã sửa.

## Tiếng Trung, chữ bị cắt, độ trễ < 1 s (02/12 tối, video "Let It Go" người dùng đưa)
- Tiếng Trung xuất hiện vì transcribe-live tự đoán ngôn ngữ (với bài hát thì đoán nhầm).
  → `inputAudioTranscription.languageCodes` (`gemini_language_codes`, mặc định `["en-US"]`).
  Thêm bộ lọc `_clean` phía app: bỏ ký tự CJK khi nguồn là tiếng Anh, bỏ dòng rác như "_ _ _".
- Chữ bị cắt ở mép phải: ô Text mặc định rộng 80 ký tự, rộng hơn cửa sổ hẹp, nên chữ mới rơi ra ngoài.
  Người dùng tưởng là trễ 3 s. → `width=1`, ô chữ co theo cửa sổ.
- Cuộn chuột để đọc lại (giữ khoảng 30k ký tự). Khi đang xem lại thì không tự nhảy xuống cuối;
  phím End hoặc cuộn xuống đáy để chạy tiếp. Vị trí được giữ theo chỉ số dòng, không theo tỉ lệ.
- Đo qua đường âm thanh thật (phát vào VB-Cable "CABLE Input", app bắt loopback; `CABLE=1 python uxeval.py …`):
  - A: từ hiện sau 0.83 s.
  - Let It Go: từ hiện sau 0.70 s (p90 1.6 s); dòng VI theo sau thêm 0.14 s.
  - Phần trễ còn lại nằm ở server Gemini (chữ tạm gửi về mỗi ~0.5 s).
- 9router (`ag/gemini-4-hydrogen`) đã kiểm tra: dịch ~5 s/câu, chất lượng tốt; biên bản 12 s.

## Chống "nhảy" bản dịch (02/12 tối, bài "The Other Side of Paradise" người dùng đưa)
- Trước khi sửa: mỗi từ mới làm cả câu bị dịch lại, 2–6 từ đổi mỗi lần cập nhật.
  Ngoài ra mỗi câu đổi chữ 2 lần (bản offline rồi bản Gemini), và câu bị cắt dở thì dịch sai.
- Dòng tạm giờ dịch theo **cụm đóng băng**: một cụm (dấu câu, ≥6 từ, hoặc ngưng 0.7 s) được dịch một lần,
  không bao giờ đổi nữa; tiếng Việt chỉ dài thêm ở cuối.
- Câu chốt: chờ Gemini tối đa `gemini_hold_s` (1.0 s) rồi mới hiện bản offline (`_show_line`).
  Dòng tạm được giữ tới khi dòng chốt của nó hiện ra, nên không có lúc trống.
- Đuôi câu cụt (≤8 từ, chưa có dấu chấm) được giữ lại (`_carry`) để ghép với câu sau.
  Nếu sau 2.5 s không có câu sau thì dịch luôn.
- Argos: bỏ ký hiệu ♪.
- Kết quả:
  - A: dòng tạm viết lại 0 từ; 12/15 câu không đổi sau khi hiện; điểm dịch 9/9; VI cập nhật mỗi 1.35 s.
  - Bài hát: 0/9 câu đổi; điểm dịch 5/4 vì phần nghe sai lời do có nhạc.
- Đánh đổi: VI cập nhật thưa hơn (0.5 s lên khoảng 1.3 s) để không còn nhảy chữ.

## Mục tiêu dưới 1 s (02/12 tối)
- Thêm **đuôi sống** (`vi_tail`): những từ chưa vào cụm đóng băng được dịch offline ở mỗi lần cập nhật
  (khoảng 0.1 s) và hiện màu mờ ở cuối dòng. Chỉ phần đuôi đổi, phần cụm vẫn đứng yên.
- Sự kiện `vi_cover(utt, n)` để đo; `uxeval.py` báo `vi_catch_up` = sau bao lâu tiếng Việt phủ kịp n từ tiếng Anh.
- Đo qua VB-Cable:
  - A: EN 0.86 s + VI catch-up 0.09 s → **VI ≈ 0.95 s** (trung vị).
  - V1: EN 0.87 s + 0.11 s → **≈ 0.98 s**. p90 khoảng 1.4–1.9 s.
- Giới hạn: server gửi chữ tạm theo nhịp cố định ~0.48 s, dù gửi gói 100, 50 hay 20 ms (đã thử).
  Giảm bộ đệm WASAPI xuống 20 ms không giúp gì, đã hoàn tác.
- Engine offline (sherpa) cũng không nhanh hơn: EN 0.8 s, WER 30%.
- Muốn trễ thấp hơn hẳn (khoảng 0.3 s) thì phải đổi dịch vụ nghe: Soniox hoặc Deepgram streaming (trả phí). App đã có engine soniox.

## Research hệ thống live caption + chế độ game (02/12 tối)
Nguồn: Whisper-Streaming (local agreement LA-2), Google re-translation (mask-k, normalized erasure),
OBS LocalVocal (Whisper + CTranslate2 M2M100), Translumo / LunaTranslator (dịch game bằng OCR chữ trên màn hình).
- **Model dịch offline** (đo trên i5-3330, 13 câu, Gemini chấm):
  - Argos: 0.17 s/câu, 7/6.
  - M2M100-418M: 1.06 s, 5/4.
  - NLLB-600M: 1.46 s, 8/7, giấy phép CC-BY-NC (không dùng thương mại).
  → Giữ Argos. Đã xoá 2 model kia.
- **Đuôi tiếng Việt**: đo bằng normalized erasure (NE, `tests/flicker.py`) và độ trễ từng từ (`vi_word_lag` trong uxeval):

  | Cách hiện đuôi | Nói → VI (p50) | NE |
  |---|---|---|
  | full | 0.87 s | 1.76 |
  | mask-4 | 1.15 s | 0.68 |
  | agreement | 1.42 s | 0.33 |

  Agreement phía tiếng Anh (`en_agree`) không có lợi nên tắt.
  → `caption_style` fast / balanced / steady, đổi bằng **Ctrl+M** khi đang chạy. Mặc định fast.
- **Chế độ** `--mode meeting|game`; `run.bat` hỏi khi mở; `run_game.bat` / `run_meeting.bat`; **Ctrl+G** đổi khi đang chạy.
  - Game: prompt `GAME_PROMPT` (xưng hô nhất quán, giữ giọng điệu, 6 câu ngữ cảnh), dùng `game_vocabulary`, không làm biên bản.
  - Test game (giọng thật trong cắt cảnh, `tests` G1/G2):
    - Cyberpunk 2077: điểm dịch 5/4 → **7/6**, VI p50 0.68 s.
    - Witcher 3 (Spirit Tree): 4/3 → 4/5. Phần nghe sai 50% vì giọng bị biến âm và có nhạc, phần dịch không cứu được.
- Ý tưởng chưa làm: OCR phụ đề game (kiểu Translumo) cho game có sẵn phụ đề tiếng Anh. Chính xác hơn nghe audio nhưng cần cửa sổ borderless.

## Độ trễ thật < 1 s — đang làm dở (dừng tối 02/12, người dùng hẹn mai làm tiếp)
- Đã sửa cách đo: tính từ lúc **nói xong** từng từ (mốc thời gian từng từ của phụ đề YouTube; lúc nói xong = lúc từ kế tiếp bắt đầu,
  tối đa +0.6 s). Số liệu cũ đo từ lúc bắt đầu từ nên bị đội lên.
  `uxeval.py` có thêm `vi_word_lag` và `word_detail`. Phải chạy lại `prep_video.py` để có `words` trong ref.
- Qua VB-Cable, sau khi thêm dịch đuôi song song (`_fast_pool`, Argos `inter_threads=2`):

  | Đoạn | EN p50 / p90 | VI p50 / p90 |
  |---|---|---|
  | V1 | 0.55 / 0.86 s | 0.71 / 1.14 s |
  | V3 | 0.67 / 0.91 s | 0.81 / 1.09 s |
  | G1 game | 0.72 / 1.17 s | 0.90 / 1.53 s |

  Mỗi lần chạy lệch nhau khoảng ±0.15 s. Có một lần V1 đo được EN p90 0.73, VI p90 0.93.
- Hướng đang làm: **2 phiên song song** (`dual_session`, `_session` / `_shadow` / `_on_shadow_interim` trong engine_gemini_stable).
  - Phiên phụ mở lượt muộn hơn `dual_offset_s` (0.24 s), nên chữ tạm về xen kẽ.
  - Probe (`scratchpad/dualprobe.py`): khoảng cách giữa các lần cập nhật giảm từ 0.49 s xuống **0.21 s**.
  - Code đã viết và biên dịch được, nhưng **CHƯA test trong app**. Mặc định đang TẮT (`dual_session: false`).
  - Mai: bật bằng `dual_session=true`, chạy `CABLE=1 python tests/uxeval.py gemini-stable V1_straits_engineers dual_session=true`
    (cả V3 và G1), so p90 với bảng trên. Kiểm tra WER không tăng, không lặp chữ.
    Nếu đạt thì bật mặc định và ghi chú rằng phần nghe tốn gấp đôi quota.
- File test (wav, ref) nằm trong scratchpad của session (`scratchpad/sim`), có thể đã bị xoá.
  Tạo lại bằng `tests/build.py` (kịch bản TTS) và `tests/prep_video.py` / `prep_manual.py` (video: CGigQNBNhUE V1, MsxcpZr1LpM V3, KveDDLs-F8U G1).
  Cần copy `prep_video.py` bản mới (có `word_ends`) vào `tests/`.

### Kết quả test `dual_session` (03/12) — KHÔNG dùng
- V1 qua VB-Cable, `dual_session=true`:
  - EN p50/p90 0.80/1.18 s (bản 1 phiên: 0.55/0.86).
  - VI p50/p90 1.00/1.93 s.
  - **WER 10.8%** (bản 1 phiên: 3.3%). Nhịp cập nhật vẫn 0.49 s.
- Trace (`scratchpad/dualdebug.py`, 60 s): chữ tạm của phiên phụ được nhận 40 lần, "không dài hơn" 60 lần, không khớp 10 lần.
  Khi gửi bù audio dồn một lúc, 2 phiên lại về cùng pha, nên phiên phụ hiếm khi đi trước. Phiên chính còn chậm và sai thêm.
- Giữ `dual_session` mặc định false. Code còn đó nếu sau này muốn thử offset khác.
- Kết luận về mục tiêu < 1 s:
  - Với Gemini transcribe-live, giới hạn thực tế là EN p90 ≈ 0.9 s, VI p90 ≈ 1.1 s.
  - Muốn chắc chắn dưới 1 s ở p90 thì phải dùng dịch vụ STT streaming từng chữ như Soniox hoặc Deepgram (engine soniox đã có, cần key).
  - DeepSeek chỉ có model text nên không giúp phần nghe. Thay phần dịch bằng DeepSeek cũng không nhanh hơn: phần dịch tức thì đang chạy offline 0.15 s.

### Cắt độ trễ dịch tạm (03/12)
- Thay vòng lặp 50 ms bằng sự kiện (`_interim_evt`) để dịch ngay khi có chữ mới. Phần đuôi dịch với beam=1 (110 ms so với 132 ms).
- VB-Cable:
  - V1: EN p90 0.97, VI p50/p90 0.73/1.21.
  - V3: EN p90 0.99, VI 0.77/1.12.
  - Độ trễ tiếng Việt đuổi theo tiếng Anh: p50 0.06 s (trước 0.10 s), p90 0.3–0.4 s.
- Hôm nay chữ tiếng Anh từ server chậm hơn hôm qua (p90 0.97–0.99 so với 0.86–0.91). Phần nghe đã chạm hoặc vượt 1 s ở p90,
  nên tiếng Việt không thể chắc chắn dưới 1 s với Gemini. Cần STT streaming (Soniox / Deepgram, cần key người dùng).

### Quyết định của người dùng (03/12)
Giữ Gemini, chấp nhận độ trễ hiện tại:
- Một nửa số từ có tiếng Việt dưới 0.8 s; 10% chậm nhất khoảng 1.1–1.2 s.
- Không đổi sang Soniox / Deepgram, không cần key mới. Mục tiêu "dưới 1 s" khép lại ở mức này.

## Độ chính xác + 9router bị chặn (03/12)
- **9router / Antigravity bị chặn**: `[403] ... reset after 1m` cho tài khoản AI Plus.
  Người dùng quyết giữ cách cũ, nên đã gỡ `router:ag/gemini-4-hydrogen` khỏi `gemini_translate_models`
  và xoá `router_summary_model` khỏi config.json. `router_api_key` vẫn giữ.
- **Lượt nghe thứ 2** (`second_pass`, mặc định bật): audio của mỗi lượt nói được nghe lại bằng model text kèm danh sách tên riêng.
  Sửa dòng EN (`en_fix`) và dịch lại dòng VI.
  - Nghe lại cửa sổ gồm lượt hiện tại và các lượt trước (`second_pass_turns`, mặc định 2), rồi căn chữ
    bằng `_tail_after` để lấy đúng phần của lượt hiện tại.
  - Chỉ sửa khi độ dài hợp lý (0.5–2 lần) và bỏ qua lượt bị chốt sớm.
  - Kết quả của mỗi lượt được ghi bằng sự kiện `second_pass` (fixed / same / no answer / ...).
- **Đo độ chính xác** (bộ so sánh `tests/eval.py` coi các cách viết tương đương là giống nhau, bỏ tiếng ừ/à, bỏ chú thích trong ngoặc, xử lý dấu nháy cong):
  - Nghe lại cả đoạn một lần trên các kịch bản có lời gốc: A 100%, B 99.4%, C 100%, D 100%.
  - Trong app (nghe lại từng lượt): A từ 97.7% lên 98.5% (còn sai "wah", "jialat"; đã thêm từ Singlish vào prompt).
  - IELTS (playlist người dùng gửi): phụ đề người làm bỏ sót câu hỏi và từ đệm, nên dùng bản tham chiếu từng chữ
    tạo bằng `scratchpad/goldref.py` (nghe lại cả đoạn).
    - Band 8: trực tiếp 95.9%, lượt 2 từng lượt 96.6%.
    - Band 6.5: trực tiếp 96.2%; cửa sổ 2 lượt **98.5%**; cửa sổ 3 lượt **98.7%** (VI p50/p90 0.39/0.92 s).
  - Lần chạy lại có 24/33 lượt bị bỏ vì chạm giới hạn 15 lần/phút (lượt 2 và phần dịch dùng chung `3.1-flash-lite`).
    → Lượt 2 giờ dùng `gemini-flash-lite-latest` trước vì có quota riêng. **Chưa test lại sau thay đổi này.**
- Chiều 03/12: mọi model Gemini nghe được audio đều không dùng được với key này.
  `3.1-flash-lite`, `flash-lite-latest` và `omni` hết quota ngày (`flash-lite-latest` dùng chung quota với `3.5-flash-lite`);
  `3.5-flash`, `3.6-flash` và `flash-latest` báo 503; `3.7-flash` và `3.8-flash` không trả lời.
  → Đã viết sẵn lượt 2 dùng **Groq Whisper** (`groq:whisper-large-v3-turbo`, đứng đầu `second_pass_models`, chỉ dùng khi có `groq_api_key`).
  Request đã kiểm tra với key giả (401). Đang chờ người dùng tạo key Groq để test.
- **Deepgram (03/12, key trong config `deepgram_api_key`)**:
  - Lượt 2 dùng `deepgram:nova-3` (đứng đầu `second_pass_models`, có `keyterm` từ danh sách tên riêng).
  - **Transcript chính xác cuối buổi** (`accurate.py`): engine ghi audio vào `transcripts/.recording_*.pcm`.
    Khi tắt app, cả file được gửi cho Deepgram (paragraphs + diarize = tách người nói), dịch, rồi ghi `*.accurate.md`.
    Biên bản lấy từ bản này; file ghi âm tạm bị xoá.
    `app.main` chờ việc này xong trước khi thoát (thread pool của translator từ chối nhận việc khi Python đang tắt, khiến phần VI ra rỗng).
  - Kết quả:
    - Deepgram nghe nguyên đoạn: A 99.2%, B 99.4%, C 99.2%, IELTS 6.5 99.2%; D 97.4% (do cách viết ngày/tiền); IELTS 8 95.9% (so với tham chiếu do Gemini tạo).
    - **Chạy GUI e2e kịch bản A: transcript trực tiếp 99.2%, transcript chính xác 99.2%, tách đúng 2 người nói.** Lỗi còn lại: "Wah" → "What?".
    - Trong app, IELTS 6.5 với lượt 2 Deepgram (cửa sổ 3 lượt): 96.7%, vì lượt 2 chỉ nghe được cửa sổ ngắn.
  - Bộ so sánh `tests/eval.py`: chuẩn hoá ngày tháng, tiền (S$, SGD), viết tắt (they're = they are), một số cách viết tên.
- **Engine `deepgram` (03/12)**: Deepgram nova-3 streaming cho phần nghe trực tiếp (`engine_deepgram.py`).
  Dùng chữ tạm theo từng từ; chốt câu bằng `speech_final` / `UtteranceEnd`; tên riêng qua `keyterm`.
  Phần dịch, lượt 2 và transcript chính xác dùng chung với gemini-stable.
- **Sửa cuốn chiếu** (lượt 2):
  - Nghe lại khoảng 45 s gần nhất (tối đa 6 lượt) và sửa mọi câu trong cửa sổ (`_split_by_lines`).
  - Không sửa câu đầu cửa sổ khi cửa sổ bắt đầu giữa mạch nói (Deepgram cắt mất chữ đầu).
  - Câu cũ chỉ đổi khi 2 cửa sổ liên tiếp đồng ý; mỗi câu xem lại tối đa 3 lần (trước đó có câu bị sửa qua lại 5 lần).
- **So sánh trên IELTS 6.5** (tham chiếu từng chữ), cả hai dùng lượt 2 Deepgram:

  | Engine | Trực tiếp | Sau lượt 2 | EN p50/p90 | VI p50/p90 |
  |---|---|---|---|---|
  | Gemini | 96.0% | 97.2% | 0.33/0.77 s | 0.43/0.95 s |
  | Deepgram | 96.5% | **99.0%** | 0.33/0.96 s | 0.45/1.18 s |

  Kịch bản A với Deepgram: trực tiếp 98.5%, **99.2%** sau lượt 2.
  → **config.json đặt `engine: deepgram`**. Muốn nhanh hơn khoảng 0.2 s ở p90 thì dùng `--engine gemini-stable`.
- Chi phí Deepgram, ước lượng chưa đo: streaming khoảng $0.46/giờ. Lượt 2 gửi lại tới 45 s audio cho mỗi lượt nói, nên khoảng $2–3/giờ.
  Credit $200 đủ cho khoảng 60 giờ họp.
- **Sửa lỗi chép trùng ở lượt 2** (03/12, phát hiện khi chạy playlist IELTS): audio của câu mới nhất có lẫn vài chữ đầu câu sau.
  `_split_by_lines` giờ bỏ chữ dư sau chữ khớp cuối cùng, nhưng giữ đúng số chữ cuối đã sửa.
  Video nJJy: trước khi sửa lượt 2 làm tụt 96.9% → 93.8%; sau khi sửa tăng 96.9% → 97.5% (so với phụ đề).
- **Playlist IELTS**: đã chạy 31/43 video thì người dùng dừng để test video khác.
  Script `scratchpad/sim/batch_ielts.py` chạy tiếp được (bỏ qua video đã xong). Chấm điểm bằng `dg_ref_score.py`, phân tích lỗi bằng `error_report.py`.
- **Podcast C1** (-FRvSfMoNJw, phút 1–4), tham chiếu là Deepgram nghe nguyên đoạn (`prep_dgref.py`):
  - Người nói gần như không ngắt hơi, nên Deepgram không gửi `speech_final` suốt 40 s. Dòng VI tạm phình to và bị dịch lại từ đầu: VI p90 3.15 s.
  - → Engine Deepgram tự chốt câu từ các mảnh `is_final` khi ≥12 từ có dấu câu, hoặc ≥25 từ (`deepgram_max_words`).
  - Sau khi sửa: **99.8%** sau lượt 2 (trực tiếp 98.9%); EN p50/p90 0.50/0.92 s; **VI 0.63/1.08 s**.
- **Podcast 1 giờ, 5 đoạn 12 phút chạy song song** (03/12):
  - Trực tiếp 98.7%, **sau lượt 2 đạt 99.4%** (trung bình có trọng số); 4/5 đoạn ≥99.4%; 0 lỗi kết nối.
  - Độ trễ đo khi chạy song song không đại diện (5 phiên tranh CPU).
  - Bài chạy 1 giờ liền một phiên: `results/long_deepgram_C1_full.jsonl` + `long_report.txt`.
- **Giao diện chạy liền thành đoạn** (03/12, người dùng phàn nàn "được vài chữ lại xuống dòng"):
  - Overlay lưu câu kèm thời điểm và nối các câu bằng dấu cách.
  - Chỉ sang đoạn mới khi nghỉ quá `paragraph_gap_s` (2 s). Chữ đang nói và đuôi VI nằm ngay trên dòng đó.
  - `en_fix` và `vi_line` sửa tại chỗ.
  - Theme mới (`THEME`): lề 16 px, giãn dòng, vạch ngăn giữa EN và VI.
- **Dọn code + giao diện cài đặt** (03/12 chiều):
  - Gỡ code `dual_session` (bị loại).
  - Chuyển engine groq/soniox/local sang `legacy/`. `ENGINES` trong app.py còn deepgram, gemini-stable, offline, gemini.
  - `live_caption/launcher.py` + `run.bat`: màn hình khởi động (Họp / Game, trạng thái key, Cài đặt, mở thư mục transcript).
    Cài đặt gồm: key Deepgram/Gemini (ẩn, có nút Kiểm tra), engine, thiết bị âm thanh, các tuỳ chọn, từ vựng họp/game, hiển thị, thư mục lưu.
    Thoát buổi họp bằng Esc thì quay lại màn hình khởi động.
  - Overlay: cửa sổ mặc định 1100x460, cỡ chữ 20, nhớ kích thước và vị trí (`.window_geometry`).
- **Việc người dùng chọn tiếp** (03/12): (1) tách người nói khi đang họp; (4) đóng gói .exe; (5) xem lại sau họp: tìm kiếm, đánh dấu, xuất; (6) đọc bản dịch thành tiếng (thử với game).
- Việc tiếp theo cho mục tiêu 99%:
  1. Chạy lại I2 và I1 với `second_pass_turns=3`.
  2. Nếu ổn định ≥98.5% thì đặt 3 làm mặc định.
  3. Bật billing sẽ hết vấn đề quota.

## UI, template, dọn dẹp (03/12 chiều)
- Repo riêng: `D:\LiveCaption` → github.com/L1amYoung/LiveCaption (`config.json`, `models/`, `transcripts/`, `logs/` không lên git).
- Launcher + Cài đặt (sv-ttk): key có nút Kiểm tra; trạng thái model offline (tải hoặc "Không tải, dùng Gemini");
  Xuất/Nhập cài đặt để chuyển máy. Chạy bằng `pythonw` (không có cmd), log ở `logs/live-caption.log`; shortcut Desktop qua `make_shortcut.ps1`.
- Độ đậm nền tối thiểu 0.85 (người dùng bị lưu 0.6 do lỗi slider → chữ phía sau xuyên qua, khó đọc).
- Chủ đề họp (`TOPICS` trong translate.py): IT / Kế toán / Thông thường / Tự động (đếm từ khoá ~8 câu, cần ≥3 hit).
  Test Gemini: Kế toán dịch "accrual" = trích trước, "bank reconciliation" = đối chiếu ngân hàng; Thông thường dịch "hotfix" = bản sửa lỗi nóng.
- Dọn: bỏ Groq, Soniox, 9router, engine Gemini Live preview, engine local (faster-whisper), `legacy/`, `run_game.bat`, `run_meeting.bat`,
  model Whisper base/small (605 MB), bản fp32 của sherpa (265 MB). `models/` từ ~1 GB còn 144 MB. Smoke test sau khi dọn: chạy bình thường.
- "Đơ đơ" (người dùng): overlay xoá và vẽ lại toàn bộ box (tới 30k ký tự) mỗi 40 ms, càng họp lâu càng nặng; dòng bản dịch
  offline bị thay bằng bản Gemini nhảy cả dòng. Sửa: vẽ lại chỉ phần khác nhau (danh sách từ), từ mới/đổi được gõ dần
  (1 từ/tick, dài thì ~6 tick), đoạn tối đa ~320 ký tự (Tk wrap lại cả đoạn mỗi lần đổi: 150 câu liền một đoạn mất >60 s để vẽ), lịch sử trên màn hình 20k ký tự. Đo: 16–25 ms/tick (cũ: 40 ms, và tệ dần theo độ dài đoạn).

## UI mới: ĐANG LÀM DỞ (dừng 03/12 ~17:00, người dùng hẹn mai làm tiếp)
- Mockup đã duyệt hướng: https://claude.ai/artifact/KiR9n8s4d6w6RSfXn9EdLV (canvas "Live Caption UI").
  - Phong cách "mềm, aesthetic": bản sáng nền kem `#f7f3ee`, chữ `#2b2622`; bản tối nền than ấm `#1c1916`, chữ `#f1ebe3`.
    Họp = xanh lá dịu (`#e3e9df` / tối `#26302a`, nét `#7c9a82`), Game = cam đất (`#f0e1d5` / tối `#362922`).
    Tiêu đề Fraunces (serif, có nghiêng), chữ thường Be Vietnam Pro. Bo tròn nhiều, nút dạng viên.
  - Artboard: Main, Settings (sáng) · MainDark, SettingsDark · Overlay (họp), OverlayGame. Người dùng đã xem bản đầu
    và chê "hơi AI" → đã làm lại bản mềm; hỏi thêm bản tối → đã làm; Cài đặt có "Giao diện: Theo Windows / Sáng / Tối".
- Quyết định kỹ thuật (người dùng muốn "thành app", không phải web):
  - Màn hình chính + Cài đặt: **pywebview** (cửa sổ app thật, HTML/CSS chạy trên WebView2 có sẵn trong Windows 11).
    Đã cài `pywebview` và thử mở cửa sổ OK trên Python 3.14 (backend winforms); WebView2 runtime 158 có sẵn.
    Không có WebView2/pywebview → tự quay về launcher Tk hiện tại.
  - Cửa sổ phụ đề: GIỮ Tk (nhẹ, luôn trên cùng, đã tối ưu mượt), chỉ đổi màu/font/bo góc theo mockup Overlay*.
    Font cho Tk: nạp TTF riêng bằng `AddFontResourceExW(..., FR_PRIVATE)`.
- Đã làm: tải font OFL về `live_caption/ui/fonts/` (Be Vietnam Pro 400/500/600, Fraunces VF + Italic VF, kèm OFL).
- Việc tiếp theo:
  1. `live_caption/ui/index.html` (+ css/js): một trang, 2 view (chính / cài đặt), theme theo `prefers-color-scheme`
     hoặc theo lựa chọn; copy màu/kích thước từ mockup.
  2. `launcher.py`: class `Api` cho `js_api` — get_state, set_topic, save_settings, test_key, audio_devices,
     download_models (báo % bằng `window.evaluate_js`), skip_models, export/import (`create_file_dialog`),
     open_transcripts, start(mode) → đóng cửa sổ, trả mode cho vòng lặp `main()` như hiện tại.
  3. Overlay Tk: màu than ấm, chữ ngà, font Be Vietnam Pro.
  4. Đóng gói `.exe` (PyInstaller) + shortcut.
- **Yêu cầu mới (03/12):** người khác dùng app trên máy CHƯA CÀI GÌ. Lần chạy đầu (và mỗi lần mở) phải tự kiểm tra
  thiếu gì rồi tự cài, không bắt người dùng gõ lệnh:
  - Người dùng chốt (03/12): **cài HẾT tự động, không hỏi** — gồm cả model offline (bỏ bước "Tải / Không tải").
  - Python package trong `requirements.txt` (soundcard, numpy, websockets, requests, sv-ttk, pywebview, sherpa-onnx,
    ctranslate2, sentencepiece…) → thiếu thì tự `pip install` (hiện tiến độ trong cửa sổ, không có cmd).
  - WebView2 runtime → thiếu thì tự tải bootstrapper của Microsoft và cài im lặng; lỗi thì dùng launcher Tk dự phòng.
  - Model offline → tự tải luôn lần chạy đầu (`models.install()`), hiện % trong màn hình chờ.
  - Chưa có key API → không chặn ở đâu khác: mở thẳng Cài đặt mục Kết nối, kèm link lấy key (Deepgram console,
    AI Studio) và hướng dẫn ngắn từng bước; nhập xong bấm Kiểm tra là dùng được.
    (Tin nhắn người dùng ghi "chưa có key api thì tự kia…" bị cụt; hiểu là "tự mở chỗ nhập key + hướng dẫn". Hỏi lại nếu khác.)
  - **Máy chưa có cả Python → làm bản `.exe`** (PyInstaller, gói sẵn Python + thư viện + font; model tải lần đầu).
    Người dùng đã đồng ý hướng này (03/12). Phát hành bằng file zip/installer + shortcut Desktop.

## UI mới đã làm (04/12 sáng)
- `live_caption/ui/` (index.html, app.css, app.js, fonts, icon) + `webui.py` (pywebview, class `Api`): màn hình chính
  và Cài đặt giống mockup, sáng/tối theo Windows hoặc theo chọn (thanh tiêu đề Windows đổi theo qua DWM).
  Chưa có key → mở thẳng Cài đặt › Kết nối, có hướng dẫn lấy key từng bước. Model offline tự tải ngầm, có thanh %.
- Phiên phụ đề chạy tiến trình con `launcher --session meeting|game`; cửa sổ chính ẩn khi chạy, hiện lại khi xong
  (đã test: ẩn khi chạy, hiện lại sau khi phiên kết thúc). Phiên con luôn ghi log vào `logs/live-caption.log`.
- `bootstrap.py`: mỗi lần mở kiểm tra thư viện (requirements.txt) + WebView2, thiếu thì tự cài với cửa sổ
  "Đang chuẩn bị lần đầu…" (không có cmd). `run.bat`: chưa có Python thì tự cài qua winget.
- Overlay Tk: màu than ấm/ngà, font Be Vietnam Pro (nạp riêng bằng AddFontResourceExW), thanh tiêu đề tối, bo góc.
- Icon riêng (`tools/make_icon.py` → `ui/icon.ico`) cho mọi cửa sổ + shortcut; `winapp.set_app_id()` đặt
  AppUserModelID "LiveCaption.App" để taskbar không gộp/hiện icon Python.
- Launcher Tk cũ giữ làm dự phòng.

## Bản .exe (04/12)
- `tools\build_exe.bat` → `dist\LiveCaption\LiveCaption.exe` (thư mục 164 MB, zip 63 MB). Build trong venv sạch
  `.venv-build` chỉ với requirements.txt: build từ Python thường gom cả torch/OpenCV/scipy → 1.2 GB.
- Bản exe: dữ liệu (config.json, models/, transcripts/, logs/) nằm CẠNH exe (`app.ROOT` = thư mục exe khi frozen);
  UI/font/icon/config.example.json nằm trong gói. Bỏ bước pip khi frozen. Phiên phụ đề = `LiveCaption.exe --session meeting`.
- Đã test: exe mở lần đầu → vào thẳng Cài đặt › Kết nối (chưa có key), tự tải model (Argos xong), phiên phụ đề mở được.
- Trước khi zip gửi người khác: xoá config.json (có key!), logs, models, transcripts trong dist (đã làm cho zip hiện tại).

## Việc còn lại
1. Người dùng: bật billing (quyền riêng tư và quota), rồi dùng thử trong họp thật và bổ sung `vocabulary`.
2. Tuỳ chọn: extension Chrome (người dùng đã hỏi, chưa làm); bắt thêm mic; đóng gói `.exe`.

- 04/12: đăng Release v1.0.0 (LiveCaption.zip 66 MB) lên GitHub; repo đang PUBLIC. Đăng lại: build, dọn dist, zip, rồi tạo release mới qua GitHub API (token từ git credential manager, không có gh CLI).

## Tốc độ + tên người nói (04/12 trưa)
- Deepgram **Flux** (`/v2/listen`, flux-general-en) thử trên podcast + clip TTS: chữ tạm mỗi ~0.24 s (nova-3 ~1 s), nhưng
  chốt câu trễ hơn 2-4 s, podcast 25 s không chốt lần nào (Flux chốt theo LƯỢT nói, cho voice agent), nghe sai "QA" → "Huey".
  → Giữ nova-3.
- Chốt câu sớm hơn (`deepgram_max_words` / `deepgram_min_words`), 90 s đầu podcast DFww (-DFwwahGgRw):
  25/12 từ: chốt trễ p50 0.6 s / p90 12.1 s, VI đầu tiên p90 13.8 s · **16/8 (mặc định mới): p90 1.5 s, VI p90 3.8 s**
  · 12/5: p90 2.2 s, câu vụn hơn.
- Tên người nói: `diarize=true` trên stream nova-3; mỗi đoạn lấy người nói đa số; đổi người → chốt câu. Overlay + Lịch sử hiện
  "Người N:" mỗi người một màu (tắt: Cài đặt › Hiển thị › Hiện tên người nói). Test podcast: Anna = Người 1, Mark = Người 2 đúng chỗ đổi.
- "freeze up" → "frees up": lỗi của chính Deepgram (cả bản nghe nguyên file). Gemini tự sửa khi dịch ("bị khựng lại");
  bản Gemini về muộn (sau give-up 3.5 s) giờ vẫn thay vào thay vì bị bỏ.
- Endpoint riêng (Cài đặt › Nâng cao): tunnel 9router model "Highest" dịch hay nhưng 5.5-7.3 s/câu → dùng "Dịch lại cho hay hơn".
- 04/12 chiều: Release **v1.1.0** (latest) — tên người nói, khung Lịch sử, chốt câu 16/8, Nâng cao (endpoint riêng), ưu tiên bản dịch theo câu. Zip 66 MB, đã kiểm không có config.json/key.

## Dịch luôn phần đang nói + Lịch sử tìm/xuất (04/12 chiều)
- `_gemini_partials`: mỗi ~1.2 s, câu đang nói ≥4 từ → `GeminiTranslator.quick()` (Flash-Lite, không hedge, không fallback,
  CHỈ khi model còn >50% quota/phút) → `vi_partial`; câu chốt và bản chính hiện → xoá nháp (`_draft_for`). Tắt: Cài đặt ›
  Nghe & dịch › Dịch luôn phần đang nói (`live_partials`). Test podcast: nháp hiện ở 6.3 s khi câu tới 8.4 s mới chốt;
  hôm đó 3.5-flash-lite hết quota free nên sau câu đầu không còn nháp → cần billing để chạy liên tục.
- Lịch sử: ô tìm (Ctrl+F, Enter = tiếp), Xuất ▾ (.srt song ngữ có tên người nói, .txt, copy toàn bộ), chuột phải để copy câu.
- Thuật ngữ (mục 2, chờ người dùng đồng ý): 3 lớp — bộ có sẵn theo chủ đề (sửa được) + bảng riêng EN | VI (trống = giữ nguyên)
  + tự giữ thống nhất tên riêng trong buổi; chỉ gửi những thuật ngữ có trong câu.
- 04/12 chiều: **bỏ tên người nói** theo yêu cầu (video 2 người nói chen nhau lhFU5H5KPFE: diarize trực tiếp sai nhiều, tạo cả "người ma"). Tắt mặc định + bỏ khỏi Cài đặt; code vẫn còn (`speaker_labels: true` trong config để bật lại). Bản ghi chính xác cuối buổi vẫn có "Speaker N" (Deepgram nghe nguyên file).
- 04/12 chiều: **Highest dịch chính** (custom_use=translate): không hedge Gemini; câu chốt hiện tạm Google/offline sau give-up, Highest (6-36 s hôm nay) thay vào qua late(). Refine-mode: Highest là phương án cuối khi mọi Gemini hết quota (trước đó rơi về offline). Lọc ghi chú thừa của Highest ("Skipped:/Risk:" sau đoạn đầu). Tắt `_maybe_translate_partial` cũ khi `_gemini_partials` chạy (nó gọi translate() đầy đủ, chặn worker). Câu đã gộp mà bị sửa → dịch lại cả nhóm (trước: hiện 2 lần).

## Tiếng Trung + tiếng Nhật (04/12 chiều)
Mục tiêu người dùng: dịch được Trung/Nhật, chính xác >= 96%, phản hồi ~1.2 s, code dễ bảo trì.

Kiến trúc: mọi thứ khác nhau giữa các ngôn ngữ nằm trong `live_caption/languages.py` (mã cho Deepgram/Gemini/Google,
model live + model nghe-lại, prompt dịch, cách đếm độ dài câu cho chữ không có dấu cách). Thêm ngôn ngữ = 1 dòng `Lang(...)`.
`langdetect.py`: "Tự động" — bắt đầu tiếng Anh, sau 3 s tiếng nói thử en/zh/ja song song (Deepgram file), điểm =
độ tin cậy x phần audio có chữ (chỉ độ tin cậy thì model tiếng Anh "tự tin" 0.84-0.99 cả với tiếng Nhật). Lần đầu đổi ngay,
sau đó cần 2 lần liên tiếp đồng ý mới đổi (tránh lật qua lại).

Đo bằng `tests/cjk_live.py <clip>` (chạy engine thật theo thời gian thực, so với phụ đề người làm; tiếng Nhật so theo cách đọc kana):

| clip | lúc hiện | sau nghe lại | tiếng Việt p50 / p90 |
|---|---|---|---|
| zh-yixi | 91.6% | 97.2% | 0.69 / 2.3 s |
| zh-talk | 91.6% | 95.7% | 0.53 / 1.39 s |
| zh-tw | 94.0% | 96.8% | 0.9 / 2.6 s |
| ja-tokyo | 96.5% | 96.5% | 0.76 / 1.75 s |
| ja-himi | 96.7% | 97.5% | 0.91 s |

- Chữ gốc hiện sau ~0.4 s (p90 0.7-1.1 s). Tiếng Việt: bản nháp Google khi đang nói + ngay khi chốt câu, Gemini/Highest thay sau.
- zh-talk 95.7%: ~1/3 chỗ "sai" là từ đệm (那, 呢, 的话, 就是) người nói có nói nhưng phụ đề bỏ; còn lại là đồng âm thuật ngữ (单芽->丹) — điền ô Từ vựng sẽ đỡ.
- Đã thử và bỏ: engine Gemini live cho tiếng Trung (84.9-90.5%, sót câu); nova-2 live cho tiếng Nhật (93%, kém nova-3 live; nhưng nghe cả đoạn thì nova-2 tốt hơn -> dùng cho nghe lại + transcript cuối).
- Nghe lại tiếng Trung: Gemini 3.5 Flash trước (97.2%), Deepgram dự phòng (95.4%). Tốn quota Gemini: nên bật billing.
- nova-2 không nhận `keyterm` (lỗi 400, app kết nối lại mãi) -> `vocab_params()` dùng `keywords`.
- Google miễn phí trả 429 khi gọi dồn -> nghỉ 30 s, nháp chuyển sang Gemini.
- Tự động: mất ~6-10 s đầu (đang nghe tiếng Anh) -> chọn hẳn ngôn ngữ nếu biết trước.

## Đạt mục tiêu tốc độ cho Trung/Nhật (07/12)
Tiếng Việt p90 từ 1.4-2.6 s xuống ~1.1 s. Từng nguyên nhân (đo bằng `debug_drafts=true` -> sự kiện `draft_dbg`):
- Google miễn phí chậm (0.5-2.1 s/câu mới) + 429; Gemini Flash-Lite 0.8-1.5 s; Edge translator token đã đóng (404)
  -> nháp OFFLINE: Helsinki opus-mt zh->vi / ja->vi (CTranslate2 int8, `translate.OpusTranslator`, `Lang.draft_model`).
- Nháp của câu vừa chốt nằm trong `_translate_worker` -> phải chờ Gemini câu trước -> tách ra `_early_draft` (chạy ngay ở `_queue_line`).
- Nháp song song tranh CPU (i5 4 nhân, 3 bản cùng lúc chậm 2-3 lần) -> vòng nháp chỉ 1 bản một lúc, luôn bản mới nhất.
- Dịch lại cả câu đang dài ra mỗi lần (vấn đề "re-translation" trong nghiên cứu dịch song song) -> dịch theo vế (dấu phẩy) + cache.
- Đoạn ngắn đang chờ ghép (`_carry`) không được dịch nháp -> nháp = carry + chữ đang nói.
- Model nạp 2 lần cùng lúc (5.7 s câu đầu) -> khóa riêng + nạp sẵn khi bắt đầu.
- Vòng nháp không chạy khi bật Argos (tiếng Anh) -> giờ luôn chạy, chỉ nhường tiếng Anh cho Argos.
Độ chính xác: Gemini 3.5 Flash hết quota miễn phí trong ngày (429) -> nghe lại tiếng Trung dùng gemini-3.1-flash-lite trước
(45 s/đoạn: 97.4 / 94.4 / 97.1%; 3-flash-preview 97.1/93.9/70.4; 2.5-flash 87.4/92.0/97.3), Deepgram dự phòng.
Tiếng Nhật nghe lại vẫn Deepgram nova-2 (nghe cả file 97.9-98.7% kana, ngang Gemini 98.1%, không tốn quota).
Thước đo thêm `fix_verb` (tests/cjk_eval.py `cer_verbatim`): từ đệm (那, 呢, 的话, 就是…) người nói có nói nhưng phụ đề bỏ thì không tính lỗi.
Thử và bỏ: chặn bản sửa làm mất >15% chữ (94.9 vs 95.2%, không lợi; `relisten_min_keep` vẫn chỉnh được).
Kết quả cuối (07/12, cùng 1 bản code, chạy lần lượt từng clip):

| clip | sau nghe lại | bỏ qua từ đệm | tiếng Việt p50 / p90 |
|---|---|---|---|
| zh-yixi | 97.2% | 97.2% | 0.65 / 1.11 s |
| zh-talk | 95.3% | 97.3% | 0.77 / 1.45 s |
| zh-tw | 96.8% | 96.8% | 0.58 / 1.22 s |
| ja-tokyo | 96.6% (kana) | 96.6% | 0.70 / 1.55 s (chữ gốc p90 đã 1.22 s) |
| ja-himi | 96.7% (kana) | 96.7% | 0.48 / 1.33 s |

Cập nhật chiều 07/12 (thước đo VI sửa: lần cập nhật tiếng Việt đầu tiên SAU khi chữ gốc của câu hiện; trước đó đòi thêm
1 lần cập nhật sau mốc kết thúc phụ đề, ja-himi 1.68 -> 0.84 s; test đợi model offline nạp xong như app "Sẵn sàng"
— máy dev `import ctranslate2` kéo transformers/torch mất 8 s, bản exe không có):
- Tiếng Việt p90: zh-yixi 1.02 · zh-talk 0.99-1.21 · zh-tw 1.20 · ja-tokyo 0.98 · ja-himi 0.84-1.39 s.
- Nghe lại tiếng Nhật đổi sang gemini-3.1-flash-lite trước (ja-tokyo 97.6%, ja-himi 97.6-98.5%), nova-2 dự phòng.
- Tiếng Trung: có Gemini nghe lại 96.0-97.2%; khi Gemini HẾT QUOTA (dự phòng Deepgram) chỉ 95.1-95.6%.
  Key miễn phí hết quota 3.5-flash, 3.1-flash-lite, flash-lite-latest, 2.5-flash trong ~1 ngày test (~1 lần gọi/câu, ~1.4k token audio/lần).
  -> cần bật billing Gemini (người dùng quyết) hoặc giảm số lần gọi. Endpoint Highest KHÔNG nhận audio (trả lời bịa, đã thử).
- Model nghe lại báo 429 thì nghỉ 10 phút (không tốn 1 request + ~0.5 s mỗi câu).

Nghe lại tiết kiệm quota (07/12 trưa): Deepgram nghe lại mọi câu, Gemini mỗi 3 cửa sổ (`Lang.relisten_every`),
xoay 3.1-flash-lite -> 3.5-flash -> 3-flash-preview (model 429 nghỉ 10 phút); sửa của Gemini áp ngay cho cả dòng cũ
và KHÓA dòng đó (Deepgram không sửa ngược). zh-yixi 97.5% với 10 lần gọi Gemini (trước ~33). Deepgram một mình tối đa
~93% trên zh-yixi (mọi cấu hình, đoạn 45 s) -> tiếng Trung cần Gemini. zh-talk chưa đo lại được: hết quota cả ngày 07/12.

Model offline phát hành: GitHub release `models-cjk-1` (opus-mt-zh-vi.zip, opus-mt-ja-vi.zip, ~72 MB, ghi nguồn CC-BY Helsinki-NLP), đã upload 07/12 theo đồng ý của người dùng; tải + giải nén bằng `models.download()` đã kiểm tra.
Người dùng KHÔNG bật billing Gemini (07/12): tiếng Trung dựa vào quota miễn phí (gọi thưa + xoay model), Deepgram dự phòng.


## Test bằng video luyện thi chứng chỉ HSK / JLPT (07/12 trưa, người dùng yêu cầu)
Clip trong `tests/cjk_eval.py` (`hsk3`, `hsk45-habits`, `hsk45-sanguan`, `jlpt-n1`, `jlpt-n2`, `jlpt-n3`); phụ đề YouTube loại "thủ công".
Gemini hết quota hôm đó -> nghe lại CHỈ bằng Deepgram. Kết quả sau nghe lại / tiếng Việt p50, p90:
- hsk45-habits (V1xjCi-1EKU) 99.4% · 0.25 / 0.62 s
- hsk45-sanguan (rQRUXjFpjvE) 98.0% · 0.33 / 1.03 s
- hsk3 đề H31008 (9czthp8na5s) 92.7% · 0.10 / 0.77 s — chỉ ~200 chữ; lệch do số câu "1 2 3 4" giám khảo đọc mà phụ đề không ghi (~4%), 他/它 đồng âm, 儿.
- jlpt-n2 (Y_fqpQ29jus) 97.9% (kana) · 0.35 / 0.74 s
- jlpt-n3 (9CkeQGOhznQ) 97.7% · 0.38 / 1.22 s
- jlpt-n1 (yvQIGoW6r34) 95.4% · 0.31 / 0.53 s — phụ đề là bản máy tạo ("前世戦術を渡しした" = 先日お渡しした), số này không đáng tin.
Đã loại WM7Z0vupWYA (N1 2023): phụ đề máy tạo ("先行" thay 選考). Đề thi chính thức (H4/H5/H6, JLPT N2…) phần lớn chỉ có chữ in trên hình, không có phụ đề.

## Người dùng thấy tiếng Nhật "dịch sai sai" (07/12 chiều, video ZSmvuf43xoE N5 hội thoại)
Bản cuối (Highest) đúng; cái sai là BẢN NHÁP offline opus-mt-ja-vi ("(Vỗ tay)", "Vườn trứng là đường số hai").
-> nháp tiếng Nhật = opus-mt-ja-en rồi Argos Anh->Việt, từng vế (`translate.PivotTranslator`, `Lang.draft_models`,
`translate.load_draft`); ja-vi chỉ còn là dự phòng. m2m100_418M thử và bỏ (0.4-1.1 s, 490 MB, không hay hơn).
Video tiếng Trung người dùng đưa (MRwLE_3LmmM, clip `zh-friends`): 98.5%, tiếng Việt p50 0.57 / p90 1.41 s.

## Sổ lỗi nhận diện Deepgram Trung/Nhật (07/12 chiều, người dùng yêu cầu "ghi mấy cái sai rồi fix")
Cách đo: `scratchpad/errors.py` (so chữ gốc live với phụ đề) + thử nhanh tham số bằng stream 3x (`dg_stream.py`:
ra đúng số như live, zh-tw 94.0%).
Tiếng Trung (live, trước nghe lại, 91-95.5%):
1. Mất chữ/cụm giữa câu (框架, 影响, 简单的…) — NHIỀU NHẤT. Không do app (app gửi đủ audio, giữ nguyên chữ final);
   tham số không đổi gì: AutoGain tắt, endpointing 800, smart_format tắt -> cùng 94.0%. Deepgram live tự bỏ;
   nghe cả file ít bỏ hơn -> sửa bằng bước nghe lại (Gemini mỗi 3 cửa sổ + Deepgram).
2. Bỏ từ đệm (就, 那么, 的话呢) — phụ đề có, Deepgram lược. Không phải lỗi nghĩa; thước đo `fix_verb` không tính.
3. Tên riêng / thuật ngữ / chữ Anh: 福琼->服从, 林奈->灵, 单芽->丹芽, 搜索引擎->受用性, 唱吧->anplan.
   -> ô Từ vựng (keyterm) CÓ TÁC DỤNG với tiếng Trung: 福琼 2/2, 林奈 2/2, 单芽 2/3 đúng; zh-talk 91.6 -> 92.4%.
4. Đồng âm 他/她/它, 的/地/得, 墨->末: nghe không phân biệt được; để nghe lại (ngữ cảnh) sửa.
5. Số: 近1亿 -> "1 0000000" (định dạng số) — ít.
Tiếng Nhật (96-98% theo kana):
1. Viết khác (kanji/kana: かわい/可愛, ガラッ/がらっ) — không phải lỗi; chấm theo kana.
2. Deepgram live bỏ ん của さん trong bản final (interim có): 大家さの代わりに, 皆さに (9 lần/3 phút)
   -> `Lang.fixups` + `languages.fix_text`: 皆/大家/お客/奥/お母… + さ + trợ từ -> さん (長さ, 高さ không đụng).
3. Mất っ/ん nhỏ (怖くな[っ]て, 産[ん]だ), số + パーセント chèn thêm — để nghe lại sửa.
Bước nghe lại: dòng Gemini đã nghe (kể cả khi không cần sửa) giờ cũng KHÓA, Deepgram không đổi được nữa.
LƯU Ý ĐO (07/12 ~16h): bộ lọc pinyin (thêm cho HSK3) xóa MỌI chữ Latin trong phụ đề tiếng Trung -> từ tiếng Anh thật
(BAT, App Store) trong zh-yixi bị tính lỗi; số zh-yixi từ trưa đến 16h thấp ~1.3 điểm. Đã sửa: chỉ dòng có dấu thanh pinyin.
Chấm lại lần chạy cuối: zh-yixi 96.1%, zh-talk 94.3% (bỏ từ đệm 96.4%), zh-tw 96.7%, zh-friends 98.5%, HSK4-5 98-99%.
Khóa dòng Gemini chỉ "xác nhận" (không sửa): để tắt (`relisten_lock_confirmed`), chưa đo được lợi.
Cuối ngày 07/12: zh-friends 98.3% · p90 0.89 s (1.41 s trước đó là dao động). zh-talk + 5 từ trong ô Từ vựng: 95.1% (bỏ từ đệm 97.2%) · p90 1.06 s.
zh-talk là clip khó nhất và có trần thấp: Deepgram nghe CẢ FILE 95.7%, Gemini 3.1-flash-lite từng đoạn 94.4%, prompt "clean verbatim"
(bỏ từ đệm như phụ đề) 94.1% — không cấu hình nào đạt 96% theo thước đo cứng; lệch còn lại: từ đệm phụ đề lược, đồng âm, thuật ngữ trà.
ROVER (07/12 tối): `live_caption/rover.py` — Trung/Nhật: ở lượt nghe lại có Gemini, gọi song song Gemini + Deepgram, bỏ phiếu
từng ký tự với chữ đang hiện (khung = Deepgram). Offline 45 s: zh-talk 94.7/94.3 -> 95.9, zh-tw 96.7/97.0 -> 97.0.
Live (Gemini mỗi 2 cửa sổ; zh-TW bỏ 3-flash-preview vì phồn thể kém): zh-tw 97.0%, zh-talk 95.3-95.9% (bỏ từ đệm 97.3-97.9%),
zh-yixi 95.0-95.9%; p90 0.96-1.13 s. Chỉ 3-7 lượt/clip thực sự có Gemini (503 / giới hạn free) -> tiếng Trung dao động 95-97%
theo việc Gemini miễn phí có rảnh không. Người dùng không bật billing.
08/12 sáng: test nay có `LC_USER_CONFIG=D:/test/LiveCaption/config.json` để dịch bằng Highest như máy người dùng (trước đó test dịch
bằng Gemini, ăn chung quota với bước nghe lại -> nghe lại không được gọi Gemini). Sáng 08/12: 3.1-flash-lite quá tải (45 s audio >40 s
không trả lời), 3.5-flash hết quota ngày (retry ~5.4 h). Chỉ có Deepgram: zh-talk 95.1%, zh-yixi 94.9% — không đo được phần Gemini.

08/12: người dùng chọn tiếng Trung = miễn phí (Gemini free khi rảnh + Deepgram), KHÔNG billing; đã upload opus-mt-ja-en.zip lên release models-cjk-1 (đồng ý của người dùng), tải + giải nén đã kiểm tra.
- 08/12: Release **v1.2.0** (latest) — tiếng Trung/Nhật, nháp offline, nghe lại bỏ phiếu Gemini+Deepgram. Zip 66 MB, đã kiểm không có config.json/key.

## 08/12 chiều: tiếng Trung — sửa bị ghi đè, sửa thước đo số
- Đo lại 15:05 (quota Gemini mới, dịch bằng Highest): zh-tw 96.7%, zh-talk 94.4%, zh-yixi 94.7%. zh-talk VI p90 2.94 s là lỗi
  test: máy vừa thức, model nháp offline nạp >15 s (dev Python kéo torch), 26 s đầu không có nháp. Chạy lại: p90 1.09 s.
  Test nay đợi model tới 90 s và cảnh báo nếu không nạp được.
- Gemini nghe lại MỌI cửa sổ (relisten_every=1): zh-yixi 94.1%, zh-talk 94.65% — không hơn, tốn gấp đôi quota -> giữ every=2.
- Lỗi thật: các lượt bỏ phiếu sau đè lên sửa của lượt trước (dòng đang hiện là 1 phiếu): zh-yixi 24/39 lần sửa bị đổi lại,
  7 về đúng chữ cũ ("所谓的" thêm lúc 38.8 s, mất lúc 46.2 s). Thêm `relisten_refix` (mặc định "agree": dòng Gemini đã sửa chỉ đổi
  khi 2 cửa sổ liền nhau cùng đồng ý; "lock" không đổi nữa; "free" như cũ). agree: zh-yixi 95.1, zh-talk 95.05 -> tốt hơn ~0.5-1 điểm;
  lock: 94.5 / 94.5.
- Lỗi thước đo: "1亿" bị chuẩn hóa thành "10" (chỉ đọc 亿) -> app ghi đúng "100000000" bị tính sai 7 chữ. Sửa `_CN_NUM` nhận số Ả Rập
  trước đơn vị. zh-talk 95.05 -> 96.0%; các clip khác không đổi.
- gemini-3.5-flash đứng đầu: hết quota ngày, không trả lời -> chưa đo được. Ô Từ vựng cho zh-yixi (搜索引擎, 唱吧, 酷讯, 天网, maze): 94.2%,
  唱吧 đúng nhưng 搜索引擎 -> 收信新, maze -> 妹子 vẫn sai.
- Kiểm tra cuối (mặc định: every=2 + agree): zh-yixi 95.65% · p90 1.28 s; zh-tw 96.5% · 1.11 s; zh-talk 95.6% (bỏ từ đệm 97.6%) · 2.66 s
  (Deepgram trả chữ Trung chậm lượt này: src p90 2.44 s so với 0.8 s thường — mạng sau khi máy thức).
- Tổng kết tiếng Trung miễn phí: zh-friends 98.3, HSK4-5 98-99.4, zh-tw 96.5-97.0, zh-talk 95.6-96.0 (bỏ từ đệm 97.6-97.9),
  zh-yixi 94.1-95.7. zh-yixi chưa đạt 96%: lỗi còn lại là thuật ngữ công nghệ + từ nối (那么/就是/的话呢) cả Deepgram và Gemini
  Flash-Lite đều bỏ. Từng đạt 97.5% khi gemini-3.5-flash trả lời -> cần model mạnh hơn (quota free 3.5-flash rất ít).

## 09/12: tách bước nghe lại, đo nhấp nháy, kiểu phụ đề cho Trung/Nhật
- `live_caption/relisten.py`: Line, Policy (mọi `relisten_*` trong cfg), decide/correct, split_by_lines — hàm thuần, chứa
  lý do + số đo của từng luật. Engine chỉ gom cửa sổ, gọi nghe lại, gọi `correct()` và hiện các dòng "fixed".
  `debug_relisten=true` -> sự kiện `relisten_dbg` {via, trusted, trimmed, heard, lines: [(turn, old, piece, why)]}.
- `tests/relisten_replay.py <run.live.json> key=value...`: chạy lại các quyết định với cấu hình khác, vài giây, không quota.
  Kiểm tra: replay cùng cấu hình = đúng chữ của lượt live (zh-yixi 88.01 = 88.01 trên các dòng có nghe lại).
  Thử trên lượt 09/12: refix free/lock, max_cut 6/12, min_keep 0.7, lock_confirmed, skip_first=false, max_reviews 1/6
  -> mặc định tốt nhất hoặc ngang; skip_first=false -1..-1.6 điểm; max_reviews=1 zh-yixi +0.8 nhưng zh-talk -0.1 (1 lượt, không đổi).
- Luật mới 08-09/12: dòng Gemini đã sửa chỉ đổi khi 2 cửa sổ liền nhau cùng gợi ý (ít nhất 1 Gemini, cửa sổ Deepgram
  được tính); chặn xóa >= 8 ký tự liền; chặn Deepgram-một-mình thêm >= 8 ký tự liền (ja-tokyo 96.0 -> 97.7%).
- `tests/erasure.py` (trong cjk_live.py): ne_live = chữ tiếng Việt dòng đang nói bị xóa / chữ cuối cùng; ne_lines = dòng
  đã xong bị viết lại. Trung/Nhật: ne_live 0.6-1.7, ne_lines 1.0-1.5 (tiếng Anh steady 0.33).
- `live_caption/drafts.py`: kiểu phụ đề (Ctrl+M) quyết định cách hiện bản nháp Trung/Nhật (`STYLE_DRAFT_HOLD`):
  fast = none (mặc định), balanced = mask:3, steady = agree. zh-talk / ja-tokyo, ne_live và VI p90:
  none 1.06/1.35 · 0.98/1.32 s; mask:3 0.64/0.88 · 1.07/1.55 s; agree 0.04/0.06 · 1.94/2.45 s; mask:2 không lợi;
  agree + xả khi ngừng 0.35-0.6 s làm nhấp nháy quay lại (model dịch viết lại cả chữ đầu câu) -> `draft_flush_s` tắt mặc định.
- Kết quả (mặc định, có nghe lại): zh-talk 95.5-96.2% (bỏ từ đệm 97.6-98.0) · VI p90 0.93-1.05 s; zh-yixi 95.4-96.2% · 0.9-1.08 s;
  zh-tw 96.5-97.5% · 1.1 s; zh-friends 98.5% · 0.73 s; ja-tokyo 97.7% (kana) · 1.3-2.2 s; ja-himi 97.6% · 1.4 s.
  Cùng code dao động ~±0.7 điểm giữa các lượt -> zh-talk / zh-yixi trung bình ~95.8%, sát 96%.
  Một lượt ja-tokyo 09/12 hỏng (57%): máy ngủ giữa lượt (không có chữ từ 97 s tới 632 s), không phải lỗi code.
- Còn lại để vượt 96% chắc chắn cho Trung: phiếu bầu thứ 3 chạy trên máy (SenseVoice / Paraformer qua sherpa-onnx,
  ~230 MB) — chờ người dùng đồng ý cài; hoặc Gemini trả phí (người dùng đã từ chối).
- Nghiên cứu bên thứ 3 (09/12): LocalAgreement (whisper_streaming), masking (Google, Arivazhagan 2020), stable partial
  (Azure / Amazon), Pipecat (bộ xử lý tách rời), Meet + Gemini Live Translate (2-3 s là "điểm ngọt"), Soniox (số tự công bố),
  SenseVoice/Paraformer (CPU ~15-20x thời gian thực).

## 09/12 chiều: SenseVoice, Highest, tóm tắt, bộ test cuối (commit 4e05274)
- SenseVoice (sherpa-onnx, int8, CPU) đã cài thử: offline từng đoạn ~6 s 94.9/95.1%, nhưng LIVE theo từng dòng chỉ 92.0 (zh-yixi) /
  93.0% (zh-talk) vì âm thanh dòng bị cắt ở chỗ Deepgram chốt chữ (giữa từ). Cả cửa sổ 45 s 95.8% nhưng tốn 6-9 s CPU.
  -> TẮT mặc định (`local_asr.py` giữ lại; không ngôn ngữ nào bật; model không tự tải).
- Endpoint Highest (custom_*) chỉ nhận chữ: đưa âm thanh vào thì bịa (giống lời thật 7%) -> không thay Gemini nghe lại được.
- Nút "Tóm tắt" trong cửa sổ lịch sử (`summarize.py`): Chủ đề / Mục tiêu / Đã chốt (chốt gì, ai chốt, lúc) / Việc cần làm / Còn mở.
- Bộ test cuối 09/12, KHÔNG có Gemini (hết quota sáng nay), 3 clip chạy song song (độ trễ bị đẩy lên do tranh CPU):
  | clip | chính xác (fix_read) | bỏ từ đệm (fix_verb) | VI p90 | ne_live |
  | zh-yixi | 95.3% | 95.3% | 1.52 s | 0.58 |
  | zh-talk | 94.8% | 97.1% | 0.94 s | 0.87 |
  | zh-tw | 96.8% | 97.0% | 1.10 s | 1.64 |
  | zh-friends | 98.3% | 98.3% | 0.80 s | 0.87 |
  | hsk45-habits | 97.3% | 97.3% | 0.55 s | 0.69 |
  | hsk45-sanguan | 98.1% | 98.6% | 1.05 s | 0.61 |
  | ja-tokyo | 96.3% (kana) | 96.3% | 1.53 s | 1.00 |
  | ja-himi | 98.0% | 98.0% | 1.14 s | 0.66 |
  | jlpt-n2 | 97.9% | 97.9% | 1.27 s | 1.78 |
  | jlpt-n3 | 97.7% | 97.7% | 1.36 s | 0.84 |
  Trung trung bình 96.8% (6 clip), Nhật 97.5% (4 clip). Hai clip khó nhất (zh-yixi, zh-talk) vẫn dưới 96% khi không có Gemini;
  có Gemini trước đây 95.4-96.2%. Việc tiếp: chạy lại zh-yixi / zh-talk khi quota Gemini mới (~15:05 VN).
  Chạy riêng zh-yixi (không song song, không Gemini): 95.3% · VI p90 0.93 s (p50 0.59) -> 1.52 s ở trên là do tranh CPU.
  Lỗi còn lại của zh-yixi gần hết là tên riêng / từ mượn (Maze, 唱吧, 搜索引擎, BAT) -> cần Gemini nghe lại, không thêm từ khóa theo clip.
  Thử model khác của Deepgram cho bước nghe lại (cửa sổ 45 s, offline): zh-yixi nova-3 95.1 / nova-2 83.7 / whisper-large 94.6%;
  zh-talk 93.3 / 92.1 / 86.9% -> nova-3 vẫn tốt nhất, không đổi.
  Chạy riêng ja-tokyo (không Gemini): 97.5% (kana) · VI p90 1.38 s (p50 0.65); riêng nhận dạng Deepgram đã p90 0.95 s.
  14:21: chỉ gemini-2.5-flash còn quota (3.1-flash-lite / 3.5-flash / 3-flash-preview 429). Nghe lại bằng 2.5-flash
  (16 cửa sổ vote, 19 Deepgram): zh-yixi 94.6% < 95.3% không Gemini -> 2.5-flash không giúp, không thêm vào danh sách.
  15:05, quota Gemini mới (3.1-flash-lite / 3.5-flash), chạy lần lượt: zh-yixi 95.1% (bỏ từ đệm 95.3) · VI p90 0.91 s;
  zh-talk 95.0% (bỏ từ đệm 97.4) · VI p90 1.80 s (src p90 1.57 s: Deepgram chậm lượt này). Gemini dùng ở 11/23 và 10/21 cửa sổ.
  KẾT LUẬN: gói miễn phí, tiếng Trung clip khó đứng ở ~95-96% (có hay không có Gemini đều vậy); clip dễ và HSK 96.8-98.3%.
  Tiếng Nhật đạt (96.3-98.0%). Muốn Trung khó ≥96% chắc chắn: Gemini trả phí ở mọi cửa sổ (người dùng đã từ chối).
- 09/12 15:25: người dùng chấp nhận tiếng Trung khó ~95% (gói miễn phí). Release **v1.3.0** (latest): nút Tóm tắt, quy tắc nghe lại
  mới, kiểu hiện nháp CJK. Zip 63 MB, đã kiểm không có config.json/log. Bản test D:\test\LiveCaption đã cập nhật (bản cũ ở
  D:\test\LiveCaption-backup-v1.2.0), exe mở được, cửa sổ Tóm tắt chạy.
