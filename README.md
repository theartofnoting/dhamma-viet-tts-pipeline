# Dhamma Vietnamese TTS Pipeline

Hệ thống tự động hóa **tổng hợp giọng đọc Pháp thoại tiếng Việt** miễn phí API (`Cuongyd196/cit-voice-studio` / VieNeu-TTS v3 Turbo), chuẩn hóa **phát âm Pāli & tiếng Miến**, kiểm định chất lượng âm thanh tự động (QA). Kho này **không đăng audio** lên website; giọng đọc phát hành làm ở `dhamma_content` ([`docs/MAKE_VOICES.md`](https://github.com/theartofnoting/dhamma_content/blob/main/docs/MAKE_VOICES.md)).

## Aung Thu Kha — rà nguồn, bản dịch và chất lượng

[Hướng dẫn vận hành đầy đủ](training/aung-thu-kha/README.md) · [Flash QA Colab](training/translation-burmese/AON_Flash_Audio_Review.ipynb) · [Training & benchmark](training/README.md). Repo công khai; chỉ lưu code, tài liệu, tham chiếu và benchmark tổng hợp. Input/audio/biên nhận/keys giữ riêng; không tự chạy API tính phí hay xuất bản bản chưa kiểm.

## Kiến trúc tổng quan

```text
dhamma-viet-tts-pipeline/
├── GEMINI.md                     # Router điều hành & 5 nguyên tắc vận hành bắt buộc
├── OPERATION_HANDBOOK.md         # Cẩm nang vận hành chi tiết Local Laptop & Google Colab GPU
├── config/pipeline_config.json   # Cấu hình model, giọng Thái Sơn, QA & ngưỡng dung lượng
├── talks/                        # Pháp thoại: chép lời tiếng Miến, dịch Anh và Việt (xem talks/README.md)
├── books/                        # Sách: lấy về, dịch, kiểm tra, đối chiếu (xem books/README.md)
├── skills/                       # 6 kỹ năng chuẩn hóa cho Agent & quy trình vận hành
│   ├── pali-burmese-dict-sync/
│   ├── cit-viet-tts-synthesis/
│   ├── audio-quality-audit/
│   ├── talk-translation/
│   ├── book-translation/
│   └── book-translation-review/
├── dictionaries/                 # Nguồn từ điển CIT Voice Studio CSV & trình build từ điển
├── pipeline/                     # Gói Python sản xuất (chunking, SHA-256 cache, QA)
├── scripts/                      # Cài đặt một lệnh cho macOS/Linux (setup_local.sh) & Windows (setup_local.ps1)
├── colab/                        # Notebook Google Colab T4 GPU (Phase 2)
└── tests/                        # Unit test tự động (0 phụ thuộc GPU/mạng)
```

## Chạy nhanh trên Laptop Local

```bash
# 1. Cài đặt môi trường CPU (macOS / Linux)
bash scripts/setup_local.sh

# 2. Đồng bộ từ điển và kiểm tra Pāli/G2P trước khi tạo audio
.venv/bin/python -m pipeline.run_pipeline --content-repo ../dhamma_content --talks 1.004 --validate-only

# 3. Tạo audio & kiểm định QA tự động
.venv/bin/python -m pipeline.run_pipeline --content-repo ../dhamma_content --talks 1.004
```

## Chạy trên Google Colab GPU (Khuyên dùng cho bài dài 60–90 phút)

Mở [`colab/Dhamma_Viet_TTS_Colab.ipynb`](colab/Dhamma_Viet_TTS_Colab.ipynb) trên Google Colab (chọn **Runtime -> Change runtime type -> T4 GPU**), xem hướng dẫn chi tiết từng bước trong [`OPERATION_HANDBOOK.md`](OPERATION_HANDBOOK.md).

Xem [`GEMINI.md`](GEMINI.md) để nắm **5 Nguyên tắc vận hành** và bảng định tuyến tác vụ.
