# Phiếu việc: bỏ một tệp vào Drive, máy tự làm

Bạn bỏ một **phiếu** (tệp JSON nhỏ) vào Drive. Lịch 10 phút của Apps Script chỉ làm "cò súng": gọi GitHub Actions.
Python trên GitHub làm hết: nghe bằng TinyASR (miễn phí), chỉ gọi Gemini khi **phiếu trả tiền**, rồi ghi kết quả lên Drive.

**Gemini mặc định tắt.** Không có phiếu trả tiền thì không có lần gọi trả phí nào.

## Cài một lần
Cần nhánh này đã được gộp vào `main`: phiếu luôn gọi workflow trên `main`.

1. Mở project Apps Script **sẵn có** (project đang giữ khóa). Thêm **một tệp mới**, dán toàn bộ
   [`AON_Phieu_Viec.gs`](AON_Phieu_Viec.gs). Không sửa, không xóa tệp cũ.
2. Trên GitHub, tạo token loại *fine-grained*: chỉ kho này, chỉ quyền **Actions: Read and write**.
   Trong Apps Script: *Project Settings → Script Properties*, thêm `AON_GITHUB_TOKEN` = token đó.
3. Trong GitHub: *Settings → Secrets and variables → Actions*, thêm `AON_DRIVE_SA_JSON` (khóa service account) và
   `GEMINI_API_KEY` (chỉ dùng khi phiếu trả tiền).
4. Chạy hàm `aonPhieuBat` **một lần**. Nó tạo thư mục `AON_PHIEU_VIEC` (bên trong có `PHIEU` và `KET_QUA`) và bật lịch.
5. Chia sẻ thư mục `AON_PHIEU_VIEC` cho **đúng một** service account, quyền **Người chỉnh sửa**. Chia sẻ cho người khác
   hay "ai có đường dẫn" thì công cụ ngừng làm việc.
6. Chia sẻ các tệp của bài (`<bài>_scope.json` và mọi tệp ghi trong đó) cho cùng service account (xem
   [`ERROR_JOB.md`](ERROR_JOB.md) về `scope.json` và `drive_id`).

## Bốn loại phiếu
Tạo trên máy của bạn (trong thư mục này), rồi tự tải tệp vào `AON_PHIEU_VIEC/PHIEU`. Tệp `--out` phải nằm ngoài Git.

| Phiếu | Lệnh | Tiền |
|---|---|---|
| Chuẩn bị | `python make_ticket.py chuan-bi --scope 9.999_scope.json --out T.json` | miễn phí |
| Chạy | `python make_ticket.py chay --scope 9.999_scope.json --job-id viec1 --out T.json` | miễn phí |
| Chạy, trả tiền | thêm `--max-usd 0.02 --loi "lời đồng ý của bạn"` | tối đa số đã ghi |
| Dừng | `python make_ticket.py dung --talk 9.999 --job-id viec1 --out T.json` (`"*"` = dừng hết) | miễn phí |
| Tiếp tục | `python make_ticket.py tiep-tuc --talk 9.999 --job-id viec1 --out T.json` | theo phiếu cũ |

Tùy chọn cho phiếu chạy: `--held P032` hoặc `--held P032=100:130` (giữ riêng thêm), `--moc` và `--moc-id` (bảng giờ có sẵn,
kèm `--audio`, `--joined`).

**Nên làm:** chạy phiếu miễn phí trước, xem `TRANG_THAI.json`: còn bao nhiêu lỗi, nghe được bao nhiêu (`nghe_duoc`),
xấu nhất tốn bao nhiêu (`usd_nghe`). Đồng ý thì mới tạo phiếu trả tiền, với `job-id` mới. Phiếu trả tiền cần
`max_usd` trong `scope.json` lớn hơn 0.

## Xem kết quả
- `AON_PHIEU_VIEC/TRANG_THAI.json`: trạng thái từng việc, tiền đã dùng, phiếu bị từ chối và mã lý do.
- `KET_QUA/aon_<job-id>.zip`: bảng việc, tóm tắt, mốc thời gian.
- `XONG` xong. `DUNG` đã dừng, có thể tiếp tục. `HOLD` hoặc `LOI`: đọc lý do, rồi tạo phiếu chạy mới với `job-id` mới.
- Phiếu bị từ chối không được xét lại: tạo phiếu mới. Phiếu cũ quá 7 ngày bị từ chối.

## Cách dừng
1. Bỏ phiếu **Dừng** vào `PHIEU`. Lần gọi Gemini tiếp theo sẽ không xảy ra; lần đang gọi dở vẫn có thể tính tiền.
2. Chạy `aonPhieuTat` để tắt lịch. Việc này **không** dừng lượt đang chạy trên GitHub và không đọc phiếu nữa;
   muốn dừng ngay thì hủy lượt chạy trong tab Actions.

Khi một phiếu đang chạy, đừng bấm Run workflow bằng tay: GitHub có thể hủy lượt đang chờ.

## Những việc nó không bao giờ làm
- Không xóa tệp, không đụng tới tệp, lịch hay thuộc tính khác.
- Không sửa bản nháp, không sửa bản Miến, không bao giờ ghi PASS.
- Apps Script không gọi Gemini và không giữ khóa Gemini.
- Không gửi đoạn giữ riêng. Chỉ gửi đoạn audio nằm gọn trong một đoạn đã đo được giờ, cách hai đầu 1 giây.
- Không vượt trần: **0,02 USD mỗi phiếu và mỗi bài**, **0,30 USD mỗi tháng** (giờ UTC). Mỗi bài tối đa 10 đoạn, mỗi đoạn
  tối đa 20 giây. Đoạn đã gửi không gửi lại.
- Không in bản chép lời hay ID Drive vào log công khai.

Giờ do máy đo, chưa có người kiểm. Lỗi không nghe được bằng máy vẫn để cho người.
