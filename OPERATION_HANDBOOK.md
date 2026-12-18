# OPERATION HANDBOOK — Cẩm Nang Vận Hành Pipeline Voice Tiếng Việt

Tài liệu hướng dẫn đầy đủ cho cả **Phase 1 (Chạy Local trên Laptop)** và **Phase 2 (Chạy GPU miễn phí trên Google Colab)** nhằm chuyển đổi các bài Pháp thoại `*_viet.txt` sang audio tiếng Việt chất lượng cao với phát âm Pāli & tiếng Miến chính xác.

---

## 1. Sơ Đồ Kiến Trúc & Luồng Dữ Liệu

```mermaid
flowchart LR
    RepoWeb["theartofnoting/dhamma_content\n(*_viet.txt + archive.json + state.json)"] --> DictSync["1. Dictionary Sync Gate\n(pali_viet_tts_dictionary.csv + sea-g2p)"]
    DictSync --> Validate{"Leftover Pali = 0\n& en_spans = 0?"}
    Validate -- Sai --> FixDict["Cập nhật CURATED trong\ndictionaries/build_pali_viet_dict.py"]
    FixDict --> DictSync
    Validate -- Đạt --> Split["2. Chia đoạn thông minh\n(câu <= 240 ký tự, KHÔNG cắt xén)"]
    Split --> Synth["3. CIT Voice Studio v3turbo fp32\n(Giọng Thái Sơn + Cache SHA-256)"]
    Synth --> ChunkQA["4. Audio QA từng chunk\n(peak, RMS, gap <= 2.5s, chống lặp)"]
    ChunkQA --> Stitch["5. Nối + Loudnorm -16 LUFS\n-> MP3 mono 24kHz 64kbps"]
    Stitch --> FinalQA["6. QA tổng thể & Clip nghe thử 30s"]
    FinalQA --> Route{"Bài ngắn <= 5 MB\n& Assets < 750 MB?"}
    Route -- Có --> RepoPR["Đẩy MP3 vào 1_viet/\n+ Mở PR trên GitHub"]
    Route -- Không (Bài dài 60-90p) --> DrivePR["Upload MP3 lên Google Drive\n+ Gắn externalAudioUrls.viet vào archive.json qua PR"]
    RepoPR --> Site["theartofnoting.com\n(GitHub Pages tự deploy)"]
    DrivePR --> Site
```

---

## 2. Phase 1: Cài Đặt & Chạy Full Solution Trên Laptop Cá Nhân

### 2.1 Yêu cầu hệ thống
- **Python**: `3.10`, `3.11` hoặc `3.12` (không dùng 3.13+ nếu wheel ONNX/sea-g2p chưa hỗ trợ).
- **FFmpeg & FFprobe**: Có sẵn trên `PATH`:
  - **macOS**: `brew install ffmpeg git gh`
  - **Ubuntu/Debian**: `sudo apt-get update && sudo apt-get install -y ffmpeg git gh python3-venv`
  - **Windows 10/11**: `winget install Gyan.FFmpeg Git.Git GitHub.cli Python.Python.3.12`
- **Thư mục song song khuyên dùng** trên laptop:
  ```text
  workspace/
  ├── dhamma_content/             # git clone https://github.com/theartofnoting/dhamma_content.git
  └── dhamma-viet-tts-pipeline/   # git clone https://github.com/theartofnoting/dhamma-viet-tts-pipeline.git
  ```

### 2.2 Cài đặt một lệnh (One-shot Setup)
- **macOS / Linux**:
  ```bash
  cd dhamma-viet-tts-pipeline
  bash scripts/setup_local.sh
  ```
- **Windows PowerShell**:
  ```powershell
  cd dhamma-viet-tts-pipeline
  .\scripts\setup_local.ps1
  ```
Script cài đặt sẽ tự tạo `.venv/`, clone `Cuongyd196/cit-voice-studio` vào `.vendor/cit-voice-studio`, cài các gói trong `requirements-cpu.txt` (ghim chặt `tokenizers==0.22.2` để tránh lỗi API của bản `1.0.0`) và kiểm tra `sea-g2p`.

### 2.3 Các lệnh vận hành hằng ngày trên Laptop

1. **Kiểm tra từ điển & G2P trước khi tạo audio (`--validate-only`):**
   ```bash
   .venv/bin/python -m pipeline.run_pipeline \
     --content-repo ../dhamma_content \
     --talks 1.001,1.002,1.004 \
     --validate-only
   ```
2. **Chạy thử 1 đoạn Pāli nhanh (dry-run hoặc trích đoạn `--segments`):**
   ```bash
   .venv/bin/python -m pipeline.cit_tts_engine \
     --content-repo ../dhamma_content \
     --talks 1.001 --segments 0,82-88 \
     --output outputs/test_1.001.mp3
   ```
