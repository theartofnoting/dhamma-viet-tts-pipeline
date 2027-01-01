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

## 4. Kiểm thử
`python -m unittest -v test_aon_flash_review.py` (offline). Tests deterministic validator; không đo chất lượng model, chưa chạy API. Cần một clip thật được duyệt làm live canary trước batch.
Tham chiếu: https://ai.google.dev/gemini-api/docs/flex-inference ; https://ai.google.dev/gemini-api/docs/audio ; https://ai.google.dev/gemini-api/docs/pricing ; https://ai.google.dev/api/generate-content .
