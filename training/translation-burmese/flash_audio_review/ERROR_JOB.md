# Việc xử lý bảng lỗi của một bài

Từ một bảng lỗi, công cụ tự phân loại, nghe lại bằng TinyASR (miễn phí), chỉ dùng Gemini (tốn tiền) khi được phép.
Nó **không sửa bản nháp và không duyệt gì**: mọi dòng vẫn do người quyết định.
Muốn chạy bằng cách bỏ phiếu vào Drive thì xem [`PHIEU_VIEC.md`](PHIEU_VIEC.md).

## Nhánh xử lý (dòng khớp quy tắc đầu tiên thì theo nhánh đó)
| Nhánh | Nghĩa |
|---|---|
| `GIU_RIENG` | Ngoài phạm vi hoặc dính đoạn giữ riêng: để trống chữ, không gửi đi đâu |
| `MAY_TU_SUA` | Lỗi xuất file: chạy `clean_drafts.py` |
| `NGHE_TINYASR` | Bản Miến còn nghi ngờ: TinyASR nghe lại, sau đó về `NGUOI_XEM` |
| `NGUOI_DUYET` | Lỗi dịch có đề xuất: chủ trang chấp nhận hoặc từ chối |
| `RA_CHU_GEMINI` | Lỗi dịch chưa có đề xuất: dùng `BATCH_TEXT_REVIEW.md` |
| `NGUOI_XEM` | Loại khác: người xem, công cụ không đoán |

## Chạy
- Thư mục việc gồm `scope.json`, bảng lỗi (`.csv`), manifest đoạn và (nếu có) audio, mỗi tệp ghim SHA-256 trong `scope.json`:
```
{"talk_id":"9.999","goal":"...","allowed_spans":["P001"],"held_spans":[],"allowed_audio_ranges":[[0,600]],"max_usd":0,
 "files":{"errors":{"path":"errors.csv","sha256":"..."},"manifest":{"path":"wave/manifest.json","sha256":"..."},
          "audio":{"path":"talk.mp3","sha256":"..."}}}
```
- Trên máy: `python run_error_job.py --job THUMUC --out THUMUC_MOI [--engine THUMUC_TINYASR]` (thư mục ra phải ngoài Git).
- Gọi Gemini cần cả ba: `max_usd` > 0 trong `scope.json`, `--max-usd` và `--max-calls` > 0. Mặc định là 0.
- Trên GitHub: Actions → **AON error job** → Run workflow (nhánh `main`), nhập `talk`, `max_usd`, `max_calls`. Cần secret
  `AON_DRIVE_SA_JSON`; chỉ khi `max_usd` khác 0 mới cần `GEMINI_API_KEY`. Trên Drive phải có sẵn `<bài>_scope.json` và
  `<bài>_ket_qua.zip` (công cụ chỉ cập nhật zip này). Với Drive, mỗi tệp trong `scope.json` có thêm `drive_id`, và các tệp
  chữ của manifest liệt kê ở `files.packets`.
- Kết quả: `bang_viec.csv` (việc của chủ trang xếp trên cùng), `tom_tat.json`, `moc_thoi_gian.*`.

## Nghe thử 50 đoạn bằng Apps Script (Gemini Batch)
1. Thêm `AON_Nghe_50_Clip.gs` thành **một tệp mới** trong project Apps Script đã có khóa. Không sửa tệp cũ.
2. Điền `TALK`, `AUDIO_ID`, `FOLDER_ID`, `AUDIO_BYTES` (dung lượng đúng từng byte). Không đưa các giá trị này lên Git.
3. Chạy `aonNgheXemTruoc` (miễn phí), rồi bấm `aonNgheChay` một lần. Lịch 5 phút tự làm tiếp: 3 đoạn trước, ổn mới gửi 47 đoạn.
   `aonNgheDung` tắt lịch. Đợt đã gửi không gửi lại. Trần 0,10 USD.
4. Chỉ 75% đầu của file (tính theo byte) được đọc. Hãy chắc rằng đoạn giữ riêng nằm sau mốc đó.
5. Nếu máy chủ từ chối (HTTP 4xx) và muốn thử lại: **đổi tên** file `<bài>_gemini_50_clip.json`, đừng xóa.
6. So sánh miễn phí: nối các tệp `parts` theo đúng thứ tự ghi trong file kết quả thành một MP3, ghim nó làm `audio`
   (`allowed_audio_ranges` không được dài hơn MP3 này), rồi chạy
   `python run_error_job.py --job THUMUC --out THUMUC_MOI --engine THUMUC_TINYASR --compare-from KETQUA.json`.

`so_sanh.csv` đo **độ giống nhau** giữa các bản chữ, không đo đúng sai; dòng "Cần người nghe" là chỗ lệch nhiều nhất.

## Mốc thời gian để làm video
- `moc_thoi_gian.json` / `.csv`: giờ bắt đầu, kết thúc của từng đoạn và câu trên audio gốc; `originalTimestamp` đọc được bằng
  pipeline làm giọng. `NOI_SUY` là nội suy, `CHUA_DINH_VI` thì để trống, không đoán.
- Đây là giờ **máy đo, chưa có người kiểm** (`human_verified: false`). Hãy nghe thử vài mốc trước khi dựng video.

## Quy tắc cứng
- Mọi tệp đầu vào được ghim SHA-256; lệch là dừng. Đoạn giữ riêng không được gửi cho ASR hay model.
  (Riêng Apps Script không biết đoạn nào: chỉ được mốc 75% che, xem bước 4.)
- Mỗi lỗi có một mã cố định, vào bao nhiêu ra bấy nhiêu. Mỗi lần gọi model chỉ có một đoạn audio, không kèm bản chữ.
- Câu trả lời sai mẫu thì giữ lại (HOLD), không sửa, không tự gọi lại. Biên nhận được ghi trước khi gọi.
- TinyASR nghe giống bản Miến (`KHOP`) vẫn cần người nghe. Ngưỡng 0,15 là **tạm**, chưa hiệu chỉnh bằng tai người.
- Không bao giờ ghi PASS.
