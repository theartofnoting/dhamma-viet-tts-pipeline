# Pháp thoại: chép lời và dịch

Công cụ ở đây nghe audio tiếng Miến trên Google Drive, chép lời, rồi dịch sang tiếng Anh và tiếng Việt. Kết quả được ghi vào kho [`dhamma_content`](https://github.com/theartofnoting/dhamma_content) đặt cạnh kho này. Ở đây **không tạo giọng đọc**; việc đó là lệnh `npm run voices` của `dhamma_content`.

Cách làm từng bước: [`skills/talk-translation/SKILL.md`](../skills/talk-translation/SKILL.md).

## File nào làm gì

```text
talks/
├── translate-talks.ts     # lệnh chính, làm lần lượt từng bài
├── drive-folder.ts        # xem danh sách và tải audio từ Google Drive
├── transcribe.ts          # bước 1: audio → chữ Miến
├── translate.ts           # bước 2 và 3: Miến → Anh → Việt
├── transcript-blocks.ts   # tách tiêu đề và các đoạn của một bài
├── transcript-check.ts    # kiểm bản dịch đủ đoạn, đúng mốc thời gian, đúng thứ tự
├── checked-batch.ts       # một lượt dịch: chỉ lưu kết quả qua được kiểm tra
├── pali-terms.ts          # bước 4: thuật ngữ Pāli mới cho flashcard
├── gemini.ts              # gọi Gemini, thử lại khi lỗi
├── website-files.ts       # vị trí các file trong dhamma_content
└── notebooklm_dhamma_translation_playbook.md   # cách dịch bằng NotebookLM, không cần API
```

## Kiểm đủ đoạn

Mỗi lượt dịch (16 đoạn) phải có đúng số đoạn, đúng mốc `[MM:SS]` theo thứ tự bản Miến, và đoạn nào cũng có chữ. Sai thì thử lại một lần rồi dừng, không lưu vào cache. Cache cũ thiếu đoạn bị bỏ và dịch lại. Nếu bản Anh đã lưu lệch với bản Miến, bước dịch Việt dừng trước khi gọi Gemini: xóa file `_eng.txt` rồi chạy lại. Các file bản dịch đã hoàn tất từ trước **không** được tự kiểm lại.
