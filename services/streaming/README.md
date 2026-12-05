# Streaming & Reliability (Tùng)

Thư mục này chứa code xử lý hàng đợi Kafka, điều phối tải (Load Balancing / Concurrency Limit) chống sập AI, và cơ chế Retry / Dead Letter Queue (DLQ) khi rớt mạng hoặc gọi API lỗi.

## Các module dự kiến
- `producer.py`: Đẩy input đầu vào vào topic `raw-inputs` (partition theo `conversation_id`).
- `worker.py`: Consumer đọc `raw-inputs`, giới hạn số request đồng thời sang AI Engine, gửi kết quả sang `ai-responses` hoặc `escalations`.
- `retry_handler.py`: Xử lý các message lỗi mạng/timeout từ `ai-retry` và đẩy sang `ai-dlq` nếu vượt quá số lần thử lại.
