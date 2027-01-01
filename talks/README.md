# Pháp thoại: chép lời và dịch

Công cụ ở đây nghe audio tiếng Miến trên Google Drive, chép lời, rồi dịch sang tiếng Anh và tiếng Việt. Kết quả được ghi vào kho [`dhamma_content`](https://github.com/theartofnoting/dhamma_content) đặt cạnh kho này. Ở đây **không tạo giọng đọc**; việc đó là lệnh `npm run drive:voice` của `dhamma_content`.

Cách làm từng bước: [`skills/talk-translation/SKILL.md`](../skills/talk-translation/SKILL.md).

## File nào làm gì

```text
talks/
├── translate-talks.ts     # lệnh chính, làm lần lượt từng bài
├── drive-folder.ts        # xem danh sách và tải audio từ Google Drive
├── transcribe.ts          # bước 1: audio → chữ Miến
├── translate.ts           # bước 2 và 3: Miến → Anh → Việt
├── transcript-blocks.ts   # tách tiêu đề và các đoạn của một bài
├── pali-terms.ts          # bước 4: thuật ngữ Pāli mới cho flashcard
├── gemini.ts              # gọi Gemini, thử lại khi lỗi
├── website-files.ts       # vị trí các file trong dhamma_content
└── notebooklm_dhamma_translation_playbook.md   # cách dịch bằng NotebookLM, không cần API
```
