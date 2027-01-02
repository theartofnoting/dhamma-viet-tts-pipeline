# Aung Thu Kha — quy trình vận hành từ nguồn đến phát hành

**Mục tiêu:** bảo toàn pháp thoại gốc; tận dụng các bản Miến/Anh/Việt đã có, rà bằng chương trình trước khi dùng model; không dịch lại hàng loạt. Code và hướng dẫn trong repo này; bằng chứng, audio, transcript nguồn, queue, nhật ký, phiếu rà riêng trong Drive. Repo công khai, không commit dữ liệu đào tạo, key, link quyền riêng tư hoặc biên nhận chi tiết.

## 1. Bản đồ hệ thống và nơi lưu
- Repo `dhamma_content`: dữ liệu sách/pháp thoại, bản nháp EN–VI trong `training/translation-drafts/aung-thu-kha/20270101/`. Chỉ bản được duyệt mới chuyển vào vùng public theo quy định hiện tại; Pages audit không được nới lỏng.
- Repo này: `training/asr-burmese/` thử ASR, `training/translation-burmese/` so mô hình dịch và Notebook Flash QA, `training/aung-thu-kha/` quản lý bước kiểm tra, `pipeline/` TTS sản xuất cũ.
- Drive riêng: audio nguyên gốc, RAW Miến, bản EN/VI, ZIP, biên nhận QA, `review_progress.csv`, checkpoint và manifest. Không đưa vào GitHub.
- Spreadsheet `AON Gemini Task Ledger PRIVATE 2026-12-31`: `TALK_REVIEW` là một dòng/bài; `TASKS` là hàng giao việc theo mã task, owner, SHA, nguồn, output, trạng thái; `SPAN_QUEUE` là cấp đoạn. Không dùng thứ tự hàng làm mã định danh; không ghi đè người khác. Một work item chỉ có một người xử lý tại một thời điểm.

## 2. Các bước và đường đi dữ liệu
| Bước | Input | Xử lý | Output/điều kiện |
|---|---|---|---|
| A. Định danh | Folder 1, 5, 6; Drive/Archive | ADR-026 so đầu–giữa–cuối nội dung, không chỉ MD5/tên/dung lượng. Giữ audio nguyên. | Source mapping xác minh, SHA256, ID, thời lượng. HOLD nếu khác bản/thiếu phép. |
| B. Tìm bản đã có | Drive, NotebookLM, bản GitHub | Đếm P001…PN, đối chiếu ranh giới, vai người nói, nguồn. Không tự dịch lại nếu đã có. | RAW/EN/VI nguyên văn, riêng từng ngôn ngữ. |
| C. Chuẩn hóa | Bản gốc và bản nháp | Chạy `clean_drafts.py`: chỉ sửa lỗi trích dẫn/format có chứng cứ; giữ số thật, Pāli, nguyên đoạn tụng, UNCERTAIN, speaker. | Diff trước/sau, SHA, bản backup; draft có thể lưu ngoài vùng website. |
| D. Rà văn bản | Cặp EN/VI và RAW, 3 file tham chiếu | Code kiểm cấu trúc, rồi reviewer độc lập so từ Miến đến Anh/Việt. | Phiếu per span PASS/FAIL/UNKNOWN; PASS text không phải PASS audio. |
| E. Rà audio | Audio exact SHA + RAW + EN/VI | Chọn đoạn nghi vấn trước; TinyASR/NotebookLM/Gemini chỉ là công cụ hỗ trợ. Flash Flex chạy khi được duyệt ngân sách. | Bằng chứng nghe, timestamp thật, lỗi âm/tụng/người nói. Không có mốc thì UNKNOWN. |
| F. Gate trước phát hành | File pin + phiếu độc lập + quyền/owner approval | `aon_workflow.py gate`; sửa nguồn/rule, kiểm lại các đoạn bị ảnh hưởng. | ELIGIBLE_FOR_MANUAL_RELEASE hoặc HOLD. Không tự publish. |
| G. TTS/video | Bản đã qua gate | Dùng pipeline TTS cũ; bỏ dịch phần tụng mở đầu nhưng giữ nguyên audio tụng; đồng bộ timeline TXT và giọng đọc, không dựng trùng. | TTS QA, ghép/kiểm audio, lưu Drive/Archive; video tên theo nội dung; website CI và lịch YouTube đã thống nhất. |

## 3. Chạy máy kiểm tra trước, không tốn API
Từ repo pipeline:
```bash
python training/aung-thu-kha/aon_workflow.py --out /path/PRIVATE/draft_audit.json audit-drafts ../dhamma_content/training/translation-drafts/aung-thu-kha/20270101
python training/aung-thu-kha/aon_workflow.py --out /path/PRIVATE/ledger_check.json check-ledger /path/PRIVATE/TALK_REVIEW.csv
```
Xuất TALK_REVIEW ra CSV riêng; không lưu CSV thật trong repo. Cột tổng đoạn “Chưa rõ” là UNKNOWN, không phải 0; đã rà/ tổng không hợp lệ hoặc lệch cột thì BLOCK. `STRUCTURE_OK_ONLY` chỉ là đủ cấu trúc P và nhãn; không xác nhận đúng nghĩa, audio, quyền hay đã phát hành. Exit 2 khi còn HOLD. Mỗi kết quả lưu private, chỉ sửa đúng dòng/mã bài sau khi đọc lại trạng thái.

