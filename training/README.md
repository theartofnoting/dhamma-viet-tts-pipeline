# Training & quality assurance

Repo công khai: code, quy trình và benchmark tổng hợp; **không dữ liệu nguồn, audio, transcript, kết quả riêng tư, key hoặc checkpoint model**.

- [Aung Thu Kha — hướng dẫn vận hành](aung-thu-kha/README.md): source mapping, QA, checklist, glossary, packet, checkpoint, gate trước TTS/website.
- [Flash Audio Review](translation-burmese/AON_Flash_Audio_Review.ipynb): rà audio và bản dịch, default không tính phí.
- [Burmese ASR Optimized](asr-burmese/AON_Burmese_ASR_Optimized.ipynb), [TinyASR](asr-burmese/AON_TinyASR_Burmese.ipynb), [Chant Recovery](asr-burmese/AON_TinyASR_Chant_Recovery.ipynb): nghiên cứu ASR độc lập, không thay audio gốc.
- [Translation Compare](translation-burmese/AON_Translation_Compare.ipynb): so model; không tự đưa bản dịch thử nghiệm lên web.
- [Benchmark 30/12](AON_ASR_TRANSLATION_BENCHMARK_2026-12-30.md): kết quả tổng hợp, không phải độ chính xác toàn bộ corpus.

Mọi notebook nghiên cứu cần đúng môi trường và input đã được phép; không xem việc notebook được commit là đã chạy sản xuất. Train/dev/test tách theo bài, chọn model trên dev, test đóng băng; nhãn máy không phải lời chép độc lập.
