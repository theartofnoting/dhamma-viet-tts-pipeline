# Sách: dịch và kiểm tra

Mọi công cụ dịch sách Anh → Việt và kiểm tra bản dịch nằm ở đây. Chữ của sách đã đăng nằm ở kho [`dhamma_content`](https://github.com/theartofnoting/dhamma_content), thư mục `public/assets/books/`.

## Đi theo thứ tự

| Bước | Thư mục | Lệnh (chạy trong `books/`) | Tốn tiền? |
|---|---|---|---|
| 1. Lấy sách tiếng Anh | `import/` | `python3 import/from_dhammatalks.py …` hoặc `import/from_sphinx.py …` | Không |
| 2. Dịch bằng Gemini 3.8 Flash batch | `translate/` | Tự chạy trên GitHub khi push bản nháp | **Có** |
| 3. Dò lỗi bằng quy tắc | `check/` | `npm run check-text` | Không |
| 4. AI đọc đối chiếu, người duyệt | `review/` | `npm run review:split`, `review:verify`, `review:apply` | Dùng hạn mức Antigravity |

Hướng dẫn từng bước: [dịch sách](../skills/book-translation/SKILL.md), [đối chiếu bản dịch](../skills/book-translation-review/SKILL.md).

## File nào làm gì

```text
books/
├── import/
│   ├── from_dhammatalks.py      # sách từ dhammatalks.org
│   └── from_sphinx.py           # sách viết bằng Sphinx (.rst)
├── drafts/                      # bản nháp, chỉ có trên nhánh làm việc
├── translate/
│   ├── translate-drafts.ts      # gửi Gemini và ghi bản Việt
│   ├── paragraph-chunks.ts      # cắt bài thành phần nhỏ, ghép lại đúng thứ tự
│   ├── terms-and-style.md       # bảng thuật ngữ và văn phong; sửa ở đây
│   └── commit-drafts.sh         # GitHub dùng để lưu bản nháp
├── check/
│   ├── check-text.ts            # dò mọi sách, in bảng kết quả
│   ├── text-rules.ts            # các quy tắc
│   └── wrong-terms.json         # từ dịch sai cần bắt; thêm ở đây
├── review/
│   ├── review.ts                # chia phần, kiểm tra findings, sửa chỗ đã duyệt
│   ├── findings.ts              # quy định một finding đúng
│   └── results/<mã sách>/       # findings và report.md
├── rights/                      # nguồn và quyền sử dụng của từng sách
└── shared/                      # phần dùng chung: vị trí thư mục, cách tách đoạn
```

File `*.test.ts` là test của file cùng tên.

## Cài đặt

Cần Node.js 24. Đặt hai kho cạnh nhau, rồi cài:

```text
thu-muc-cua-ban/
├── dhamma_content/
└── dhamma-viet-tts-pipeline/
```

```bash
cd dhamma-viet-tts-pipeline/books
npm install
```

Kho web nằm chỗ khác thì thêm `-- --content-repo=<đường dẫn>` vào lệnh.

## Dò lỗi bằng quy tắc

```bash
npm run check-text -- --book=purity-of-heart
```

Bỏ `--book` để dò mọi sách. Trên GitHub: **Actions → Books - check text → Run workflow**; nó cũng tự chạy mỗi thứ Hai.

- **Lỗi** (báo đỏ): còn nguyên tiếng Anh, ngắn hơn nửa bản gốc, lặp nguyên đoạn, danh sách dài dồn một dòng, ký tự hỏng, sót ký hiệu định dạng, chữ không phải Latin, từ nằm trong `check/wrong-terms.json`.
- **Nên xem lại** (không báo đỏ): số đoạn lệch, thiếu số, lặp chữ, dấu `"` thay chữ lặp, đoạn dài bất thường.

Quy tắc không hiểu nghĩa. Câu đủ chữ mà sai ý thì cần bước 4.

Thêm một từ sai vào `check/wrong-terms.json`:

```json
{ "viet": "từ sai", "eng": "từ tiếng Anh trong cùng đoạn (không bắt buộc)", "suggestion": "từ đúng" }
```
