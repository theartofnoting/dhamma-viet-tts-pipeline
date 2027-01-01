# GEMINI.md — Router Điều Hành Hệ Thống Voice Pháp Thoại Tiếng Việt

Bạn (AI Agent hoặc người vận hành) phải đọc tệp này **trước khi thực hiện bất kỳ thao tác nào** trên kho giải pháp `theartofnoting/dhamma-viet-tts-pipeline` hoặc đẩy dữ liệu sang kho web công khai `theartofnoting/dhamma_content`.

---

## 1. Sứ Mệnh & Kiến Trúc Hai Kho

- **Kho Giải Pháp Riêng Tư (`theartofnoting/dhamma-viet-tts-pipeline`)**: Chứa mã nguồn pipeline Python, từ điển phát âm Pāli/Miến (`dictionaries/`), quy trình kiểm định âm thanh (`pipeline/qa_audio.py`), bộ kỹ năng (`skills/`), trình cài đặt máy cá nhân (`scripts/`) và Notebook Google Colab GPU (`colab/Dhamma_Viet_TTS_Colab.ipynb`).
- **Kho Web Công Khai (`theartofnoting/dhamma_content`)**: Kho chứa trang web tĩnh GitHub Pages (`theartofnoting.com`). Pipeline đọc bản chép lời `*_viet.txt` từ kho này, kiểm tra từ điển SSOT, tổng hợp giọng đọc, kiểm định chất lượng và gửi **Pull Request** cập nhật file audio/metadata.

**Chia việc (chủ trang quyết định 1/1/2027):** mọi việc **dịch và kiểm tra bản dịch** làm ở kho này (`talks/`, `books/`). Việc tạo **giọng đọc** bằng WaveNet ở lại `dhamma_content` (`docs/MAKE_VOICES.md`). Không thêm script dịch vào `dhamma_content`.

---

## 2. Sáu Nguyên Tắc Vận Hành Bắt Buộc (Golden Rules)

1. **Zero-Gmail-Leak (Bảo mật tuyệt đối — ADR-009)**:
   - Không bao giờ ghi địa chỉ `@gmail.com` cá nhân, API key, token GitHub (`ghp_...`, `github_pat_...`), hoặc file credential vào bất kỳ file code, CSV, JSON, notebook, commit message hay log nào.
2. **Dictionary SSOT Before Audio (Từ điển là nguồn chân lý duy nhất)**:
   - Trước mọi lần tạo giọng nói, **luôn** chạy đồng bộ từ điển từ `dhamma_content` (`python -m pipeline.sync_dict_from_content`) và xác nhận `pali_viet_tts_dictionary.csv` đồng khớp với `src/data/paliExtracted.json` và `training/burmese_corrections.jsonl`.
   - Sau mọi lần chuyển âm / dịch bài pháp thoại mới, bắt buộc cập nhật từ điển tiếng Miến + Pāli và chạy `npm run dict:sync` bên `dhamma_content`.
3. **Zero Silent Pāli Corruption & Number Normalization (Không để lọt Pāli/English IPA hay đọc nhầm số bài thành hàng nghìn)**:
   - Không chạy tổng hợp audio khi `--validate-only` còn báo `leftover_pali > 0`, `unconverted_talk_numbers` (`Số 1.001` / `1.004`), hoặc `en_spans > 0` từ `sea-g2p`.
   - **Chuẩn hóa mã số bài pháp thoại:** Các mã dạng `Số 1.001`, `1.004`, `2.001`, `4.001` **phải** được `normalize_talk_numbers_for_tts()` chuyển thành dạng đọc từng chữ số có `"chấm"` (VD: `Số một chấm không không một`, `Số một chấm không không bốn`) để `sea-g2p` không đọc nhầm thành `"một ngàn không trăm lẻ..."` (nhưng giữ nguyên các con số hàng nghìn thực thụ như `1.000 năm`, `2.500 năm`).
   - **Âm tiết thuần Việt (Sayadaw / mượn tiếng Miến):** Tuyệt đối không dùng âm tiết lai ngoại ngữ như `ya` cho `Sayadaw` — ánh xạ chuẩn là `Sayadaw` → `Sa da đo`, `Sayadawgyi` → `Sa da đo chi`, `Sayadawkyi` → `Sa da đo ki` (với giọng Nam Bộ `Thái Sơn`, âm `da` đọc mượt thành `/ja/` tự nhiên, không bị khựng hay rơi vào `<en>`).
   - Mọi biến âm viết không dấu (như `citta-visuddhi`, `brahma-cariyā`, `Saṁyutta`) phải có mục ánh xạ sang âm tiết thuần Việt rõ chữ `r`, `y`, `đ`.
   - Trên CPU không có `avx512_vnni`, **cấm** dùng `v3turbo int8` cho bản phát hành (dùng `fp32`); ưu tiên giọng Nam (`Thái Sơn`) để bảo toàn âm `r` Pāli thay vì giọng Bắc (`r` → `z`).
