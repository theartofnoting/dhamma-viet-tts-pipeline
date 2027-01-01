# Quy trình chuẩn đối chiếu bản dịch pháp thoại (v1.0)

Áp dụng cho Aung Thu Kha và các bộ pháp thoại khác. Dùng cùng pipeline và sổ
bàn giao hiện có, không tạo thêm kho dữ liệu hay lớp duyệt. Đây là hướng dẫn
vận hành, không phải chứng nhận chất lượng của một bài cụ thể.

## 1. Luồng thực hiện

| Bước | Input | Thực hiện và output bắt buộc |
|---|---|---|
| 1. Chốt nguồn | Audio gốc, bản Miến, EN, VI hiện có; manifest | Xác định mã bài, phiên bản và Pxxx; SHA-256 trên bytes gốc, locator cụ thể. Nếu chuyển thư mục/đổi bản thu, đối chiếu nội dung đầu–giữa–cuối theo ADR-026. Không coi tên/dung lượng/hash của hai bản thu khác nhau là chứng cứ trùng nội dung. |
| 2. Giao việc | Ledger live, phạm vi có quyền đọc | Một task key/owner/phạm vi rõ ràng; ghi nguồn từng ngôn ngữ, hash, đoạn cần rà, lý do, output và hạn. Dùng mẫu CSV bên cạnh; không giao trùng. |
| 3. Rà trọng điểm | Packet đúng phạm vi, ba bảng thuật ngữ | So từng câu Miến→EN→VI; nếu thiếu Miến, chỉ rà EN→VI. Ghi lỗi, đoạn Pxxx, câu nguồn, trước/sau, lý do, mức độ, phần chưa rõ. Không dịch lại toàn bài. |
| 4. Kiểm độc lập | Nguồn pinned, đề xuất sửa chính xác | Agent khác tác giả kiểm nghĩa/thuật ngữ/vai/số/phủ định, chấp nhận hoặc bác từng delta. Điểm nghe chưa rõ để audio HOLD; không lấy kinh điển làm lời đã nói. |
| 5. Áp dụng delta | Candidate và spec từ biên nhận độc lập | Chạy `verify_exact_delta.py` riêng EN và VI nếu thay đổi; SHA mới, replay/reverse, scope/marker. Không tự phê duyệt spec. Không sửa ngoài phạm vi. No-change: ghi receipt và exact pin, không tạo phiên bản giả. |
| 6. Bàn giao ngay | Candidate, kết quả và receipt | Lưu bản và receipt riêng vào Drive; cập nhật nguyên hàng task theo đúng cột được giao, đọc lại. Bản dịch sơ bộ được phép backup vào nhánh/thư mục draft của repo nội dung, không đánh dấu public/TTS. |
| 7. Audio/TTS | Audio đúng nguồn, từng điểm nghe cần xác minh | Nghe đúng mốc, ghi start/end thật, xác nhận lời, người nói, tụng, quyền/hạn chế. Tạo timeline đồng bộ text/TTS/video; giữ audio gốc, không cắt tụng tùy tiện. Chỉ dựng/upload nếu gate cuối đạt và không trùng video. |

## 2. Cột giao việc tối thiểu

`QA_ASSIGNMENT_TEMPLATE.csv` là schema mẫu, không chứa bài thật. Sổ live
giữ các trường tương đương, không cần tạo bảng thứ hai.

- Identity: task_key, talk_id, owner, scope_spans, held_spans, due_at.
- Source: raw_locator/sha256, EN_locator/sha256, VI_locator/sha256, audio_locator/sha256.
- Work: issue_type, exact_anchor, review_instruction, expected_output, stage.
- Receipt: reviewer, receipt_locator, candidate pins, text_status, audio_status,
  timing_status, role_status, rights_status, tts_status, blocker, updated_at.
- Khi còn thiếu nguồn: UNKNOWN + nơi đã tìm/thiếu gì; không giả hash hoặc tạo PASS.
  Hash sau khi export Docs chỉ xác minh bản export hiện tại, không chứng minh raw lịch sử.

Ưu tiên: (1) lỗi nghĩa/nguy cơ cao trong bài gần hoàn thành, (2) delta rõ ràng,
(3) phần chưa có text QA, (4) nguồn Miến/EN còn thiếu. Chạy audio và video song
song cho bài đủ điều kiện. Không gửi sang Gemini task nằm trong phạm vi đang
được agent khác claim; tách nhóm phần còn lại, không quét lại toàn danh mục.

## 3. Checklist bắt buộc cho reviewer

- Đủ ID, thứ tự đoạn, đoạn/vế/câu; không thêm nội dung hoặc bỏ mất lời.
- Chính tả Unicode Miến; phân biệt lỗi ASR với từ có thật. Không tự sửa nếu không rõ.
- Pāli: tra đúng ba bảng tham chiếu (Miến thường sai, Pāli→EN, Pāli→VI);
  tra nguồn từ điển độc lập. Đối chiếu nghĩa trong ngữ cảnh, không thay máy móc.
- Phủ định, điều kiện, số lượng, đơn vị, thời gian, vai nói, người được nói đến.
- Giữ nguyên ý nghĩa và vị trí logic của UNCERTAIN và tụng đọc nguyên bản;
  không tự giải quyết uncertainty bằng suy đoán. Nếu cần sửa marker phải ghi
  exact trước/sau, bằng chứng và reviewer độc lập.
