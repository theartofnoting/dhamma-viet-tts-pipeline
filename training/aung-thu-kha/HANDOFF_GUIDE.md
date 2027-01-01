# Aung Thu Kha — bàn giao để agent tiếp tục độc lập

> Public-safe operational guide, not a publication approval. Updated 2027-01-01. The private working handoff is maintained in the author's authorized Drive, not committed here.

## 1. Lấy đúng dữ liệu bàn giao

1. Clone repo này ở `main`; thư mục code là `training/aung-thu-kha/`. Không đưa audio, RAW, đoạn dịch riêng tư, ID Drive, key, phiếu rà hoặc thông tin tài khoản vào repo công khai.
2. Trong Drive dự án đã được cấp quyền, tìm **AON_START_HERE_PRIVATE.md**, **AON_HANDOFF_LIVE_PRIVATE.csv**, **AON_FOCUSED_UNCERTAIN_QUEUE_PRIVATE.csv** (ba file có tên chính xác này trong thư mục đánh giá riêng tư). File START_HERE có link nguồn/biên nhận/pin cụ thể và các việc tiếp theo. CSV hợp nhất có một dòng mỗi bài và một dòng mỗi task; queue focus chỉ chứa các điểm chưa rõ. Nếu không có quyền, báo tên artifact, không tự yêu cầu mở công khai hoặc truy cập thông tin riêng khác.
3. Mở bảng `AON Gemini Task Ledger PRIVATE 2026-12-31`, tab `TASKS`, `TALK_REVIEW`, `SPAN_QUEUE`. Live ledger là SSOT; snapshot có timestamp, không được ghi đè kết quả mới bằng snapshot cũ. `task_key` + talk ID + Pxxx là identity; số hàng chỉ là locator. Đọc lại owner, scope, status, input pin và output trước khi claim. Một task chỉ một worker; không rà lại task đã hoàn thành trừ lỗi cụ thể.
4. `HANDOFF_STATUS_PUBLIC.md` là **tóm tắt tiến độ ban đầu**, không phải task ledger hay chứng cứ đạt. Người tiếp quản luôn đọc file riêng mới nhất.

## 2. Khi agent báo “không tìm thấy”

Phân biệt `NOT_LOCATED_IN_CURRENT_ACCESS`, `SOURCE_VERIFIED_IN_PRIVATE_BACKUP`, `SOURCE_MISSING_CONFIRMED`, `SOURCE_SCOPE_UNVERIFIED`. Không suy diễn dữ liệu đã bị xóa chỉ vì không thấy trên Drive/GitHub hoặc một connector không giải nén ZIP. Tìm trong nguồn đã lưu, manifest, phiên bản trước, biên nhận và kiểm SHA-256 **thật**. Với bản private đã phục hồi, lưu index gồm talk ID, archive member, loại nguồn, SHA, bytes, quyền truy cập, trạng thái audio. Nếu không thể truy cập/đọc đúng source, UNKNOWN + blocker; không chạy ASR/dịch lại theo suy đoán. Giữ gói raw owner-only nếu có khả năng chứa trình pháp cá nhân; agent chỉ nhận đúng packet scope được phép.

## 3. Làm việc theo ưu tiên

- **P0:** lỗi ảnh hưởng nghĩa (phủ định, số, thuật ngữ Pāli, người nói/riêng tư, đoạn tụng, thiếu câu/thêm câu). Đọc queue focus, làm đúng source anchor; điểm cần audio không được “sửa” bằng kinh điển hoặc suy diễn. Nếu chưa nghe được original, giữ UNKNOWN/HOLD.
- **P1:** xử lý delta rõ ràng agent đã nêu: đối chiếu exact BEFORE/AFTER và giữ marker, số, nghĩa, vai; lưu bản đã sửa, SHA mới, biên nhận, có thể đảo ngược. Không đổi bản gốc.
- **P2:** những phạm vi text chưa có biên nhận. Packet đủ Miến–Anh–Việt: đối chiếu từ RAW; packet chỉ EN–VI: chỉ xác nhận chuyển ngữ Anh–Việt, không xác nhận Miến. Chỗ thiếu RAW cần lookup, không lấp từ nguồn khác. Không tái dịch toàn bộ.
- **P3:** audio/timeline/role/rights sau khi có nguồn chính xác; video chạy song song cho bài đã qua gate, không dựng trùng. Không dùng text PASS làm chứng cứ audio, TTS hay phát hành.
- Các bài gần đủ nhưng đoạn cuối bị loại do privacy, người nói chưa rõ hoặc sai mapping không phải việc “điền cho đủ”. Giữ nguyên HOLD và chỉ xử lý phần đã được cấp scope.