4. **No Truncation — Split, Cache (SHA-256), Audit, Stitch (Tuyệt đối không cắt xén bài dài)**:
   - Bài pháp thoại dài (60–90 phút) **không bao giờ** bị cắt cụt nội dung. Phải tách câu/đoạn tự nhiên (`<= 240` ký tự/chunk), lưu cache từng chunk theo mã băm `SHA-256`, kiểm định từng chunk (đỉnh âm `peak`, mức `RMS`, khoảng lặng chết bên trong `<= 2.5s`, ngưỡng thời lượng chống lặp babble / chống nuốt chữ) và tự thử lại tối đa 3 lần trước khi ghép nối hoàn chỉnh.
5. **Storage Budget Guard (Bảo vệ giới hạn GitHub Pages `< 750 MB` / `< 950 MB`)**:
   - Đẩy file `.mp3` trực tiếp vào `dhamma_content/public/assets/.../1_viet/` **chỉ áp dụng** cho bài ngắn (`<= 5 MB`) và khi tổng `public/assets/` dự kiến **dưới `750 MB`**.
   - Với mọi bài dài (`60–90 phút`, `20–30 MB`) hoặc chạy hàng loạt nhiều bài: **bắt buộc** đẩy file MP3 lên Google Drive công khai và cập nhật `externalAudioUrls.viet` trong `public/content/archive.json` (đồng thời xóa file mẫu tạm nếu có trong `1_viet/` vì `catalog.ts` ưu tiên file cục bộ trước URL Drive).
6. **PR-First Publishing & Chế Độ Auto-Loop Push Thẳng `main` (`AUTO_PUBLISH_TARGET="main"`)**:
   - Mặc định ưu tiên đi qua nhánh riêng `feat/viet-tts-...` & Pull Request để GitHub Actions (`npm run verify`) xác nhận.
   - **Chế độ Colab Auto-Loop không cần canh tay (`AUTO_PUBLISH_TARGET="main"`):** Chỉ được phép push thẳng từng bài lên `main` khi maintainer chọn trực tiếp trên Colab và mỗi bài **đã vượt qua 100% cổng kiểm tra**: `audit_pronunciation_paragraphs` sạch + `qa_audio` đạt chuẩn + khớp 100% số đoạn/chunk + Zero-Gmail-Leak + xác minh Drive URL trả về `HTTP 200/206` (kèm auto `git pull --rebase` trước/khi push).

---

## 3. Bảng Định Tuyến Tác Vụ (Task Router)

| Ý định / Nhiệm vụ cần làm | Skill tham chiếu | Thành phần thực thi chính |
| :--- | :--- | :--- |
| Thêm bài giảng mới, đồng bộ từ điển Miến & Pāli | [`skills/pali-burmese-dict-sync/SKILL.md`](skills/pali-burmese-dict-sync/SKILL.md) | [`dictionaries/build_pali_viet_dict.py`](dictionaries/build_pali_viet_dict.py), [`pipeline/sync_dict_from_content.py`](pipeline/sync_dict_from_content.py) |
| Chạy tạo giọng nói tiếng Việt trên Laptop hoặc Colab GPU | [`skills/cit-viet-tts-synthesis/SKILL.md`](skills/cit-viet-tts-synthesis/SKILL.md) | [`pipeline/cit_tts_engine.py`](pipeline/cit_tts_engine.py), [`pipeline/run_pipeline.py`](pipeline/run_pipeline.py), [`colab/Dhamma_Viet_TTS_Colab.ipynb`](colab/Dhamma_Viet_TTS_Colab.ipynb) |
| Kiểm định chất lượng file MP3 (`ffprobe`, loudness, cắt clip 30s) | [`skills/audio-quality-audit/SKILL.md`](skills/audio-quality-audit/SKILL.md) | [`pipeline/qa_audio.py`](pipeline/qa_audio.py) |
| Xuất bản file MP3 qua Drive URL hoặc Repo + mở PR lên GitHub | [`skills/github-drive-publish/SKILL.md`](skills/github-drive-publish/SKILL.md) | [`pipeline/publish_to_github.py`](pipeline/publish_to_github.py) |
| Chép lời tiếng Miến và dịch pháp thoại sang Anh/Việt | [`skills/talk-translation/SKILL.md`](skills/talk-translation/SKILL.md) | [`talks/`](talks) |
| Dịch sách Anh → Việt bằng Gemini batch (**tốn tiền**, cần chủ trang đồng ý) | [`skills/book-translation/SKILL.md`](skills/book-translation/SKILL.md) | [`books/import/`](books/import), [`books/translate/`](books/translate) |
| Dò lỗi chữ trong sách bằng quy tắc (miễn phí) | [`books/README.md`](books/README.md) | [`books/check/`](books/check) |
| Đọc đối chiếu bản dịch sách, sửa chỗ đã duyệt | [`skills/book-translation-review/SKILL.md`](skills/book-translation-review/SKILL.md) | [`books/review/`](books/review) |

---

## 4. Quy Trình Chuẩn Trước Khi Kết Thúc Mọi Phiên

1. Đảm bảo không còn file rác tạm (`__pycache__`, `.wav`, `.tmp`), không lọt chuỗi `@gmail.com` hay đường dẫn tuyệt đối máy cá nhân.
2. Chạy kiểm tra đơn vị: `python -m unittest discover -s tests -v`.
3. Kiểm tra lại trạng thái `training/drive_pipeline_state.json` (chỉ đặt `vietAudio: true` cho bài đã hoàn chỉnh 100% và qua QA).
