# Bộ Prompt Chuẩn Cho AntiGravity x CapCut_Auto_Engine

## 1. Khung Prompt Dựng Thô (Bước 2 — Có 4 Nguyên Tắc Khóa An Toàn)

Copy nguyên văn khung bên dưới và thay 3 chỗ trong ngoặc vuông `[...]`:

```text
Trong thư mục [đường dẫn clip thô] là footage cho chủ đề [tên chủ đề]. Hãy dùng bộ công cụ trong CapCut_Auto_Engine giúp mình dựng thô thành dự án CapCut PC tên [TenDuAn_v1] tại [thư mục CapCut Drafts] (nhân bản từ dự án mẫu template_chuan).

Việc cần làm:
1. Chạy `cli.py scan` để quét toàn bộ footage (chỉ đọc), trích ảnh xem trước + contact_sheet.jpg, gợi ý khung hình làm Thumbnail và lên mạch kịch bản khớp cảnh quay.
2. Xử lý âm thanh bằng `cli.py audio` (cắt khoảng lặng dài, chuẩn hóa giọng đọc khoảng -15.5 LUFS); ghép B-roll, vẽ thẻ chữ Infographic PNG (`cli.py card`), chèn nhạc nền mức -20 dB và rải phụ đề tiếng Việt sạch lỗi chính tả vào file `edit_plan.json` rồi chạy `cli.py build`.
3. Xuất bản tóm tắt để mình duyệt ảnh Thumbnail, kịch bản và nghe thử file voice trước khi chốt đóng gói timeline.

Quy tắc bắt buộc:
- Chỉ đọc/ghi file dự án cục bộ (JSON), tuyệt đối KHÔNG mở CapCut, KHÔNG điều khiển chuột/màn hình (không dùng uiautomation/comtypes/jianying_controller) và KHÔNG gửi yêu cầu mạng tới máy chủ CapCut.
- Không sửa hay xóa file video gốc.
- Luôn sao lưu (backup) file dự án và root_meta_info.json trước khi ghi.

Trước khi bắt tay vào làm, hãy hỏi lại mình những thông tin còn cần xác nhận kèm phương án để mình chọn.
```

---

## 2. Khung Prompt "Làm Mẫu Chứ Đừng Tả" (Bước 4 — Clone Style Từ Giây 00:30)

Sau khi tự chỉnh tay 1 đoạn chữ + hiệu ứng nảy + âm thanh `ting` thật ưng ý ở giây `00:30` trên CapCut PC → **Đóng hoàn toàn CapCut PC** → nhắn AntiGravity:

```text
Mình đã đóng CapCut PC. Hãy dùng `cli.py clone-style` đọc cấu hình đoạn chữ mẫu (và âm thanh SFX đi kèm nếu có) mà mình vừa chỉnh ở giây 00:30 trong dự án [TenDuAn_v1] tại [thư mục CapCut Drafts], lưu thành style_preset.json rồi nhân bản đúng kiểu đó cho các mốc còn lại trong clip. Nhớ backup dự án và root_meta_info.json trước khi ghi.
```

---

## 3. Khung Prompt Khôi Phục Bản Backup (Khi Lỡ Tay Chỉnh Hư)

```text
Mình đã đóng CapCut PC. Hãy liệt kê danh sách backup gần nhất bằng `cli.py backups` tại [thư mục CapCut Drafts] rồi khôi phục dự án [TenDuAn_v1] và root_meta_info.json về bản trước khi chỉnh gần nhất bằng `cli.py restore`.
```
