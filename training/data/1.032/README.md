# 1.032 — dữ liệu thử chép lời và dịch

Chủ repo quyết định đăng công khai thư mục này (ngoại lệ của quy tắc trong `training/README.md`).

| File | Nội dung |
| --- | --- |
| `1.032_original.mp3` | Audio gốc (4:31) |
| `1.032_NotebookLM_Burmese_RAW.txt` | Bản chép của NotebookLM, chưa hiệu đính |
| `1.032_TinyASR_Burmese_RAW_timestamped.txt` | Bản chép TinyASR lượt 1 |
| `1.032_chant_rerun.csv` | TinyASR chạy lại các khoảng VAD bỏ qua |
| `listening_check_1032_EN.html` | Phiếu nghe cho người Miến (tải về rồi mở bằng trình duyệt) |

Chưa có bản chuẩn do người Miến xác nhận. Cột gợi ý `သာဓု` trong CSV có chữ bịa ra, không dùng làm bản chép.

## Kết quả đo

- Chênh ký tự TinyASR so với NotebookLM: 33,46% (lượt 1); 30,91% sau khi thêm ba lượt tụng chạy lại; 30,63% khi bỏ ba lượt tụng khỏi phép so. Đây là độ khác nhau giữa hai bản, không phải tỷ lệ sai.

## Dịch thử trên 5 đoạn (nhận xét của chủ repo)

- NotebookLM: giữ thuật ngữ Phật học và chỗ chưa chắc chắn khá tốt.
- Gemini Flash: tiếng Việt tự nhiên hơn ở một số câu hồi hướng; nhìn chung giữ đúng số liệu và ý chính.
- Gemma E2B: sai khá nghiêm trọng: 9 pháp siêu thế thành 5 pháp thế gian; 31 cõi thành 3 cõi khi dịch qua Anh.
- Hiện ưu tiên NotebookLM để giữ nghĩa, Gemini để đối chiếu và chỉnh văn phong. Gemma E4B đang thử; chưa dùng Gemma E2B làm model dịch chính.

Mẫu nhỏ, chưa phải tỷ lệ chính xác toàn bộ.
