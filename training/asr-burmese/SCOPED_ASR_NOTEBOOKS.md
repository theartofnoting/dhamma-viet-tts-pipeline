# TinyASR, Whisper và MMS: notebook rà bản chép tiếng Miến

Ba notebook lưu **mã nguồn mẫu**, không lưu dữ liệu của dự án, lịch thực thi,
kết quả các cell, ID Drive, mật khẩu, khóa API hoặc bản chép thực tế.
Đây là bản chuyển đổi an toàn từ quy trình đã dùng, không phải bản sao byte-for-byte
của notebook riêng tư (lần tải bản gốc không hoàn tất). Không sửa notebook Colab
đang có của người dùng.

## Cách dùng

1. Tạo một checkout riêng của repository trên Colab hoặc máy làm việc có Python,
   ffmpeg/ffprobe, numpy và (với TinyASR) Rust/cargo. Để sẵn checkout tại thư mục
   AON_REPO_ROOT (Colab mặc định /content/dhamma-viet-tts-pipeline).
2. Nếu dùng Colab, gắn Drive bằng chức năng chính thức của Colab trong một cell
   do bạn kiểm soát. Chuẩn bị manifest và thư mục kết quả **riêng tư, bên ngoài
   repository**, chỉ cho tài khoản được phép truy cập. Kiểm tra quyền chia sẻ.
3. Sao chép `scoped_asr_manifest.example.json` ra vị trí riêng tư, điền đường dẫn
   chính xác của tệp audio và bản Miến RAW, mã job, SHA-256 của tệp gốc và từng
   khoảng UTF-16 đã duyệt, và cửa sổ tìm kiếm audio bằng giây. Mã mẫu chỉ là
   dữ liệu giả, hash toàn số 0 sẽ bị từ chối. Đoạn RAW phải dùng cùng bytes
   đã chốt, không tự chuẩn hóa Unicode hay xuống dòng trước khi tính hash.
4. Chọn notebook TinyASR để kiểm máy nhận giọng, hoặc Whisper để đọc độc lập.
   Mở notebook, chạy từng cell; nhập ba đường dẫn riêng tư vào ô nhập lúc chạy.
   Không điền trực tiếp đường dẫn/ID dữ liệu hoặc khóa vào cell đã lưu.
5. Kết quả chỉ được lưu ở thư mục riêng đã chọn: TXT, JSON và biên nhận SHA.
   Kiểm tra `status` và so lại lời nói thật trước khi sửa bản dịch. Không
   commit notebook đã chạy, JSON/TXT hoặc manifest thực tế lên GitHub.

## Phạm vi & an toàn

- Mặc định dùng chế độ `scoped`: chỉ giữ từ máy nằm hoàn toàn giữa hai mép đo
  bằng chuỗi n-gram duy nhất, tối thiểu ba mốc/đầu mục, gần mép nguồn tối đa
  20 ký tự Myanmar chuẩn hóa; không nội suy/ngoại suy mốc thiếu. Nếu không đủ
  bằng chứng, trả `UNLOCATED_OR_UNSAFE` và không xuất lời nhận dạng ngoài phạm vi.
- Cửa sổ tìm kiếm là phạm vi chủ sở hữu cho phép xử lý tạm, không phải thời gian
  thật đã xác minh của đoạn. Audio/bản chép tạm chỉ ở bộ nhớ; không lưu toàn bộ
  lời của cửa sổ. Nhận dạng trống không chứng minh không có lời nói.
- Nếu muốn chép **toàn bộ** audio, chỉ dùng khi đã được chủ sở hữu duyệt giữ
  toàn bài: mỗi job đặt `mode: "full"`, `allow_full_transcript: true`, bỏ
  `ranges` và vẫn bắt buộc SHA gốc. Không tự chuyển scoped sang full.
