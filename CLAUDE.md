# Quy tắc cho mọi phiên làm việc trong kho này

Đọc [`GEMINI.md`](GEMINI.md) trước (bảng định tuyến tác vụ), rồi mới làm.

## Ai làm gì
- Mã do **Sonnet 5.6, mức effort medium** viết. Model khác chỉ lập kế hoạch và kiểm tra.

## Chống lệch phạm vi
- Trước khi làm, ghi ra: mục tiêu / tệp được sửa / tệp không đụng tới / xong khi nào. Việc rơi ra ngoài thì dừng và hỏi.
- Mỗi tác vụ chỉ một bài hoặc một nhánh xử lý.
- `scope.json` là nguồn phạm vi duy nhất, không dựa vào trí nhớ hay bản tóm tắt cuộc trò chuyện.
- Sau khi ngữ cảnh bị tóm tắt: đọc lại `scope.json` và `tom_tat.json` mới nhất rồi mới làm tiếp.

## Chi phí
- Thứ tự phương tiện: code -> TinyASR -> Gemini rẻ -> người.
- Dùng chế độ Gemini rẻ nhất chạy được (Batch), từ project Apps Script sẵn có đã giữ khóa.
- Không gọi trả phí khi chủ trang chưa đồng ý và chưa có trần USD.

## Dữ liệu và mã của chủ trang
- Không xóa, không ghi đè mã hay tệp của chủ trang; hãy thêm tệp mới hoặc bản sao.
- Đoạn đang giữ riêng không bao giờ được mở.
- Không sửa bản Miến gốc. Không tự ý dịch lại. Không bao giờ đánh dấu PASS.
- Không đưa nội dung riêng tư, ID, khóa hay email vào Git, log hoặc artifact (kho công khai).
- Chỉ làm việc trong kho này.

## Lệnh kiểm tra
```
python -m unittest discover -s training/translation-burmese/flash_audio_review
python -m unittest discover -s training/aung-thu-kha
python -m unittest discover -s tests
python training/aung-thu-kha/check_repo_hygiene.py
```
