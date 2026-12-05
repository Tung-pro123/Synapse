# AI Response Engine (Bình)

Thư mục này chứa lõi xử lý AI của Synapse:
- `preprocessing/`: Chuẩn hóa teencode, viết tắt, emoji tiếng Việt.
- `classifier/`: Phân loại 3 nhánh (`reply` / `ignore` / `escalate`), nhận diện `intent` & `sentiment`.
- `rag/`: Truy xuất tri thức động từ `data/knowledge_base/`.
- `agents/` & `guardrails/`: Multi-Agent sinh câu trả lời, kiểm soát an toàn, chống Prompt Injection & ẩn PII.
