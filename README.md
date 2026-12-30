# CapCut_Auto_Engine (AntiGravity × CapCut PC)

Bộ công cụ Python **100% offline, chỉ đọc/ghi JSON cục bộ** giúp AntiGravity (hoặc Claude Code / Codex) tự động hóa 70–80% công đoạn dựng clip chân tay trên **CapCut PC** (Windows / macOS), đồng thời giữ trọn 100% quyền kiểm soát sáng tạo và an toàn tuyệt đối cho tài khoản CapCut.

---

## 4 Nguyên Tắc Khóa An Toàn Tích Hợp Sẵn (`engine/safety.py`)

1. **Thuần JSON cục bộ (100% Offline):** Không bao giờ mở app CapCut, không điều khiển chuột/màn hình (tự động chặn `uiautomation`, `comtypes`, `pycapcut.jianying_controller`, `pyautogui`), không gửi request tới máy chủ CapCut.
2. **Chặn ghi đè khi CapCut đang mở:** Tự kiểm tra tiến trình CapCut PC trước mọi thao tác ghi/khôi phục để tránh xung đột dữ liệu.
3. **Bảo vệ tuyệt đối footage gốc:** Chế độ read-only khi quét nguyên liệu và chặn ghi vào danh sách `protected_footage_dirs`.
4. **Tự động sao lưu trước mỗi lần ghi:** Luôn sao lưu cả thư mục dự án lẫn `root_meta_info.json` vào `<CapCut Drafts>/_engine_backups/` để khôi phục trong 1 lệnh khi cần.

> **Tương thích CapCut 9.x:** Sau khi `pycapcut` lưu `draft_content.json`, engine tự động đồng bộ danh sách media vào `draft_meta_info.json` (`draft_materials`) để CapCut 9.x nhận đủ file ngay lập tức (không bị lỗi *file inaccessible / relink*) và đăng ký an toàn vào `root_meta_info.json`.

---

## Cài Đặt Nhanh (Bước 1–3)

### Bước 1: Tạo `template_chuan` trên CapCut PC
1. Mở **CapCut PC** → **Settings** → xem đường dẫn **Draft location** (ví dụ `D:\Content\CapCut Drafts`).
2. Tạo 1 dự án trống tên **`template_chuan`** đúng tỷ lệ bạn hay dùng (`9:16` hoặc `16:9`).
3. **Đóng hoàn toàn CapCut PC**.

### Bước 2: Cài môi trường ảo `.venv`
- **Windows (PowerShell):**
  ```powershell
  .\setup.ps1
  ```
- **macOS / Linux:**
  ```bash
  chmod +x setup.sh && ./setup.sh
  ```

*(Tùy chọn)* Nếu muốn clone giọng đọc tiếng Việt offline 0 đồng bằng **VieNeu-TTS**:
```bash
.venv/bin/pip install -r requirements-tts.txt
```

### Bước 3: Chạy dự án Test 10 giây
```bash
.venv/bin/python cli.py test-10s \
  --drafts-dir "D:/Content/CapCut Drafts" \
  --video "D:/Content/Raw_Footage/sample.mp4" \
  --template template_chuan
```
Mở CapCut PC → thấy dự án **`Test_KetNoi_10s`** chạy mượt clip 10 giây + phụ đề tiếng Việt là kết nối thành công 100%.

---

## Quy Trình Thực Chiến 5 Bước

| Bước | Lệnh CLI | Công dụng |
| :--- | :--- | :--- |
| **1. Quét footage & gợi ý Thumbnail** | `cli.py scan --footage-dir <raw> --out-dir <work>` | Đọc thông số bằng `pymediainfo`, trích preview frames, tạo `contact_sheet.jpg`, chấm điểm gợi ý Top 5 Thumbnail và xuất `footage_manifest.json`. |
| **2. Xử lý âm thanh & cắt khoảng lặng** | `cli.py audio --input <clip> --out-dir <work> --lufs -15.5` | Tách audio, cắt khoảng lặng chết (có padding tránh cụt chữ) và chuẩn hóa 2-pass `-15.5 LUFS` nghe rõ trên điện thoại. |
| **3. Vẽ thẻ chữ Infographic PNG** | `cli.py card --out card.png --title "..." --bullet "..."` | Tạo thẻ chữ PNG nền trong suốt (hỗ trợ tiếng Việt chuẩn) để chồng trực tiếp lên timeline. |
| **4. Dựng dự án CapCut đa track** | `cli.py build --plan edit_plan.json` | Nhân bản `template_chuan`, dựng A-roll (cắt khoảng lặng tự động), B-roll, thẻ PNG, Voiceover, nhạc nền `-20 dB`, SFX, phụ đề SRT/Text + đồng bộ `draft_meta_info.json`. |
| **5. Mẹo "Làm mẫu ở 00:30" (Clone Style)** | `cli.py clone-style --drafts-dir <drafts> --draft <TenDuAn> --sample-at 00:30` | Đọc trọn bộ style chữ bạn vừa chỉnh tay ở `00:30` (font, màu, viền, bóng, nền, vị trí, animation) **kèm luôn SFX (tiếng "ting") ở cùng mốc đó** rồi nhân bản đồng loạt sang các đoạn chữ / mốc thời gian còn lại. |
| **Sao lưu / Khôi phục 1 lệnh** | `cli.py backups` / `cli.py restore --backup-dir <snap>` | Khôi phục tức thì cả dự án lẫn `root_meta_info.json` nếu lỡ tay chỉnh hư. |
| **6. Harness QA Gate (Code before Model)** | `cli.py qa --plan edit_plan.json --facts facts.json --srt sub.srt --media final.mp4` | Chặn tự động số liệu bịa đặt ngoài `facts.json`, cảnh tĩnh icon+chữ > `20%`, sub > `20 ký tự/s` / chồng timecode, chạm Safe Zone `9:16`, audio clipping / im lặng (`-15.5 LUFS`). |

### Bộ Kiểm Thử Bẫy & Benchmark (`tests/eval_harness.py`)
```bash
.venv/bin/python tests/eval_harness.py
```
Chạy 3 bài test bẫy (bịa số liệu, mâu thuẫn nội bộ `facts.json`, plan toàn cảnh tĩnh + ghi đè footage gốc) và in telemetry thời gian chạy / RAM peak.

### Tùy chọn Voice Clone 0 đồng (VieNeu-TTS)
```bash
.venv/bin/python cli.py tts \
  --text-file script.txt \
  --ref-audio voice_sample_5s.wav \
  --ref-text "Câu mẫu khớp file ghi âm 5 giây" \
  --out workspace/voice_cloned.wav
```
Engine tự động tách câu dài thành các đoạn **15–30 từ** theo dấu câu để giọng đọc tự nhiên, tránh bị sượng, sau đó tự chuẩn hóa về `-15.5 LUFS`.

---

## Khung Prompt Chuẩn Cho AntiGravity

Xem file [`prompts/antigravity_master_prompt.md`](prompts/antigravity_master_prompt.md) để copy nguyên bộ prompt dựng thô (kèm 4 nguyên tắc an toàn + câu chốt hỏi xác nhận trước khi chạy) và prompt nhân bản style ở mốc `00:30`.