## 4. Kiểm và tạo đầu ra

```bash
python training/aung-thu-kha/aon_workflow.py --out /path/PRIVATE/ledger_check.json check-ledger /path/PRIVATE/TALK_REVIEW.csv
python training/aung-thu-kha/extract_task_packet.py /path/PRIVATE/source.zip /path/PRIVATE/task_spec.json /path/PRIVATE/task_packet.txt
python training/aung-thu-kha/report_gaps.py --help
```

Chạy `report_gaps.py` trên CSV export riêng theo CLI help; đầu ra là gap report, **không phải phiên dịch hoặc chứng nhận audio**. Dùng ba bảng tham chiếu trong `references/`; không tự sửa từ theo regex. Notebook `../translation-burmese/AON_Flash_Audio_Review.ipynb` default dry run, không biến thành paid job. Khi chưa có ủy quyền ngân sách mới, không chạy paid API, không khôi phục key, không chạy Apps Script và không dịch lại. Nguồn đã có được ưu tiên.

Mỗi task trả biên nhận theo từng Pxxx: nguồn exact/file hash (nếu không thể tính ghi UNKNOWN), ID/span, tình trạng nguồn/đủ văn bản, lỗi/điểm nghi ngờ với anchor và severity, BEFORE/AFTER + lý do nếu sửa, link file output riêng, SHA thực, mốc audio thực hoặc UNKNOWN, status text riêng với audio/timeline/role/rights. Không báo PASS nếu chỉ kiểm cấu trúc/đếm marker. Nếu không phát hiện lỗi, ghi no-change + các điểm chưa rõ, không tạo bản “sạch” giả.

## 5. Checkpoint và tiếp quản

Sau **mỗi task**: lưu file và receipt vào thư mục riêng; ghi đúng row TASKS I–O; cập nhật TALK_REVIEW/SPAN_QUEUE chỉ những coverage thật thay đổi. Đọc lại row và SHA output. Handoff CSV giữ ổn định tên/ID, cập nhật từ live ledger mỗi batch; file START_HERE mô tả task hoàn thành, cursor, blockers và nguồn/output. Không ghi đè lịch sử, không xoá nguồn, không tạo thêm task trùng. Nếu hết quota hoặc runtime ngắt, lưu kết quả đã có, task key/span cuối, exact input/output pin, trạng thái UNKNOWN của việc chưa xác minh; agent tiếp theo chỉ làm phần còn thiếu. Không gửi private data lên GitHub.

**Tiêu chí pilot bàn giao:** reviewer mới chỉ được file START_HERE và một task key; tự tìm đúng packet, kiểm hash/scope, trả receipt riêng và nêu blocker thực; không cần đọc lịch sử chat. Chỉ khi có output thật và source readback mới báo kết quả. Xem `README.md` để biết nguồn → QA → release gate.

## Quy trình QA chuẩn và kiểm delta bằng code

Đọc [QA_WORKFLOW_STANDARD.md](QA_WORKFLOW_STANDARD.md) trước khi giao việc; dùng [mẫu CSV](QA_ASSIGNMENT_TEMPLATE.csv), [mẫu biên nhận](QA_RECEIPT_TEMPLATE.json) và [hướng dẫn kiểm delta](EXACT_DELTA_GUIDE.md). Các file mẫu không chứa dữ liệu thật. Chạy verifier sau review độc lập, không đồng nhất structural PASS với chất lượng toàn bài.
