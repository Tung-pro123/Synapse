# Synapse | Trạng thái tích hợp Track 2

Cập nhật ngày 06/12/2026. Synapse nhận bình luận từ WebSocket của BTC, dùng workbook Films để tìm căn cứ theo thời điểm hỏi và hiển thị quyết định AI trên X-Ray.

## Chạy luồng thật qua Kafka

```text
WebSocket BTC
  → SQLite lưu event gốc và đánh dấu chờ gửi
  → Redpanda / topic track2-live-inputs
  → Kafka consumer gọi engine M1–M4
  → SQLite lưu kết quả
  → X-Ray đọc và hiển thị
```

Chạy từ thư mục gốc repo sau khi Docker Desktop sẵn sàng.

```powershell
python -m pip install -r apps/dashboard/requirements.txt -r services/streaming/requirements.txt
docker compose -f infra/docker-compose.yml up -d
python -m apps.dashboard --port 8768 --db tmp/track2-kafka-8768.sqlite3 --kafka-bootstrap localhost:9092 --llm-provider none
```

Mở [X-Ray](http://127.0.0.1:8768) rồi bấm **Kết nối / đổi URL** để nhận luồng BTC. Trong dòng **Kafka**, theo dõi số chờ gửi, đã gửi broker và đã ghi kết quả. Chọn event đã xử lý để xem topic, partition và offset của kết quả. Có thể xem topic tại [Kafka UI](http://127.0.0.1:8080).

- Producer đánh dấu đã gửi sau khi broker xác nhận. Khi broker gián đoạn trong lúc dashboard đang chạy, các event vẫn nằm trong hàng chờ SQLite.
- Kafka dùng `conversation_id` làm key nếu có. Bản demo có một consumer. Consumer commit offset sau khi ghi kết quả. Nếu Kafka giao lại một event đã có kết quả theo ID dòng SQLite, consumer dùng kết quả đã lưu. Engine áp dụng khóa nghiệp vụ cho các bản ghi retry. Nếu xử lý thất bại sau ba lần, X-Ray lưu trạng thái lỗi cho event đó.
- Giữ cùng file SQLite và cùng topic khi khởi động lại. Hàng chờ Kafka bắt đầu từ các event mới nhận khi bật chế độ Kafka. Các bản ghi lịch sử được chép từ phiên thu cũ vẫn xem được trong X-Ray. Nếu khởi động dashboard thiếu `--kafka-bootstrap`, app dùng hàng đợi trực tiếp trong Python.
- Form **Chạy Engine M1–M4** gọi `POST /api/respond` trực tiếp để thử một câu. Muốn kiểm chứng đường Kafka, mở một event mới trong danh sách và xem partition/offset ở kết quả của event đó.

## AI engine đang có gì?

| Thành phần | Hành vi hiện tại |
| --- | --- |
| Dữ liệu tra cứu | Nạp 10.428 bản ghi từ 6 sheet trong workbook Films BTC. Trong 21 dòng QA, 18 dòng có cặp hỏi đáp. WebSocket cung cấp câu hỏi, thông tin hội thoại và thời điểm. Engine cũng nhận bản tin bổ sung KB nếu khớp cấu trúc hỗ trợ |
| **M3 — Ngữ cảnh** | Dùng lượt cha hoặc lịch sử cùng hội thoại để xác định phim và tập. Khi còn mơ hồ và đã bật LLM, engine đưa câu hỏi, lịch sử và danh sách tập từ workbook cho model chọn. Engine kiểm tra ID trả về và hỏi lại nếu vẫn thiếu căn cứ |
| **M1 — Tìm nguồn** | Tra lịch theo khóa phim/tập và hiệu lực tại thời điểm hỏi. Tìm văn bản bằng BM25, có hỗ trợ tìm có dấu và không dấu |
| **M2 — Sinh câu trả lời** | Chế độ `Deterministic Grounded` dùng dữ kiện đã tra và mẫu câu. Engine có nhánh gọi Gemini, API tương thích OpenAI và Ollama khi cấu hình provider phù hợp |
| **M4 — Kiểm chứng** | Kiểm tra mã nguồn và hiệu lực, đối chiếu một số dữ kiện như số tiền và giờ. Trả quyết định, mã nguồn, độ tin cậy và dấu vết tra cứu |
| Xử lý khi thiếu dữ liệu | Đề xuất hỏi lại nếu thiếu ngữ cảnh, hoặc chuyển hỗ trợ nếu thiếu căn cứ. X-Ray hiển thị quyết định để đội kiểm tra |

Phiên Kafka đang chạy ở chế độ `--llm-provider none`. Bản engine mới có các cờ `--llm-provider`, `--llm-model`, `--llm-base-url` và `--llm-timeout`. Nếu chọn chạy với model thật, đo thời gian phản hồi và số ca M4 chấp nhận trên cùng tập trước khi dùng chế độ đó cho luồng live. [Chi tiết engine](../services/ai_engine/README.md)

Đã chạy riêng một ca tra lịch tập 3 với Ollama `qwen2.5:7b` trên máy demo. Engine ghi `llm:ollama` và trích đúng `SCH0003` trong khoảng 35 giây. Đây là thời gian của một lần chạy. Phiên Kafka vẫn dùng chế độ deterministic để ưu tiên độ trễ.

Để thử khâu xác định phim và tập bằng LLM, mở một phiên X-Ray riêng với Ollama. Gửi câu hỏi kèm `conversation_history` cho form chạy engine. X-Ray hiển thị **LLM chọn phim/tập** nếu model chọn được ID hợp lệ. Phần tra lịch dùng workbook theo thời điểm hỏi, sau đó engine định dạng kết quả từ nguồn đã tìm được.

```powershell
python -m apps.dashboard --port 8769 --db tmp/track2-llm-context-8769.sqlite3 --llm-provider ollama --llm-model qwen2.5:7b
```

## Phần còn thiếu trước demo

| Ai phụ trách | Việc còn lại |
| --- | --- |
| **Tùng + Nhật** | Nối kết quả thật từ `ai_results` của X-Ray sang backend `/api/messages` và `/ws/dashboard` của React. X-Ray đã đọc được kết quả thật. Endpoint `/mock/event` của React phục vụ thử giao diện |
| **Bình + Nhật** | Chốt các ca sẽ trình diễn và đối chiếu từng kết quả với nguồn. Bản X-Ray mới có preset cho lịch Frost & Glow, câu nối tiếp, giá gói PLUS và các ca hỏi lại hoặc chuyển hỗ trợ |
| **Cả đội** | Chốt dùng X-Ray làm giao diện demo nếu phần React chưa nối xong. Xác nhận trên máy trình diễn rằng workbook, broker và topic đều dùng đúng cấu hình |

Nếu đội chọn triển khai gửi phản hồi ra nền tảng, cần xác nhận kênh nhận kết quả của BTC và phân biệt trạng thái **AI đề xuất** với **đã gửi thật**. Luồng WebSocket BTC đang dùng là luồng nhận dữ liệu.
