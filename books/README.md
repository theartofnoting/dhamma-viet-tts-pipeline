# Sách: dịch và kiểm tra

Mọi công cụ dịch sách Anh → Việt và kiểm tra bản dịch nằm ở đây. Chữ của sách đã đăng nằm ở kho [`dhamma_content`](https://github.com/theartofnoting/dhamma_content), thư mục `public/assets/books/`.

## Đi theo thứ tự

| Bước | Thư mục | Lệnh (chạy trong `books/`) | Tốn tiền? |
|---|---|---|---|
| 1. Lấy sách tiếng Anh | `import/` | `python3 import/from_dhammatalks.py …` hoặc `import/from_sphinx.py …` | Không |
| 2. Dịch bằng Gemini 3.8 Flash batch | `translate/` | Bấm tay trên GitHub, nhập trần USD | **Có** |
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
│   ├── budget.ts                # giá, trần chi phí; thêm giá model mới ở đây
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

## Dịch bằng batch và trần chi phí

Push bản nháp **không** tự chạy gì. Vào **Actions → Books - translate drafts → Run workflow**, chọn nhánh `claude/**` hoặc `translate/**`, nhập `max_usd`. Chờ một batch đã gửi thì bấm **Re-run failed jobs** hoặc chạy lại trên cùng nhánh; không gửi batch thứ hai.

- Trước khi gửi, mã tính **chi phí tối đa**: đầu vào tính dư theo số byte, đầu ra tính đủ trần `maxOutputTokens` (gồm cả token suy nghĩ). Vượt trần, thiếu trần, trần không hợp lệ hoặc model chưa có giá thì không gửi. Con số này cao hơn hóa đơn thường gặp nhiều lần.
- Xem trước con số đó, không tốn tiền: `npm run translate -- --dry-run`.
- Giá `gemini-3.8-flash` mỗi triệu token (từ 1/1/2027): batch 0,75 vào / 3,75 ra; gọi trực tiếp 1,50 vào / 7,50 ra.
- Khi nhận kết quả, tối đa 10 phần hỏng được gọi lại trực tiếp (mỗi phần tối đa 4 lần). Mỗi lần gọi chỉ được thực hiện nếu trường hợp đắt nhất vẫn nằm trong trần, nên hãy đặt dư khoảng 0,3 USD cho mỗi phần muốn được gọi lại. Lệnh chạy lại có thể hạ trần, không thể nâng.
- Trần đầu ra mỗi yêu cầu là 32.768 token: một phần thường dài tối đa 1.200 từ tiếng Anh (khoảng 4.000 token tiếng Việt), phần còn lại dành cho suy nghĩ để không bị `MAX_TOKENS`. Đoạn đơn quá dài được nhiều hơn, tối đa 65.536.
- `npm run translate` gọi trực tiếp trên máy (không batch) **không** kiểm trần.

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