### Ba từ điển đúng vai trò
`references/burmese_common_errors.tsv` (lỗi Miến thường gặp), `references/pali_to_vi.tsv`, `references/pali_to_en.tsv`. Đây là view sinh từ nguồn hiện có của content repo, kèm SHA Git blob; gốc vẫn ở content repo. Từ điển TTS phát âm **khác** từ điển nghĩa. Mục trích xuất tự động chưa được xác minh độc lập phải có nhãn EXTRACTED_UNVERIFIED_REFERENCE; lỗi chính tả không tự thay từ theo regex. Rà lại audio + từ điển chuẩn, chỉ bổ sung correction có bằng chứng, sau đó refresh:
```bash
python training/aung-thu-kha/refresh_references.py ../dhamma_content training/aung-thu-kha/references
```
Script xuất đúng ba TSV; Flash chọn tối đa 30 mục liên quan mỗi bảng, gửi nhãn nguồn và không tự thay thế. Dùng checkout content đã pin commit. Các nghĩa Pāli kiểm từ văn bản chuẩn và không có dữ liệu phát âm được lưu trong danh sách `PALI_TRANSLATION_REFERENCES` của chính `src/data/paliGlossary.ts` (không thêm từ điển thứ tư hoặc flashcard/TTS). Hai TSV EN/VI ghi `VERIFIED_TEXT_REFERENCE_NOT_AUDIO`, kèm Git blob và nguồn đọc độc lập. Phân biệt thuật ngữ ngắn với dạng đầy đủ `-visuddhi`; nghĩa từ điển chỉ là tham chiếu theo ngữ cảnh, không thay lời nói hoặc tự sửa ASR. Để đưa vào Flash prompt, dùng đúng `REFERENCE_DIR` đã pin, không bỏ UNCERTAIN khi âm thanh chưa đủ.

## 4. Chuẩn bị packet cho agent không đọc ZIP
Chỉ trích đúng member theo SHA đã xác nhận và phạm vi task. Manifest riêng có `task_key`, `archive_sha256`, `scope` (mã P), `members` chứa `span`, `lang` MY/EN/VI, `path`, `sha256`. Không lấy file nguồn khác khi SHA chưa khớp. 
```bash
python training/aung-thu-kha/extract_task_packet.py /path/PRIVATE/source.zip /path/PRIVATE/task_spec.json /path/PRIVATE/task_packet.txt
```
Code chặn member thiếu/ngoài phạm vi, không giải nén ra đường dẫn tự do, không ghi đè. Lưu packet ở thư mục quyền riêng đã được chủ cho phép (không đổi sharing), thêm link vào dòng TASKS, giữ SHA ZIP và packet riêng. Agent cập nhật I–O đúng task, không đánh dấu đã nghe nếu chỉ đọc text.

## 5. Flash Flex trên Colab — chỉ rà, không dịch
Mở [AON_Flash_Audio_Review.ipynb](../translation-burmese/AON_Flash_Audio_Review.ipynb) từ main. Chạy các cell tạo code và test, mount Drive bằng tài khoản có quyền; đặt `INVENTORY`, `DEST`, `OUT` vào Drive riêng. Chép ba TSV từ training/references vào `REFERENCE_DIR`; chỉnh đường dẫn theo Drive thực tế. Inventory có audio ID + SHA, native RAW Doc ID, Git ref commit và 2 blob SHA, hai cờ mapping/permission, `ranges` là mảng [start,end] tính giây, null chỉ khi nghe tới cuối. Ví dụ header nằm trong [drive_inventory_example.csv](../translation-burmese/flash_audio_review/drive_inventory_example.csv). Không đưa ID riêng vào repo.

Chạy dry run trước, kiểm `plan.json`, `review_progress.csv`, `summary.json`, nguồn nào HOLD. Nếu được chủ duyệt chi phí mới, mới đặt RUN_PAID=True, MAX_CALLS, MAX_TOTAL_TOKENS, MAX_USD, key qua Secret Manager. Mặc định Flex MEDIUM; không tự Standard, không tự retranslate, no blind retry. Dùng cùng OUT để resume; không xoá receipt/lock nếu request chưa rõ, đối chiếu usage trước. Giá và quota phải xác minh lúc chạy; số token reserve không phải hóa đơn tuyệt đối. Mỗi lần hoàn thành lưu luôn output/receipt; kết quả UNKNOWN hoặc FAIL không đổi thành PASS. Không tự chạy Apps Script/Colab khi chưa cấp nguồn và hạn mức mới.