- Đối chiếu Anh–Việt bảo toàn nghĩa; không tự chuyển từ thông thường thành thuật ngữ
  giáo lý khác nghĩa; câu tự nhiên nhưng không thêm lời giảng.
- Tách lời giảng công khai, trình pháp riêng, tụng. HOLD privacy/role không tự gỡ;
  chỉ mở đúng scope được quyền đọc.
- Source audio là căn cứ cuối cùng. Ghi mốc nghe thực tế và câu nghe được;
  nếu không nghe được thì audio/timing UNKNOWN, không dùng transcript thay bằng chứng.

## 4. Code kiểm soát thay đổi

Dùng `aon_workflow.py`, `extract_task_packet.py`, `report_gaps.py` theo
[HANDOFF_GUIDE.md](HANDOFF_GUIDE.md). Sau khi reviewer độc lập chốt delta, chạy:

```bash
python training/aung-thu-kha/verify_exact_delta.py /private/before.txt /private/candidate.txt /private/spec.json
cd training/aung-thu-kha
python -m unittest -v test_verify_exact_delta.py
```

[EXACT_DELTA_GUIDE.md](EXACT_DELTA_GUIDE.md) mô tả schema spec và giới hạn
định dạng. Chỉ exit 0 mới qua structural gate; exit 1 giữ BLOCK, không bypass.
PASS_STRUCTURAL_DELTA_ONLY chứng minh thay đổi được xác minh bằng byte, không
chứng minh bản dịch đúng hoặc audio chính xác. Kiểm các số/vai/nghĩa trong
review độc lập; code không thay thế kiểm ngữ nghĩa. Kiểm cả hai ngôn ngữ đã sửa,
đối chiếu cặp EN/VI; không dùng hash sinh từ candidate để tự công nhận nguồn.

## 5. Trạng thái và điều kiện dừng

- NOT_STARTED / IN_PROGRESS / BLOCKED: trạng thái công việc, không phải chất lượng.
- PROVISIONAL_TEXT_REVIEW: chỉ rà phạm vi có nguồn, nguồn chưa pin hoặc chưa đủ.
- PASS_ENVI_SCOPE_ONLY / PASS_SOURCE_TEXT_SCOPE_ONLY: có receipt và phạm vi cụ thể.
- PASS_STRUCTURAL_DELTA_ONLY: replay đúng, không phải semantic PASS.
- RETURN_FOR_FIX: lỗi có bằng chứng; HOLD: thiếu chứng cứ/phạm vi/quyền.
- FULL_TEXT_QA: toàn bộ Pxxx đủ, nguồn exact, lỗi nghĩa đã được xử lý/ghi rõ.
- TTS_READY và PUBLIC_READY: riêng biệt, chỉ có khi đã xác minh toàn bài, audio,
  timeline, role/privacy, tụng, quyền và điều kiện workflow release tương ứng.
  Không suy từ text PASS hoặc từ việc Git merge. Bài gần xong không phải bài đã xong.

Luôn ghi riêng tổng số đoạn, số đoạn đã rà, số lỗi sửa, số điểm chưa rõ và
phạm vi thực. Không cộng số delta thành số lỗi ngữ nghĩa hoặc số bài hoàn thành.

## 6. Prompt giao agent (mẫu)

Bạn là reviewer độc lập. Chỉ làm task_key, scope_spans và exact_anchor trong
hàng được giao; đọc nguồn pinned từ nơi được phép. Kiểm trước quyền và hash;
nếu không thể xác minh raw bytes, ghi UNKNOWN, vẫn có thể rà văn bản đọc được
ở mức provisional nếu hợp lệ. So Miến→Anh→Việt, hoặc chỉ Anh→Việt nếu thiếu Miến.
Rà checklist mục 3, đặc biệt thuật ngữ, phủ định, số, vai và tụng. Không mở vùng
HOLD ngoài scope, không tự dịch lại, không gọi API trả phí khi chưa có ngân sách.
Trả một receipt theo mẫu bên cạnh: mỗi phát hiện có Pxxx/anchor, source quote
tối thiểu, before/after, lý do, severity, unresolved và exact pins. Nếu không có
lỗi ghi no-change; không ghi PASS audio nếu chưa thực sự nghe. Lưu riêng vào
thư mục được cấp, cập nhật đúng dòng và cột được giao, đọc lại; không push dữ liệu
hay biên nhận lên GitHub. Bản dịch được tích hợp riêng sau independent review.

## 7. Tiếp quản khi ngắt runtime / hết quota

Sau từng task, lưu output, SHA, receipt, owner, scope cuối, blocker và việc kế
tiếp vào ledger/CSV riêng và START_HERE. Chỉ claim việc chưa có người hoặc đã
được bàn giao. Agent tiếp theo chỉ làm phần thiếu, không chạy lại toàn bộ.
Nếu không có quyền hoặc nguồn chưa tìm thấy: ghi blocker cụ thể, không phỏng
đoán đã mất. Không để key, link riêng, raw, audio, manifest có ID, receipt thật
hay dữ liệu huấn luyện lên GitHub. Repo này chỉ lưu quy trình, code và mẫu giả.
