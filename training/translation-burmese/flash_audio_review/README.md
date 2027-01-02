# AON – rà bản dịch bằng Gemini Flash Flex (bản sàng lọc độc lập)

Chỉ kiểm tra audio gốc với Miến/Anh/Việt đã có. **Không dịch lại, không tự đăng website/TTS.** Code không khẳng định PASS audio chỉ vì model trả OK. Giữ nguồn nguyên bản, Pāli, phủ định, số, tụng, vai người nói, quyền riêng tư; báo lỗi/UNKNOWN với bằng chứng và thời gian. Chạy 10 phút/clip (gối 5 giây) hoặc dùng các cửa sổ nhỏ đã xác định. Đoạn dự kiến theo tỷ lệ thời lượng chỉ là gợi ý tìm kiếm, không phải alignment. Chỉ ghi nhận model screen; cần kiểm độc lập trước phát hành.

## 1. Chuẩn bị input (không gọi Gemini)
- Dùng `prepare_manifest.py` với CSV đường dẫn nguồn đã xác định và được phép rà; xem `input_example.csv`. Mỗi source pin SHA256. Không suy ra trùng audio từ tên/MD5.
- Hoặc Colab `prepare_from_drive.py` từ CSV inventory riêng tư đã duyệt (audio Drive ID + SHA256, RAW Doc ID, Git commit + blob EN/VI, ranges). Tải/kiểm SHA audio và Git blob, lưu native RAW export và biên nhận, rồi tạo `manifest.json`. Không đưa inventory, audio, API key hay file đánh giá lên GitHub. Input thiếu/mapping không xác định -> HOLD.
- `ranges` là JSON danh sách [giây bắt đầu, giây kết thúc] đã có bằng chứng; không đưa mốc suy đoán làm kết quả. Bỏ trống để rà tất cả clip.

## 2. Chạy dry run (0 phí)
```
python aon_flash_review.py --manifest /path/manifest.json --out /path/private_progress
```
Nhận `plan.json`, `review_progress.csv`, `summary.json`. Không lấy key hay gọi mạng. Chỉ dùng verifier thực tế sau khi duyệt ngân sách mới.

## 3. Chạy câu lệnh có ngân sách (chỉ khi được chủ tài khoản duyệt)
Chép ba TSV từ `training/aung-thu-kha/references/` về Drive riêng và đặt `--reference-dir` đúng đường dẫn. Trên Colab, Secrets lưu `GEMINI_API_KEY`, không dùng AI Studio cá nhân. Khi chạy, dùng `--execute`, **ba** mức trần tổng cộng `--max-calls`, `--max-total-tokens`, `--max-usd` theo phê duyệt mới. Flex-only, MEDIUM mặc định. Không fallback Standard. Đếm token bằng countTokens trước mỗi generation, cộng 15% + 500 token dự phòng schema, đặt trần output (bao gồm thinking), log phí ước lượng và lưu trạng thái trước request. Không tự retry POST có kết quả mơ hồ; tránh trả tiền lặp. Giá tham khảo 01/01/2027 USD 0.75/M input, 3.75/M output (kiểm lại giá khi chạy); giới hạn client không bảo đảm hóa đơn tuyệt đối. Đối chiếu quota/cost dashboard.
Nếu crash sau request, đừng xóa receipt/lock/khởi động lại mù quáng: xác minh billing rồi xử lý thủ công. Dữ liệu xuất chính: CSV per clip, JSON evidence, SHA, provider raw response, token usage/serving tier, checkpoint. Lưu thư mục riêng Drive và cập nhật TALK_REVIEW sau khi kiểm biên nhận; không tự ghi đè bảng hoặc main. Chỉ rerun passage lỗi khi có quyết định rõ. 

## 4. Sàng lọc văn bản miễn phí (không gọi mô hình)

`text_screen.py` chỉ đọc hai bản EN/VI đã ghim SHA-256, không đọc RAW/audio, không sửa nguồn và không nghiệm thu bản dịch. Tạo CSV riêng gồm `talk,EN_sha256,VI_sha256,span_ids` với danh sách mã chính xác theo thứ tự, phân cách bằng dấu chấm phẩy (ví dụ tổng hợp: `P001;C002;CNEW001;CTAIL001`). Không đổi mã C/CNEW/CTAIL thành P. Cột `spans` dạng số vẫn dùng cho P001…Pnnn liên tục; nếu điền cả hai, số lượng phải khớp. Hai tệp có tên `<talk>_Dhamma_Talk_eng.txt` và `<talk>_Dhamma_Talk_viet.txt` bắt buộc đầy đủ mã đã ghim, cùng thứ tự. Dùng cặp nhãn `[C002 EN]` và `[C002 END]` (bản VI tương ứng); cũng hỗ trợ định dạng legacy nhãn thoát Markdown `\\[P001\\]`. Không trộn kiểu marker; tệp có đầu đề chưa hỗ trợ phải được xác minh định dạng riêng, không được báo sạch.

```
python text_screen.py --pins /private/pins.csv --drafts /private/drafts --out /private/screen
python context_filter.py --queue /private/screen/review_queue.csv --drafts /private/drafts --out /private/secondary.csv
```

Đọc từng dòng `summary.csv`: `expected_span_ids` và `screened_span_ids` phải giống chính xác. `TEXT_SCREEN_ONLY` là đã sàng lọc đúng phạm vi, không phải PASS nội dung/audio. `BLOCK_SOURCE_OR_STRUCTURE` thể hiện chưa kiểm đoạn nào, `warnings` để trống và có lý do `block_reason`. Nếu có bất kỳ bài bị chặn, CLI trả mã thoát 2 sau khi ghi báo cáo; không suy diễn zero warnings là đã kiểm hết. Chỉ chuyển hàng hợp lệ sang bước tiếp theo, không chạy lại/đổi ID để vượt cổng. Tất cả báo cáo riêng tư. Luồng Batch/API trả phí vẫn dùng manifest riêng và không được mở rộng bởi thay đổi này.

## 5. Kiểm thử
`python -m unittest -v test_aon_flash_review.py` (offline). Tests deterministic validator; không đo chất lượng model, chưa chạy API. Cần một clip thật được duyệt làm live canary trước batch.
Tham chiếu: https://ai.google.dev/gemini-api/docs/flex-inference ; https://ai.google.dev/gemini-api/docs/audio ; https://ai.google.dev/gemini-api/docs/pricing ; https://ai.google.dev/api/generate-content .