3. **Chạy hoàn chỉnh 1 bài ngắn hoặc vòng lặp các bài chưa có voice (`--talks pending`):**
   ```bash
   .venv/bin/python -m pipeline.run_pipeline \
     --content-repo ../dhamma_content \
     --talks 1.004 \
     --output-dir outputs
   ```
   > **Lưu ý tốc độ CPU Laptop**: Không có GPU NVIDIA, `v3turbo fp32` chạy khoảng **RTF `1.1–1.3`** (bài 80 phút mất ~95–105 phút CPU). Với các bài 60–90 phút, hãy chuyển sang **Phase 2 (Google Colab T4 GPU)** để nhanh hơn **10×–20×** mà vẫn giữ 100% chất lượng `fp32`!
4. **Kiểm tra QA file MP3 bất kỳ & cắt 3 clip 30s (đầu/giữa/cuối) để nghe kiểm chứng:**
   ```bash
   .venv/bin/python -m pipeline.qa_audio outputs/1.004_Dhamma_Talk_viet.mp3 \
     --text ../dhamma_content/public/assets/discourses/text/Aung\ Thu\ Kha/1.004_Dhamma_Talk_viet.txt \
     --extract-clips preview_clips/1.004
   ```
5. **Xuất bản lên GitHub (`dhamma_content`):**
   - **Cách A — Bài dài qua Google Drive ID (Khuyên dùng):**
     ```bash
     .venv/bin/python -m pipeline.publish_to_github \
       --content-repo ../dhamma_content \
       --talk 1.001 \
       --mp3 outputs/1.001_Dhamma_Talk_viet.mp3 \
       --mode drive \
       --drive-file-id <GOOGLE_DRIVE_FILE_ID> \
       --create-pr
     ```
   - **Cách B — Bài ngắn (`<= 5 MB`) đẩy thẳng vào repo:**
     ```bash
     .venv/bin/python -m pipeline.publish_to_github \
       --content-repo ../dhamma_content \
       --talk 1.004 \
       --mp3 outputs/1.004_Dhamma_Talk_viet.mp3 \
       --mode repo \
       --create-pr
     ```

---

## 3. Phase 2: Quy Trình Chạy Trên Google Colab GPU

Notebook chuẩn nằm sẵn tại [`colab/Dhamma_Viet_TTS_Colab.ipynb`](colab/Dhamma_Viet_TTS_Colab.ipynb). Dưới đây là lời giải chi tiết cho 4 câu hỏi kiến trúc của Phase 2:

### 3.1 Bước 1 — Loop tuần tự toàn bộ bài chưa có tiếng Việt (`pending`: Folder 01, 02, 04) & Soi từ đọc sai
- Cell 2 clone `theartofnoting/dhamma_content` (hoặc `git pull` mới nhất) và `discover_pending_talks()` quét **toàn bộ `*_viet.txt`** trong `public/assets/discourses/text/Aung Thu Kha/` kết hợp `public/content/archive.json` và các file `training/drive_*_state.json`.
- Nếu `TARGET_TALKS = "pending"`, pipeline tự gom tất cả bài chưa có audio tiếng Việt (thuộc Folder 01, 02, 04), hỗ trợ sắp xếp `shortest_first` (ngắn làm trước) hoặc `series_order`.
- **Hướng dẫn tự kiểm tra từ đọc sai (Cell 4 — chạy trước khi tốn thời gian GPU):**
  1. Cell 4 chạy `audit_pronunciation_paragraphs` cho từng bài, tự chuẩn hóa mã bài (`Số 1.001` → `Số một chấm không không một`, tránh bị đọc thành *"một ngàn không trăm lẻ một"*) và in sẵn **tiêu đề đã chuẩn hóa** của 5 bài đầu để mắt thường kiểm tra ngay.
  2. Chặn ngay nếu còn `leftover_pali > 0` hoặc `unconverted_talk_numbers` (số `X.YYY` chưa được chuyển sang đọc từng chữ số).
  3. Liệt kê toàn bộ thẻ `<en>...</en>` từ `sea-g2p` và các âm tiết nghi ngờ đọc sai (`Sayadaw` thô hoặc âm tiết không thuần Việt như `ya` thay cho `da`). Khi thấy từ lạ đọc chưa chuẩn, chỉ cần bổ sung cặp `(từ gốc, cách đọc thuần Việt)` vào `CURATED` trong [`dictionaries/build_pali_viet_dict.py`](dictionaries/build_pali_viet_dict.py) (ví dụ `Sayadaw` → `Sa da đo`).

