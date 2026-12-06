# Hợp đồng API nội bộ Synapse Track 2

**Tùng chuẩn hóa đầu vào, Bình trả quyết định AI, Nhật đọc kết quả trên dashboard.** Ba phần dùng tên trường trong tài liệu này. Ví dụ bên dưới là dữ liệu giả lập. Đây là hợp đồng nội bộ của đội, còn WebSocket BTC giữ nguyên cấu trúc BTC đã công bố.

## 1. Điểm ghép và người phụ trách

| Đường dữ liệu | Chủ trì | Hợp đồng |
| --- | --- | --- |
| WebSocket BTC → bộ nhận | Tùng | Lưu nguyên envelope. Chuyển `type=event` và `pipeline_stage=ANALYZED_ONLY` vào luồng AI |
| Bộ nhận hoặc Kafka worker → AI | Tùng + Bình | Hàm Python `respond(message) -> dict` nhận JSON mục 2 và trả JSON mục 3. Nếu chạy tách tiến trình, dùng `POST /api/v1/respond` trên dịch vụ AI với đúng hai JSON này |
| Kết quả xử lý → backend dashboard | Tùng + Nhật | Ghép input và output thành bản ghi mục 4. Dùng `POST /mock/event` để chạy thử UI. Chốt đường ghi dữ liệu thật khi tích hợp |
| Backend dashboard → UI React | Nhật | Tải lịch sử qua `GET /api/messages` và nhận cập nhật qua `WS /ws/dashboard` |

Hàm AI và `POST /api/v1/respond` là phần cần nối. API dashboard và `POST /mock/event` đã có trong [backend dashboard](../services/sync_and_eval/dashboard_api.py). Trên máy dev, UI hiện gọi backend của Nhật ở `http://127.0.0.1:8000`. Tùng có thể vẫn dùng bộ xem WebSocket thô ở cổng 8765 hoặc 8766. [Kiểu dữ liệu UI hiện tại](../apps/dashboard/src/types.ts)

## 2. Input chuẩn của Bình

```json
{
  "message_id": "msg_demo_002",
  "conversation_id": "conv_demo_01",
  "user_id": "user_demo",
  "channel": "facebook",
  "text": "Tập đó chiếu mấy giờ?",
  "timestamp": "2026-12-06T08:15:00+07:00",
  "metadata": {
    "run_id": "run_demo",
    "event_id": "evt_demo_002",
    "business_event_id": "biz_demo_002",
    "sequence_number": 2,
    "film_id": "film_demo",
    "parent_message_id": "msg_demo_001",
    "conversation_history": "Người xem hỏi về tập 3."
  }
}
```

| Trường | Kiểu và yêu cầu | Ánh xạ từ BTC |
| --- | --- | --- |
| `message_id`, `conversation_id`, `channel`, `text`, `timestamp` | Chuỗi bắt buộc, có nội dung | Lần lượt từ `payload.message_id`, `conversation_id`, `platform`, `content` và thời điểm hỏi theo quy tắc bên dưới |
| `user_id` | Chuỗi hoặc `null` | `payload.social_user_id` |
| `metadata.run_id`, `metadata.event_id`, `metadata.sequence_number` | Hai chuỗi và một số nguyên, bắt buộc với event BTC | Lấy từ envelope |
| `metadata.business_event_id`, `film_id`, `parent_message_id`, `conversation_history` | Chuỗi hoặc `null` | `business_event_id` từ envelope. Ba trường còn lại từ payload |

- **Thời gian.** Dùng `payload.created_at` làm thời điểm hỏi và lấy `event_time` khi thiếu `created_at`. JSON nội bộ dùng RFC 3339 có offset. Sự kiện đã quan sát có chuỗi thời gian thiếu offset, nên hai bên cần dùng cùng múi giờ nguồn sau khi xác nhận với BTC. Nếu cần chạy thử theo giả định, ghi múi giờ đã dùng cùng dữ liệu lần chạy. Giữ cả hai giá trị gốc trong bản tin đã lưu.
- **Hội thoại.** Tùng giữ `conversation_history` nguyên dạng chuỗi hoặc `null`. Nếu tự dựng ngữ cảnh từ các lượt đã lưu, chỉ dùng lượt có trước câu hỏi và thuộc cùng `conversation_id`. Nếu thiếu ID hội thoại, dùng ID riêng cho lượt đó. Ghép ngữ cảnh khi có liên kết `parent_message_id` rõ ràng.
- **Định danh.** Giữ nguyên ID từ nguồn. ID số của dòng trong SQLite dùng để mở bản tin gốc. `event_id` xác định bản ghi phát, còn khóa xử lý một lần trong mỗi run là `(run_id, business_event_id)`, dự phòng bằng `message_id` nếu BTC bỏ trống ID nghiệp vụ. Giữ toàn bộ bản ghi retry để truy vết.

## 3. Output chuẩn của Bình