## 6. Phiếu nghiệm thu trước TTS và website
**Manifest riêng:** `talk_id`; `folder_transfer` true/false, nếu true thêm `adr026_start_middle_end` ba `MATCH`; `artifacts` gồm audio/raw/en/vi/timeline, mỗi mục có `path` tương đối và `sha256`. Năm SHA phải khác nhau từng đôi: dùng chung một file, hoặc hai file cùng nội dung, là HOLD.

**Receipt riêng:** cùng `talk_id`; `source_sha256` là map SHA đúng của năm file trên; `author` khác `reviewer`, `reviewer_kind`: `HUMAN`; `issues_open`: 0; `owner_approval` gồm `decision`: `APPROVED`, `approved_by`, `reference`; `checks` có đủ mapping/audio_full/burmese_spelling/en_fidelity/vi_fidelity/omission_addition/polarity_numbers/pali/speaker_privacy/recitation/timestamps/rights/dictionary, mỗi mục `status`: `PASS` và `evidence`.

**Bằng chứng phải là file.** Mỗi `checks.<mục>.evidence` và `owner_approval.reference` là `{"path": "...", "sha256": "..."}`. File nằm trong thư mục chứa manifest (đường dẫn tương đối, không `..`, không symlink ra ngoài), không rỗng, SHA khớp. Chữ ghi chú suông không được chấp nhận.

Nội dung file là JSON, một file có thể chứng minh nhiều mục (ví dụ dữ liệu giả, SHA viết tắt):
```json
{
  "talk_id": "1.999",
  "covers": ["mapping", "audio_full", "owner_approval"],
  "source_sha256": {"audio": "<sha>", "raw": "<sha>", "en": "<sha>", "vi": "<sha>", "timeline": "<sha>"}
}
```
`covers` dùng tên mục trong `checks`, và `owner_approval` cho phần chủ duyệt. `source_sha256` phải khớp cả năm file hiện tại, nên sửa một file nguồn thì phải làm lại bằng chứng. Được thêm trường ghi chú khác.

```bash
python training/aung-thu-kha/aon_workflow.py --out /path/PRIVATE/release_gate.json gate /path/PRIVATE/manifest.json /path/PRIVATE/review_receipt.json --release-manifest /path/PRIVATE/release_manifest.json
```
`--release-manifest` (tùy chọn) chỉ ghi khi `ELIGIBLE_FOR_MANUAL_RELEASE`: mã bài, tên và SHA-256 của năm file, SHA của receipt. Không có tên người, email, link hay đường dẫn; vì vậy đừng đặt tên người vào tên file. Khi HOLD, bản cũ tại đúng đường dẫn đó bị xóa (chỉ xóa file do gate tạo). `dhamma_content` chỉ nhận file có tên và SHA khớp manifest này.

Gate kiểm đủ biên nhận + exact bytes; không xác thực người ký hoặc chứng minh nội dung bằng chứng là thật, và không tự publish. Người chịu trách nhiệm duyệt phải kiểm nguồn/biên nhận độc lập. HOLD không được đưa vào public/TTS. Giọng đọc phát hành làm ở `dhamma_content` (`docs/MAKE_VOICES.md`), kiểm bản chữ và timeline với audio, giữ bản gốc bất biến. Chỉ merge nội dung website qua kiểm CI hiện hữu; tuyệt đối không nới audit để cho qua bản chưa đạt.

## 7. Tiếp quản và kiểm thử
```bash
python -m unittest discover -s training/aung-thu-kha -v
python -m unittest discover -s training/translation-burmese/flash_audio_review -v
python training/aung-thu-kha/check_repo_hygiene.py
```
CI chạy offline, không gọi Gemini. Khi runtime mất kết nối: xem TASKS/CSV/receipt, kiểm lại hash, tiếp đoạn chưa hoàn thành; không chạy lại phần đã có hoặc tạo phí lặp. Cập nhật nguồn, output, tiến độ thực tế; không xem đơn vị giao việc là đã hoàn thành. Không có dữ liệu/credential thì HOLD thay vì đoán.

## 8. Báo cáo phần còn thiếu, đối chiếu ba tab

Xuất từng tab TALK_REVIEW, SPAN_QUEUE, TASKS thành CSV riêng. Chạy từ repo pipeline, output ngoài repo:

```bash
python training/aung-thu-kha/report_gaps.py --talks /path/PRIVATE/TALK_REVIEW.csv --spans /path/PRIVATE/SPAN_QUEUE.csv --tasks /path/PRIVATE/TASKS.csv --outdir /path/PRIVATE/gap_snapshot
```

Tạo `talk_gap_report.csv` (mỗi bài: trạng thái nguồn, kế hoạch trừ số đã rà, mã P chưa có dòng SPAN_QUEUE, task và bước tiếp) và `gap_summary.json` (đếm, schema, duplicate, pin snapshot). Chỉ ghi nhận chênh lệch sổ: thiếu dòng SPAN_QUEUE không chứng minh thiếu bản dịch; không tự thêm PASS hoặc phiên bản mới. Các giá trị gate trống/HOLD không được coi là chứng nhận. Tạo thư mục snapshot mới mỗi lần; không commit dữ liệu riêng. Chạy script miễn phí, không gọi API.
