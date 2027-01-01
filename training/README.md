# training/

Mã huấn luyện và đánh giá mô hình cho pháp thoại tiếng Miến: nhận dạng giọng nói (ASR) và dịch sang Việt/Anh. Đang thử nghiệm.

**Repo này đang công khai.** Không commit audio, bản chép lời, nhãn, dự đoán, adapter/checkpoint, file log hay bundle dữ liệu vào đây. Giữ chúng trong Drive riêng. Ngoại lệ do chủ repo quyết định: [`data/1.032/`](data/1.032/).

| Notebook (`asr-burmese/`) | Nội dung | Trạng thái |
| --- | --- | --- |
| `AON_Burmese_ASR_Optimized.ipynb` | So các bản Whisper, fine-tune LoRA, chọn theo dev rồi mới chấm test | Bản nháp đầu; bản đã chạy trên Colab có chỉnh sửa thêm, chưa đưa vào đây |
| `AON_TinyASR_Burmese.ipynb` | Chạy thử [TinyASR](https://huggingface.co/TelegramMessenger/TinyASR), sau đó fine-tune | Phần A (chạy thử) đã chạy trên Colab; phần B, C chưa |
| `AON_TinyASR_Chant_Recovery.ipynb` | Chạy lại riêng các đoạn tụng mà VAD bỏ qua (CPU), xuất phiếu nghe lại, không tự ghép | Chưa chạy trên Colab. Gợi ý `သာဓု` có thể sinh chữ không hề có trong audio |

Hai notebook đầu cần bundle dữ liệu riêng tư tải vào `/content`; không có trong repo. Notebook đoạn tụng chỉ cần một file audio.

| Notebook (`translation-burmese/`) | Nội dung | Trạng thái |
| --- | --- | --- |
| `AON_Translation_Compare.ipynb` | So NLLB-200, Hy-MT2, Gemma 4 trên khoảng 40 đoạn khó, xuất phiếu chấm mù | Chưa chạy trên Colab |

Notebook dịch không cần bundle riêng: tự tải văn bản công khai từ `dhamma_content`. Cần GPU T4. Phiếu chấm và khoá giữ ngoài repo.

## Quy tắc đánh giá

- Chọn model, epoch và cách decode chỉ trên dev. Test đóng băng, chỉ để báo cáo.
- Train/dev/test tách theo bài giảng, không trùng nhau.
- Nhãn do máy hỗ trợ tạo thì CER chỉ là mức khớp với nhãn, không phải độ chính xác so với người nghe chép.
- Kết quả thử nghiệm không tự động được dùng để xuất bản.
