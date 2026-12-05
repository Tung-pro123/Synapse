# Streaming & Reliability

`python -m services.streaming --help` liệt kê các lệnh. Cài [requirements.txt](requirements.txt) cho `publish` và `worker`.

## Luồng Kafka

| Topic | Nội dung |
| --- | --- |
| `raw-inputs` | Input chuẩn hóa, dùng `conversation_id` làm Kafka key |
| `ai-responses` | Kết quả `reply` hoặc `ignore` |
| `escalations` | Kết quả `escalate` |
| `ai-retry` | Sự kiện một lượt gọi AI lỗi và sẽ được thử lại |
| `ai-dlq` | Input lỗi cố định, sai contract hoặc đã hết lượt thử |

Mỗi worker xử lý tuần tự trong partition được giao. Các partition chạy song song. Worker thử lại ngay trong partition với thời gian chờ tăng dần để tin sau trong cùng hội thoại đợi tin trước. Trong lúc đó các hội thoại khác cùng partition cũng đợi. `--workers` giới hạn lượt gọi đồng thời theo tiến trình và `--requests-per-second` giới hạn tốc độ bắt đầu lượt gọi, kể cả retry. Có thể dùng `.env` theo [mẫu cấu hình](../../.env.example) để chọn topic và địa chỉ broker. `--partitions` áp dụng khi topic được tạo lần đầu.

Worker ghi kết quả vào SQLite đích (`--db`, mặc định `tmp/synapse.sqlite3`), đợi broker xác nhận nhận output, rồi mới commit offset input. Nếu tiến trình dừng giữa chừng, worker có thể dùng lại kết quả đã lưu. Topic output được giao theo kiểu **at-least-once**. Downstream nên dùng cặp `(run_id, message_id)` để loại kết quả trùng. Dùng DB cũ khi tiếp tục một run. Với nhiều tiến trình trên các máy khác nhau, tích hợp kho kết quả dùng chung trước khi chạy một run phân tán.

Redpanda dùng Docker volume để giữ event qua lần khởi động lại. Một `--run-id` mới tạo consumer group mới và đọc lại từ event sớm nhất còn giữ trong topic. Bắt đầu run mới khi đổi model, input hoặc cấu hình để so sánh. Đặt `KAFKA_TOPIC_RAW_INPUTS` riêng cho mỗi tập cần cô lập. Các topic kết quả mang `run_id` để phân biệt từng lần chạy.

## Gắn AI engine

Mặc định hai chế độ xử lý đều chạy AI mẫu. Chọn một trong hai cổng tích hợp sau khi Bình có engine.

- `--handler services.ai_engine.engine:respond` gọi hàm Python đồng bộ nhận một dict và trả dict. Chạy `--workers 1` nếu hàm dùng trạng thái nội bộ cần xử lý tuần tự. Hàm có thể raise `services.streaming.pipeline.RetryableError`, `TimeoutError` hoặc `ConnectionError` cho lỗi tạm thời.
- `--ai-url http://127.0.0.1:8000/respond` gửi JSON bằng HTTP POST. Timeout, lỗi kết nối và mã HTTP 408, 429 hoặc 5xx được thử lại.

Hợp đồng output hiện dùng `action` thuộc `reply`, `ignore`, `escalate`. Nhánh `reply` cần `reply_text`. Engine có thể trả thêm các trường như `intent`, `confidence` và `rag_sources`. Pipeline ghi ID, thời gian xử lý và số lượt retry.

`--field text=comment` ánh xạ tên cột. `--context-field` đưa một cột được phép dùng vào `metadata`. CSV, JSON dạng mảng và JSONL đều được hỗ trợ. Với bài chấm bằng file, dùng `batch` để giữ thứ tự các dòng thành công, rồi ánh xạ lại output theo yêu cầu của BTC.