```json
{
  "action": "reply",
  "intent": "schedule_lookup",
  "sentiment": "neutral",
  "confidence": 0.9,
  "reply_text": "Tập 3 dự kiến lên sóng lúc 20:00.",
  "rag_sources": ["schedule_demo_007"],
  "guardrail_passed": true,
  "escalation_reason": null
}
```

| Trường | Quy tắc |
| --- | --- |
| `action` | Một trong `reply`, `ignore`, `escalate`. Các giá trị khớp validator và UI hiện tại |
| `intent`, `sentiment` | Chuỗi đọc được trên UI. Dùng `intent: "clarification"` với `action: "reply"` để hỏi lại. Nếu chưa có cảm xúc đáng tin cậy, dùng `"unknown"` |
| `confidence` | Số từ 0 đến 1, thể hiện mức chắc chắn của quyết định |
| `reply_text` | Chuỗi UTF-8. Bắt buộc có nội dung với `reply`. Có thể là `""` với `ignore` hoặc `escalate` |
| `rag_sources` | Mảng ID bản ghi thực sự dùng, kể cả nguồn từ truy vấn lịch hoặc bảng chính sách. Dùng `[]` nếu chỉ hỏi lại hoặc thiếu căn cứ. Danh sách ứng viên truy xuất nằm ngoài trường này |
| `guardrail_passed` | Boolean cho biết quyết định đã qua bước kiểm tra của Bình |
| `escalation_reason` | Chuỗi lý do khi `action: "escalate"`, còn lại dùng `null` |

Nếu chạy HTTP, dùng `Content-Type: application/json`. Trả `200` và JSON trên cho cả trả lời, hỏi lại và chuyển hỗ trợ. Dùng `422` khi request thiếu hoặc sai kiểu trường bắt buộc. Khi dịch vụ AI tạm quá tải, dùng `429` hoặc `503` để worker nhận biết lỗi có thể thử lại. Với hàm Python, lỗi tạm thời dùng `RetryableError`, `TimeoutError` hoặc `ConnectionError` theo [worker hiện tại](../services/streaming/pipeline.py).

## 4. Tùng chuyển kết quả cho Nhật

Tùng gửi một JSON phẳng gồm `message_id`, `conversation_id`, `user_id`, `channel`, `text` và `timestamp` từ input, các trường output ở mục 3, cộng `latency_ms` và `retry_count` là hai số nguyên không âm từ worker. Khi thử với `POST /mock/event`, đổi `user_id: null` thành `"unknown"` để khớp model hiện tại. Trong UI, bản ghi đọc qua `GET /api/messages` hiển thị nội dung gốc ở `raw_text`.

- **Nhật tải lại** danh sách bằng `GET /api/messages?limit=50`. WebSocket `/ws/dashboard` phát `{"type":"new_event","data":{...}}` để UI cập nhật. Sau reconnect, tải lại danh sách rồi ghép theo `message_id` để bù các cập nhật UI đã lỡ.
- **Chốt lưu dữ liệu thật.** Backend dashboard hiện dùng `message_id` làm khóa lưu kết quả, phù hợp cho một run demo. Nếu chạy nhiều run song song hoặc replay mà cần giữ từng kết quả, thêm run vào khóa lưu trước. Adapter dữ liệu thật cần mang theo `run_id` và `event_id` để truy ngược bản tin.
- **Chốt trạng thái gửi.** `action: "reply"` hoặc `intent: "clarification"` là phản hồi mà AI đề xuất. `delivery_status: "sent"` chỉ dùng sau khi hệ thống gửi thật đã xác nhận. Đường `/mock/event` hiện tự suy ra `sent` cho một số kết quả; cần sửa quy ước đó ở đường nhận dữ liệu thật trước khi dùng chỉ số gửi trên UI.

## 5. Ghép thử trước demo

| Ca | Cùng kiểm tra |
| --- | --- |
| Hỏi lịch và có nguồn | Tùng giữ đúng thời điểm. Bình trả giờ chiếu và mã bản ghi. Nhật hiển thị đúng câu trả lời, nguồn và độ tin cậy |
| Hỏi “tập đó” | Tùng chuyển cùng hội thoại hoặc lịch sử gốc. Bình xác định đúng tập. Nếu còn mơ hồ, UI hiển thị câu hỏi lại |
| Thiếu nguồn còn hiệu lực | Bình trả hành động phù hợp và lý do. Nhật thấy nguồn rỗng và đúng hành động |
| BTC phát lại cùng yêu cầu | Tùng vẫn lưu bản tin gốc. AI và dashboard chỉ có một kết quả nghiệp vụ trong run |

Khi đổi tên trường, kiểu dữ liệu hoặc tập giá trị, cập nhật tài liệu và JSON mẫu cùng lúc rồi báo cho hai người còn lại trước khi ghép. Các trường bổ sung có thể tùy chọn để phía đọc cũ tiếp tục hoạt động.
