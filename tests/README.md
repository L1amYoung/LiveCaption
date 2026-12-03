# Bộ test live caption

Phát audio vào engine theo đúng tốc độ thật, rồi chấm: tỉ lệ nghe sai (WER), độ trễ từng câu
và điểm dịch (do Gemini chấm). Kết quả nằm trong `results/` và in ra màn hình.

```powershell
cd tools\live-caption\tests
# 1. Tạo audio họp mô phỏng từ kịch bản (giọng TTS Windows: David, Zira)
python build.py A_standup.json            # → A_standup.wav + A_standup.ref.json
# 2. (tuỳ chọn) Cắt video YouTube thật; cần audio .m4a và phụ đề .en-orig.vtt tải bằng yt-dlp
python -I prep_video.py <thư_mục_video> <youtube_id> V1_name 30 210
# 3. Chạy và chấm (chạy lần lượt từng bài để không vượt quota gói free)
python eval.py gemini-stable A_standup B_monologue C_phone_noisy D_client_numbers
python report.py                          # bảng tổng hợp Markdown
```

Mỗi kịch bản tốn khoảng 15–30 lượt gọi dịch, nên dùng key gói free thì nhanh hết quota (500 lượt/ngày/model).

## Đo trải nghiệm trên màn hình (`uxeval.py`)

```powershell
python uxeval.py gemini-stable A_standup
```
In ra các chỉ số:
- **từ được nói đến lúc hiện chữ** (p50/p90);
- **chữ hiện theo cụm bao nhiêu từ**, cách nhau bao lâu (đo độ giật);
- **dòng tiếng Việt cập nhật bao lâu một lần**;
- bản dịch hiện bao lâu sau khi câu tiếng Anh được chốt.

`prep_manual.py` cắt video có phụ đề do người làm (không phải phụ đề tự động) thành bài test.
