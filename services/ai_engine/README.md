# AI Response Engine (Bình)

Kế hoạch cho lõi xử lý AI của Synapse:
- `preprocessing/`: Chuẩn hóa teencode, viết tắt, emoji tiếng Việt.
- `classifier/`: Phân loại 3 nhánh (`reply` / `ignore` / `escalate`), nhận diện `intent` & `sentiment`.
- `rag/`: Truy xuất tri thức động từ `data/knowledge_base/`.
- `agents/` & `guardrails/`: Multi-Agent sinh câu trả lời, kiểm soát an toàn, chống Prompt Injection & ẩn PII.

Để nối vào pipeline, cung cấp hàm Python đồng bộ `respond(message: dict) -> dict` hoặc endpoint `POST /respond` theo [contract nội bộ](../../contracts/message_contract.json). [Streaming README](../streaming/README.md) có cách cấu hình handler, HTTP và lỗi tạm thời.
