---
name: book-translation
description: Import an English Dhamma book, translate it to Vietnamese with one Gemini 3.8 Flash batch job on GitHub Actions, and move the finished text to dhamma_content. Costs money; needs the owner's go-ahead.
---

# Skill: Dịch sách Anh → Việt

## Trước khi bắt đầu

- Dịch **tốn tiền**. Ước tính khoảng 0,03 USD cho 1.000 từ tiếng Anh, báo chủ trang và chờ đồng ý.
- Chỉ dùng **Gemini 3.8 Flash batch**. Không dùng Flash Lite.
- Đọc trang bản quyền của sách. Kho này công khai: sách chưa rõ quyền phải làm ở kho riêng `dhamma-books-private`, không đặt vào đây.
- Kho cần secret `GEMINI_API_KEY` (**Settings → Secrets and variables → Actions**). Không dán key vào chat, code hay log.

## Các bước

1. Tạo nhánh `translate/<mã sách>`.
2. Lấy sách về `books/drafts/<mã sách>/`:

   ```bash
   python3 books/import/from_dhammatalks.py https://www.dhammatalks.org/books/<Ten_sach>/ <mã-sách>
   ```

   Sách Sphinx: cài `docutils==0.22`, rồi liệt kê file `.rst` theo thứ tự đọc.

   ```bash
   python3 books/import/from_sphinx.py ../<kho-nguồn> <mã-sách> front.rst path.rst
   ```

   Xem danh sách chữ bị bỏ mà lệnh in ra.
3. Ghi nguồn và quyền sử dụng vào `books/rights/<mã sách>.md`. Thêm thuật ngữ mới vào `books/translate/terms-and-style.md`.
4. Đếm số yêu cầu, không tốn tiền:

   ```bash
   cd books && npm run translate -- --dry-run
   ```

5. Commit và push bản nháp (push không tốn tiền). Chủ trang đồng ý chi phí và trần USD rồi mới vào **Actions → Books - translate drafts → Run workflow**, chọn nhánh và nhập `max_usd`. Workflow gửi một batch, chờ và tự commit bản Việt. Nếu lỗi, bấm **Re-run failed jobs**. Cách tính trần: [`books/README.md`](../../books/README.md).
6. Muốn dịch lại một bài: xóa file `_viet.txt` của bài đó, push, rồi chạy workflow như bước 5.
7. Đăng: chép sách sang `dhamma_content/public/assets/books/`, thêm `book.json` theo `docs/FILE_BOOKS.md` ở kho đó, chạy `npm run check-text` ở đây và `npm run audit:site` ở đó, rồi mở pull request vào `dhamma_content`.
8. Chỉ merge `books/rights/` và thuật ngữ mới vào `main` của kho này. Không merge `books/drafts/`.