### 3.2 Bước 2 — Xử lý file text dài 60–90 phút: Chia đoạn, Cache, Kiểm định, Ghép nối (KHÔNG cắt xén như thử nghiệm)
So sánh trực tiếp với file tham chiếu `make_tts.py`:
- **Nguyên tắc giống hệt `make_tts.py`**: Không bao giờ "truncate" (cắt bỏ bớt nội dung bài). "Truncate" theo nghĩa kỹ thuật đúng phải là **cắt nhỏ văn bản dài thành từng đoạn ngắn an toàn (`chunking`) → tổng hợp từng chunk → kiểm định từng chunk → ghép nối tuần tự (`stitching`)**:
  - `make_tts.py` (Google Cloud Chirp3-HD) cắt câu tối đa `<= 750 bytes` để tránh AudioLM bị lặp chữ/nói nhảm, cache `.tts_cache/seg_*.wav` bằng mã băm SHA-256, chạy `audit_segment_wav` (đỉnh amplitude, RMS, khoảng lặng chết `<= 2.5s`, độ dài chống lặp), rồi mới gọi `merge_segments_atomic`.
  - Pipeline của chúng ta áp dụng **đúng bộ cơ chế đó** cho `CIT Voice Studio v3turbo fp32`:
    1. **Tách câu/đoạn thông minh (`split_paragraph_for_tts`)**: Đoạn nào dài hơn `240` ký tự được tách tại dấu ngắt câu (`. ! ? …`), nếu vẫn dài thì tách tại dấu `, ; :`, đảm bảo mỗi chunk truyền vào `v3turbo` ngắn gọn, giữ vững ngữ điệu và không bao giờ vượt ngưỡng sinh khung hình.
    2. **SHA-256 Disk Cache trên Google Drive**: Mỗi chunk WAV được lưu tại `/content/drive/MyDrive/dhamma_tts_workspace/cache/<talk_id>/chunk_<sha256>.wav`. Nếu Colab bị rớt mạng / hết GPU giữa chừng ở phút thứ 70, **lần chạy lại bỏ qua toàn bộ chunk đã đạt QA và chỉ tạo nốt phần còn lại**.
    3. **Acoustic QA 4 tầng cho từng chunk (kế thừa từ `make_tts.py`)**: Kiểm tra `dur >= 0.25s`, `peak >= 0.015`, `rms >= 0.0025`, **khoảng lặng chết bên trong `<= 2.5s`**, chống lặp babble (`dur <= max(14, chars*0.25 + 10)`) và chống nuốt chữ (`dur >= chars*0.022`). Sai là tự tạo lại tối đa 3 lần (giảm temperature `0.75 -> 0.65 -> 0.55`).
    4. **Gắn nối chuẩn hóa (`stitch + loudnorm`)**: Cắt khoảng lặng thừa bằng ngưỡng thấp `0.0005` + đệm `80 ms` (để không cụt âm đầu như chữ `s` trong `samādiyāmi`), chèn `200 ms` giữa các câu trong đoạn và `500 ms` giữa các đoạn, xuất MP3 mono 24 kHz 64 kbps chuẩn phát thanh `-16 LUFS`.

### 3.3 Bước 3 — QA Tự động & Chế Độ Auto-Loop Push Thẳng `main` Không Cần Canh Tay
- **QA Tự động bằng Code (`0` tốn AI Credit):** Xác minh file MP3 đủ 100% số đoạn/chunk, `ffprobe` báo chuẩn `mp3 / 24000 Hz / mono / 64 kbps`, tổng thời lượng khớp văn bản (~13–16 ký tự/giây), và `volumedetect` chuẩn (`-24 dB` đến `-12 dB`).
- **Auto-Loop Cuốn Chiếu trên Colab (`AUTO_PUBLISH_TARGET="main"`):** Ngay sau khi xong **từng bài** và vượt qua QA, Cell 5 tự động chọn đường xuất bản (`<= 5 MB` → commit vào repo; `> 5 MB` → upload Google Drive Public + cập nhật `archive.json`) và **push thẳng lên nhánh `main`** (có `git pull --rebase` tự động). Có thể bật `AUTO_PUBLISH_TARGET="pr"` nếu muốn duyệt từng PR, hoặc `"off"` để nghe thử **Cell 6** (3 clip 30s) rồi mới xuất bản ở **Cell 7**.

### 3.4 Bước 4 — Upload file voice lên GitHub đúng quy trình như thế nào?
Trang web `theartofnoting.com` có 2 đường cấp audio trong `src/shared/catalog.ts`, kèm giới hạn cứng trong `scripts/audit-site-integrity.ts` (**cảnh báo ở `750 MB`, chặn deploy ở `950 MB`** trong `public/assets/`):