- Cắt vật lý bằng ffmpeg (16 kHz, mono float32) trước khi suy luận, khối tối đa
  600 giây. Từ nhận dạng dùng đồng hồ của clip cục bộ; cộng offset đúng một lần.
  Không truyền `clip_timestamps` vào audio nguyên bài vì cách đó có đồng hồ khác.
  Các từ vượt phạm vi bị từ chối (chỉ bỏ từ sát mép do làm tròn ≤0,02 giây).
- Checkpoint TXT/JSON có SHA và một biên nhận hoàn thành. Khi chạy lại, chỉ
  bỏ qua nếu SHA, phạm vi, audio/model và các thông tin nguồn đều khớp;
  checkpoint chưa đủ hoặc xung đột bị chặn, không ghi đè.
- TinyASR dùng helper sẵn có ở `training/translation-burmese/flash_audio_review/tinyasr_check.py`
  (engine Git revision pin, kiểm lại bytes trọng số từ Git object). Whisper dùng
  gói chính thức `openai-whisper==20250625` và kiểm SHA trọng số theo bản
  đăng ký trong package pin; cấu hình mặc định CPU/small. Cho phép base,
  small hoặc turbo bằng manifest; CUDA chỉ khi đã có sẵn runtime và được
  chọn rõ, không tự cấp GPU trả phí. Không gửi prompt bản dịch; language=my,
  task=transcribe, temperature=0, condition_on_previous_text=False.
- Không gọi Gemini/Whisper API hoặc model từ xa. Việc tải package/model
  mã nguồn mở có thể cần mạng và dung lượng; không phải suy luận API trả phí.

## Kiểm thử

Từ thư mục `training/asr-burmese`:

```sh
python -m unittest -v test_scoped_asr.py
```

Các ca kiểm dùng dữ liệu giả, gồm nguồn SHA, UTF-16, clock cộng offset một lần,
từ nằm ngoài mốc, mốc thiếu, checkpoint trùng, không ghi ra repository và
notebook sạch không output. Kiểm được logic và cấu trúc, không đo chất lượng
ASR trên audio thật. Cần chạy kiểm chứng riêng trên dữ liệu được phép truy cập.
**MACHINE_ONLY_NOT_AUDIO_PASS**, không có chứng nhận audio/person/role/rights/TTS
hay xác nhận đủ chất lượng xuất bản.

## MMS (Meta) — chỉ đối chiếu clip đã duyệt chính xác

`AON_MMS_Scoped_Review.ipynb` chạy CPU cục bộ, không gọi hosted API. Model
[facebook/mms-1b-all](https://huggingface.co/facebook/mms-1b-all) và adapter
`mya` được ghim revision, SHA trọng số, safetensors và không cho chạy remote code.
Giấy phép [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/): chỉ dùng
phi thương mại theo điều kiện giấy phép; không phân phối trọng số trong repo.

Dùng `mms_clip_manifest.example.json` làm mẫu riêng. Khác với TinyASR/Whisper,
MMS CTC không có word clock, không tự tìm hoặc xác nhận mép đoạn. Mỗi clip
phải có mốc gốc đã được người có thẩm quyền duyệt (không phải cửa sổ tìm kiếm
ước lượng), SHA toàn audio, RAW, khoảng UTF-16 và SHA PCM cắt vật lý 16 kHz.
Tạo pin PCM riêng theo đúng ffmpeg format của helper. Mỗi clip tối đa 30 giây.
Mốc gốc không cộng offset lần nữa; không sinh mốc từng từ giả. Mặc định chỉ
lưu receipt metadata với SHA của text; khi chủ sở hữu cho phép giữ lời nhận dạng
của đúng clip, đặt `retain_clip_text: true` để lưu TXT riêng tư bên ngoài checkout.
Không in transcript lên output. Kết quả trống không chứng minh không có lời nói.

Biên nhận của thử nghiệm thực tế riêng tư không nằm trong repo. Những kiểm thử
sau dùng PCM giả và recognizer giả; không kiểm chất lượng MMS thật:

```sh
python -m unittest -v test_scoped_asr.py test_mms_clip_review.py
```
