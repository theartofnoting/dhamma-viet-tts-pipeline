---
name: talk-translation
description: Transcribe Burmese Dhamma talks from Google Drive and translate them to English and Vietnamese, then hand the text to dhamma_content. Calls Gemini; makes no audio.
---

# Skill: Chép lời và dịch pháp thoại

Lệnh gọi Gemini bằng `GEMINI_API_KEY`. Key trả phí thì **tốn tiền**: hỏi chủ trang trước khi chạy. Không dán key vào chat, code hay log.

Không có key thì dùng [NotebookLM](../../talks/notebooklm_dhamma_translation_playbook.md).

## Các bước

1. Đặt `dhamma_content` cạnh kho này và tạo nhánh mới từ `main` ở đó. Máy cần Node.js 24 và `ffmpeg`.
2. Xem bài kế tiếp, không tốn tiền:

   ```bash
   cd talks
   npm install
   npm run translate -- --dry-run
   ```

3. Chủ trang đồng ý thì chạy. Mặc định làm một bài:

   ```bash
   npm run translate
   ```

   Hết hạn mức thì chạy lại sau; phần đã xong được giữ trong `talks/.resume/`. Chọn bài bằng `--start 30`, số bài bằng `--max-talks 2`.
4. Đối chiếu bài với audio gốc theo **ADR-026** của `dhamma_content` và mục 3.5 của playbook. Bản máy chưa đối chiếu thì chưa được đăng.
5. Trong `dhamma_content`, chạy `npm run dict:sync` và `npm run audit:site`, commit rồi mở pull request. Không tự merge.
6. Giọng đọc (WaveNet) làm ở `dhamma_content`, xem `docs/MAKE_VOICES.md` ở kho đó.

Kho này công khai: không commit audio, bản chép lời hay bản dịch vào đây.