| Loại bài | Dung lượng 1 file MP3 (64 kbps) | Cách đẩy đúng quy trình (`PUBLISH_MODE="auto"`) | Cập nhật metadata |
| :--- | :--- | :--- | :--- |
| **Bài ngắn** (`< 10 phút`, ví dụ `1.004`) | `<= 5 MB` | Đẩy trực tiếp vào `public/assets/discourses/audio/Aung Thu Kha/<series>_viet/` | `vietAudio: true` trong file state tương ứng (nếu có) |
| **Bài dài** (`60–90 phút`, ví dụ `1.001`, `1.002`) | `~25–40 MB / bài` | **Upload lên Google Drive (chia sẻ Public Viewer)** → lấy `fileId` → gắn link `drive.usercontent.google.com/download?id=<FILE_ID>&export=download&confirm=t` | `externalAudioUrls.viet` trong `public/content/archive.json` + xóa bản mẫu tạm (nếu có) trong `1_viet/` + đặt `vietAudio: true` |

> **Cảnh báo quan trọng về `catalog.ts`**: `mergeDiscourseWithMeta()` chỉ dùng `externalAudioUrls.viet` khi **không có file cùng ngôn ngữ trong thư mục repo `1_viet/`**. Do đó, `pipeline/publish_to_github.py` ở chế độ `drive` sẽ **tự động xóa file sample tạm trong `1_viet/`** (nếu tồn tại) để trang web phát đúng bản full trên Google Drive!

---

## 4. Quy Trình Cập Nhật Từ Điển Sau Mỗi Bài Pháp Thoại (SOP)

Mỗi khi hoàn tất phiên âm tiếng Miến + dịch tiếng Anh/Việt cho một bài mới (ví dụ `1.011`, `2.013`) hoặc phát hiện từ đọc sai (`Sayadaw`, số `1.001`):
1. Bổ sung lỗi ASR tiếng Miến vừa phát hiện vào `dhamma_content/training/burmese_corrections.jsonl` (dòng JSONL mới, không chứa thông tin cá nhân).
2. Bổ sung từ Pāli mới vào `dhamma_content/src/data/paliExtracted.json`.
3. Chạy cập nhật từ điển CSV CIT bên repo pipeline:
   ```bash
   python -m pipeline.sync_dict_from_content --content-repo ../dhamma_content --push-to-content
   ```
   (Nếu nghe thấy từ Pāli/Miến đọc chưa chuẩn hoặc xuất hiện `<en>`, thêm vào `CURATED` trong [`dictionaries/build_pali_viet_dict.py`](dictionaries/build_pali_viet_dict.py) bằng **100% âm tiết thuần Việt** — VD `Sayadaw` → `Sa da đo` — rồi chạy lại lệnh trên).
4. Chạy đồng bộ & kiểm định bắt buộc bên `dhamma_content`:
   ```bash
   cd ../dhamma_content
   npm run dict:sync
   npm run verify
   ```

---

## 5. Xử Lý Sự Cố Thường Gặp (Troubleshooting)

- **`AttributeError: module 'tokenizers' has no attribute ...` hoặc lỗi `Tokenizer.encode` khi chạy `cit-voice-studio`**:
  - Kiểm tra `pip show tokenizers`: bắt buộc phải là **`tokenizers==0.22.2`** (`tokenizers==1.0.0` làm vỡ `onnx_runtime_lite.py`).
- **Âm thanh bị rè kim loại / sai âm `veramaṇī` trên CPU laptop**:
  - CPU không có tập lệnh `avx512_vnni` sẽ bị méo tiếng với bản lượng tử hóa `int8`. Luôn dùng `--precision fp32` (hoặc chạy GPU PyTorch trên Colab).
- **Chữ `r` tiếng Pāli bị đọc thành `z` (`gia-ta-na`, `sa-za-năm`)**:
  - Do chọn giọng miền Bắc (`Đức Trí`, `Thiền Tâm Đức`, `Anh Khôi`). Giữ nguyên giọng mặc định **`Thái Sơn`** (Nam Bộ).
- **Colab bị ngắt kết nối (timeout 90 phút hoặc giới hạn T4 hàng ngày) giữa bài 80 phút**:
  - Không mất công chạy lại từ đầu: mở lại Colab, gắn lại Google Drive (Cell 2) và chạy lại Cell 6 — cache SHA-256 trong `MyDrive/dhamma_tts_workspace/cache/` sẽ tự nối tiếp phần còn lại.
- **Website vẫn phát bản mẫu 2.5 phút dù đã thêm link Drive vào `archive.json`**:
  - Kiểm tra xem file `*_viet.mp3` cũ vẫn còn nằm trong `public/assets/discourses/audio/Aung Thu Kha/1_viet/` hay không; cần xóa file mẫu cũ khi chuyển sang `externalAudioUrls.viet`.
