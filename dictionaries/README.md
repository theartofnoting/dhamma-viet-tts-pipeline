# Từ điển Pāli & Tiếng Miến (`dictionaries/`)

Thư mục này quản lý **Từ điển phát âm CIT Voice Studio** và cơ chế đồng bộ với kho nội dung công khai (`theartofnoting/dhamma_content`).

## Các thành phần

- [`pali_viet_tts_dictionary.csv`](pali_viet_tts_dictionary.csv): Định dạng 3 cột chuẩn CIT Voice Studio (`Từ gốc,Cách đọc,Phân biệt hoa thường`), giới hạn `<= 64` ký tự từ gốc, `<= 200` ký tự cách đọc, tối đa `2000` mục, UTF-8 NFC, LF.
- [`build_pali_viet_dict.py`](build_pali_viet_dict.py): Script tổng hợp:
  1. Áp dụng danh sách `CURATED` (câu kệ dài, danh từ riêng Miến Điện, thuật ngữ Pāli viết không dấu như `citta-visuddhi`, `brahma-cariyā`, `Buddha-sāsana`, `Ariya`, `dhammarasa`, `Saṁyutta`).
  2. Quét toàn bộ `*_viet.txt` trong `dhamma_content` để thu thập 100% thành phần từ có dấu Pāli (`āīūṅñṭḍṇḷṃṁ`) và chuyển đổi quy tắc sang âm tiết thuần Việt tương thích `sea-g2p`.

## Lệnh đồng bộ

```bash
python -m pipeline.sync_dict_from_content --content-repo ../dhamma_content --push-to-content
```

Và sau đó kiểm tra bên repo `dhamma_content`:

```bash
cd ../dhamma_content
npm run dict:sync
npm run audit:site
```
