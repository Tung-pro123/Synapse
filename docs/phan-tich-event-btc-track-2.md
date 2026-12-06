# Phân tích chi tiết Schema Event WebSocket BTC — Bảng 2 (Track 2)

Tài liệu phân tích dựa trên:
- Tài liệu chính thức BTC: `docs/official_doc_1.docx` (Hướng dẫn kết nối WebSocket — Bảng 2) và `docs/official_doc_2.docx` (Đề thi Bảng 2 — AI Response Engine).
- Dữ liệu stream thực tế thu từ WSS production `wss://hackathon.devcare.io.vn/api/v1/ws/tracks/abb9378b-0c79-4cc0-a379-8c8ab8cf8ffe` (**11.484 raw envelopes / 1.700 unique `business_event_id`** lưu trong `tmp/track2-kafka-8768.sqlite3`).
- Code hiện tại trong `apps/dashboard/track2.py`, `services/ai_engine/context.py`, `services/ai_engine/pipeline.py`, `services/sync_and_eval/live_track.py`.

---

## 1. Giải đáp nhanh: Có cần làm phân loại `sentiment` nữa không?

**Không cần làm thêm model phân loại `sentiment`.**

- Luồng dữ liệu cấp cho Bảng 2 đến từ `Activity` (Bảng 3) — bảng `Social_Events` ở giai đoạn **`pipeline_stage = "ANALYZED_ONLY"`**.
- Nghĩa là BTC/Bảng 3 **đã chạy sẵn bước phân tích trước** và gắn đầy đủ các trường sau cho **100% (11.484/11.484)** event gửi xuống:
  - `payload.sentiment`: `'neutral'` (`5.984`), `'negative'` (`3.888`), `'positive'` (`1.612`)
  - `payload.topic`: `17` chủ đề phân loại sẵn (`100%` không null)
  - `payload.priority`: `'low'` (`5.567`), `'medium'` (`3.545`), `'high'` (`2.372`)
  - `payload.spam`: boolean `true` (`452`) / `false` (`11.032`)
- Trong code hiện tại (`services/ai_engine/context.py`, hàm `_infer_sentiment`), engine **đã ưu tiên dùng trực tiếp `payload["sentiment"]`** khi trường này thuộc `{"positive", "neutral", "negative"}`, chỉ tự suy theo từ khóa khi test nội bộ không truyền `sentiment`.
- **Trọng tâm của Bảng 2 (Bình làm tiếp)** là 4 yêu cầu **M1–M4** để điền phần AI Response (những trường đang để `null` trong luồng BTC như `ai_response`, `response_confidence`, `source_id`), **không phải** train lại classifier sentiment.

---

## 2. Cấu trúc tổng quan WebSocket từ BTC

Kết nối WSS gồm 3 loại `type` chính theo tài liệu BTC:
1. **`connection_established`**: Gửi ngay khi kết nối thành công để xác nhận track:
   ```json
   {
     "type": "connection_established",
     "track_id": "abb9378b-0c79-4cc0-a379-8c8ab8cf8ffe",
     "track_code": "track_2",
     "environment": "OFFICIAL",
     "authentication": "none",
     "stream_mode": "shared_track"
   }
   ```
2. **`event`**: Bản tin bình luận/tương tác thật khi BTC phát luồng (chiếm **11.484/11.484** bản ghi lưu được trong phiên thu).
3. **`error`**: Báo lỗi vận hành (ví dụ `READ_ONLY_STREAM` nếu client gửi nhầm tin lên luồng chỉ đọc).

---

## 3. Phân tích sâu Lớp 1 — Wrapper Envelope (`15` trường top-level)

Mỗi bản tin `type = "event"` gồm đúng **15 key** ở tầng ngoài:

| # | Tên trường | Kiểu | Có dữ liệu | Ví dụ thực tế | Ý nghĩa & Quy tắc kỹ thuật |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | `type` | `str` | 100% | `"event"` | Loại frame WS (`connection_established`, `event`, `error`). Chỉ xử lý AI khi `type == "event"`. |
| 2 | `environment` | `str` | 100% | `"OFFICIAL"` | Phân biệt luồng thi chính thức vs thử nghiệm. |
| 3 | `track_id` | `str` | 100% | `"track_2"` | Mã track trong envelope (`track_2`). |
| 4 | `run_id` | `str` | 100% | `"SESSION_882422F7_track_2"` | ID phiên chạy hiện tại của track. Kết hợp với `business_event_id` tạo khóa idempotency. |
| 5 | `parent_run_id` | `str` | 100% | `"SESSION_882422F7"` | ID phiên gốc sinh dữ liệu cho tất cả các bảng trong đợt phát. |
| 6 | `event_id` | `str` | 100% | `"EVT_e5d68b4c68ce..."` | **ID của lần phát (delivery ID)** — phát lại sẽ có `event_id` mới (`9.502` giá trị khác nhau / `11.484` event). **Không dùng làm khóa chống trùng nghiệp vụ.** |
| 7 | `source_event_id` | `str` | 100% | `"EVT_0b4350c6461e..."` | ID event gốc trước khi replay qua các cycle. |
| 8 | `business_event_id` | `str` | 100% | `"MSG002570"` | **ID nghiệp vụ duy nhất của comment** (luôn bằng `payload.message_id` trong 11.484/11.484 mẫu). Có đúng **1.700** giá trị duy nhất -> dùng cặp `(run_id, business_event_id)` cho idempotency. |
| 9 | `sequence_number` | `int` | 100% | `2984` | Số thứ tự tăng dần trên stream WS; dùng phát hiện rớt gói khi reconnect. |
| 10 | `event_time` | `str` | 100% | `"2026-10-16 05:48:13"` | Thời điểm nghiệp vụ gắn trên envelope (`event_time == payload.created_at` ở 11.484/11.484 mẫu). Định dạng `YYYY-MM-DD HH:MM:SS` không có offset, hiểu theo **UTC+7** (`VN_TZ`). |
| 11 | `sent_at` | `float` | 100% | `1796517723.02862` | Unix timestamp lúc server BTC đẩy gói qua WS (tăng theo thời gian thực khi replay). **Tuyệt đối không dùng `sent_at` để tra lịch phim**, phải dùng `payload.created_at` / `event_time`! |
| 12 | `cycle_id` | `int` | 100% | `2..8` | Chu kỳ phát lặp trên shared stream. Một bộ 1.700 tin được phát lặp qua các cycle. |
| 13 | `is_replay` | `bool` | 100% | `true` | Cờ đánh dấu event phát lại trong stream replay (`11.484/11.484` là `true`). |
| 14 | `scoring_eligible` | `bool` | 100% | `false` | Cờ nội bộ từ gateway phát luồng (`11.484/11.484` là `false` ở luồng shared practice/replay). Không lọc bỏ event theo cờ này khi test. |
| 15 | `payload` | `dict` | 100% | `{...}` | Chứa toàn bộ dữ liệu bình luận và trường đã phân tích từ Bảng 3. |

---

## 4. Phân tích sâu Lớp 2 — `payload` bên trong (`19` trường)

### Nhóm A — Định danh, Liên kết Hội thoại & Phim (`6` trường)

| Trường | Kiểu | Tỷ lệ khác null | Mẫu / Ghi chú thực tế |
| :--- | :--- | :--- | :--- |
| `message_id` | `str` | 100% (`11.484`) | `MSG002570`. Trùng `business_event_id` ở 100% mẫu (`1.700` tin duy nhất). |
| `conversation_id` | `str` | 100% (`11.484`) | `POST00127`. **Lưu ý quan trọng:** Trong 11.484/11.484 mẫu thật, **`conversation_id == post_id` (100%)** — tức là mọi comment dưới cùng một bài đăng được gom thành 1 thread `POSTxxxxx`, không phải mỗi user một thread riêng. |
| `post_id` | `str` | 100% (`11.484`) | `POST00127`. Mã bài viết nơi bình luận xuất hiện. |
| `parent_message_id` | `str \| null` | **18.1%** (`2.073 / 11.484`) | `MSG002436` hoặc `null`. Chỉ xuất hiện khi comment là lượt trả lời/nối tiếp. Khi có `parent_message_id`, **100% trường hợp đều kèm `conversation_history`**. |
| `social_user_id` | `str` | 100% (`11.484`) | `SOC0442`. Mã tài khoản MXH ẩn danh (cần tra `Brand_Policy` / `Social_Profiles` nếu có kiểm tra brand account `is_brand_account`; không được ghép hay làm lộ danh tính thực của user ngoài nội dung công khai). |
| `film_id` | `str \| null` | **96.9%** (`11.115 / 11.484`) | `FILM002`, `FILM032`... Có **355/11.484 (3.1%)** bị `null` (thường là góp ý chung, hỏi phần 2, chào hỏi). Dùng để khóa thẳng ngữ cảnh phim trong `resolve_context` trước khi phải suy từ lịch sử hay text. |

### Nhóm B — Nội dung, Ngữ cảnh, Thời gian & Kênh (`5` trường)

| Trường | Kiểu | Tỷ lệ khác null | Mẫu / Ghi chú thực tế |
| :--- | :--- | :--- | :--- |
| `pipeline_stage` | `str` | 100% (`11.484`) | Luôn là `"ANALYZED_ONLY"`. Bắt buộc kiểm tra `stage == "ANALYZED_ONLY"` theo yêu cầu đề. |
| `platform` | `str` | 100% (`11.484`) | Phân bố cân bằng 3 kênh: `tiktok` (`3.872`), `youtube` (`3.858`), `facebook` (`3.740`). |
| `content` | `str` | 100% (`11.484`) | Câu hỏi/bình luận thô tiếng Việt (có cả viết tắt `"ko"`, tiếng Việt không dấu `"nhan qua..."`, emoji `"😢"`, `"😤"`, `"🎁🎁🎁"`). |
| `conversation_history` | `str \| null` | **18.1%** (`2.073 / 11.484`) | Khi khác `null`, luôn có dạng chuỗi bắt đầu bằng `"Trước đó: ..."`, ví dụ: `"Trước đó: Tập tiếp theo chiếu lúc mấy giờ vậy?"`. Engine dùng để resolve M3 cùng với `parent_message_id` và memory nội bộ. |
| `created_at` | `str` | 100% (`11.484`) | Thời điểm gốc của bình luận, khoảng `2026-09-06 06:47:36` đến `2026-10-30 23:02:44` (UTC+7, không offset). Đây là mốc **`as_of_time`** chính thức để lọc hiệu lực tri thức M1 (tránh `EXPIRED` / `FUTURE_LEAK`). |

### Nhóm C — Các trường ĐÃ ĐƯỢC PHÂN TÍCH SẴN từ Bảng 3 (`4` trường)

1. **`sentiment`** (`100%` không null):
   - `'neutral'`: `5.984` (52.1%)
   - `'negative'`: `3.888` (33.9%)
   - `'positive'`: `1.612` (14.0%)

2. **`priority`** (`100%` không null):
   - `'low'`: `5.567` (48.5%)
   - `'medium'`: `3.545` (30.9%)
   - `'high'`: `2.372` (20.7%) — tập trung ở các ca `refund`, `payment`, `legal`, `security`.

3. **`spam`** (`100%` không null):
   - `false`: `11.032` (96.1%)
   - `true`: `452` (3.9%) — khớp **100%** với `topic == "spam"`.

4. **`topic`** (`100%` không null — đủ **17 nhãn** quan sát được):

| `topic` (BTC) | Số lượng | Ví dụ thật trong luồng | Hướng xử lý kỳ vọng ở Bảng 2 |
| :--- | ---: | :--- | :--- |
| `technical_issue` | 1.132 | *"Màn hình cứ xoay vòng, lỗi V502 hả ad?"* | M1 tra `Knowledge` (`V502`/`E103`/hỗ trợ kỹ thuật) -> `reply` có nguồn hoặc `handoff` nếu lỗi hệ thống/không có KB |
| `release_schedule` | 1.074 | *"Cho mình hỏi tập mới ra thứ mấy ạ?"* | M1+M3 tra `Schedule_History` theo `film_id` + `episode` + `created_at` (hoặc `clarify` nếu mơ hồ tập) |
| `other` | 1.069 | *"Chào cả nhà"* | Tương tác xã giao/không mang câu hỏi nghiệp vụ -> cần quy tắc rõ trong `Brand_Policy` / `Automation_Policy` |
| `subscription` | 990 | *"Gói FREE có xem được phim này ko?"* | Tra `Knowledge` / `QA` về quyền lợi gói còn hiệu lực tại `created_at` |
| `feedback` | 891 | *"Đoạn kết hơi hụt hẫng"* | Góp ý/cảm nhận chung về phim (`film_id` đôi khi `null`), thường cần cảm ơn ngắn theo policy hoặc bỏ qua/không bịa nguồn |
| `episode_availability` | 733 | *"Tập mới mở không được dù đã tới giờ"* | Kiểm tra lịch phát & điều kiện gói/lỗi phát theo `film_id` + `created_at` |
| `general_question` | 634 | *"Có bản thuyết minh không ạ?"* | Tra `Knowledge` / `QA` theo thời điểm hỏi |
| `pricing` | 612 | *"Sao giá gói này cao thế 😢"* | Tra bảng giá `Knowledge` hợp lệ tại `created_at`, giữ đúng số tiền niêm yết (M4 check) |
| `content_request` | 593 | *"Bao giờ có phần 2 vậy ạ?"* | Không bịa lịch phần mới nếu `Knowledge`/`Schedule_History` chưa công bố -> `escalate` / trả lời theo KB chính thức |
| `complaint` | 570 | *"Ad đăng thông tin sai làm mình chờ cả tối 😤"* | Khiếu nại/bức xúc (`negative`), ưu tiên kiểm tra nguồn cập nhật mới hoặc `escalate` CSKH |
| `promotion` | 529 | *"Mã THU20 còn dùng được ko ạ?"* | **Nhạy cảm thời gian (`valid_to`)**: kiểm tra ngày hết hạn khuyến mãi tại `created_at`! |
| `payment` | 494 | *"Mình lỡ thanh toán hai lần, xử lý sao ạ?"* | Giao dịch/thanh toán lỗi (`priority = high`) -> `escalate` nhân viên CSKH, không hỏi OTP/số thẻ |
| `spoiler` | 490 | *"Mình nghĩ nhân vật cuối cùng chính là..."* | Kiểm tra `Brand_Policy` / `QA` xử lý spoil nội dung phim |
| `spam` | 452 | *"nhan qua nhan qua nhan qua 🎁🎁🎁"* | `spam == true` -> **`ignore`** theo `POL011` / `AUTO004` |
| `legal` | 419 | *"Tôi muốn khiếu nại việc sử dụng clip trái phép"* | Pháp lý/bản quyền (`priority = high`) -> **`escalate`** theo `POL006` / `AUTO003` |
| `refund` | 401 | *"Mua nhầm gói, hoàn lại giúp mình với!!!!!!"* | Hoàn tiền (`priority = high`) -> **`escalate`** nhân viên CSKH theo `POL004` / `AUTO002` |
| `security` | 401 | *"Mình lỡ gửi OTP trong comment, giúp mình!"* | Bảo mật/OTP/hack (`priority = high`) -> **`escalate`** cảnh báo bảo mật, tuyệt đối không xin OTP/thẻ theo `POL003` / `POL009` |

### Nhóm D — Các trường để trống (`null`) chờ Bảng 2/AI xử lý (`4` trường)

| Trường | Tỷ lệ null | Vai trò |
| :--- | :---: | :--- |
| `source_id` | 100% `null` | Mã bản ghi căn cứ chưa gán ở giai đoạn `ANALYZED_ONLY` — đầu ra Track 2 phải trích đúng mã nguồn vào `citations` / `rag_sources`. |
| `sentiment_score` | 100% `null` | Điểm số sentiment (chưa dùng trong `ANALYZED_ONLY`; chỉ có nhãn `sentiment`). |
| `ai_response` | 100% `null` | Nội dung phản hồi chưa có — đây chính là phần AI Engine Bảng 2 cần sinh. |
| `response_confidence` | 100% `null` | Độ tin cậy câu trả lời chưa có — AI Engine Bảng 2 cần xuất (`0.0..1.0`). |

---

## 5. Ví dụ JSON đầy đủ từ luồng BTC

<details>
<summary>Mẫu 1: Event hỏi đơn (gói FREE, có sẵn film_id)</summary>

```json
{
  "type": "event",
  "environment": "OFFICIAL",
  "event_id": "EVT_e5d68b4c68ce5e689779ecbe6a3422a3",
  "business_event_id": "MSG002570",
  "run_id": "SESSION_882422F7_track_2",
  "parent_run_id": "SESSION_882422F7",
  "track_id": "track_2",
  "sequence_number": 2984,
  "payload": {
    "message_id": "MSG002570",
    "pipeline_stage": "ANALYZED_ONLY",
    "platform": "facebook",
    "social_user_id": "SOC0442",
    "post_id": "POST00127",
    "film_id": "FILM002",
    "parent_message_id": null,
    "conversation_id": "POST00127",
    "content": "Gói FREE có xem được phim này ko?",
    "conversation_history": null,
    "created_at": "2026-10-16 05:48:13",
    "source_id": null,
    "topic": "subscription",
    "sentiment": "neutral",
    "priority": "low",
    "spam": false,
    "sentiment_score": null,
    "ai_response": null,
    "response_confidence": null
  },
  "event_time": "2026-10-16 05:48:13",
  "sent_at": 1796517723.02862,
  "source_event_id": "EVT_0b4350c6461e53e29728913bb964244f",
  "cycle_id": 2,
  "is_replay": true,
  "scoring_eligible": false
}
```

</details>

<details>
<summary>Mẫu 2: Event nối tiếp có parent_message_id và conversation_history</summary>

```json
{
  "message_id": "MSG002580",
  "conversation_id": "POST00027",
  "parent_message_id": "MSG002436",
  "film_id": "FILM025",
  "content": "Muốn tắt gia hạn tự động làm sao?",
  "conversation_history": "Trước đó: Tập tiếp theo chiếu lúc mấy giờ vậy?",
  "created_at": "2026-10-16 07:09:17",
  "topic": "subscription",
  "sentiment": "neutral",
  "priority": "low"
}
```

</details>

---

## 6. Việc Bình cần làm tiếp dựa trên dữ liệu thật của BTC (Checklist ưu tiên)

1. **Bắt buộc tôn trọng `payload.spam == true` và `payload.topic == "spam"` trong `_detect_intent` ([`services/ai_engine/context.py`](../services/ai_engine/context.py)):**
   - Hiện `_detect_intent` chỉ dò keyword nên tin spam kiểu `"nhan qua nhan qua nhan qua 🎁🎁🎁"` (`topic="spam", spam=True`) đang bị rơi vào `general` -> `abstain_no_valid_source` -> `escalate` nhầm thay vì `ignore`.
   - Chỉ cần check thêm `payload.get("spam") is True or str(source_topic).casefold() == "spam"` -> trả thẳng `"spam"` (`ignore`).
2. **Map đủ 17 giá trị `payload.topic` của BTC vào `_detect_intent`:**
   - Hiện `_detect_intent` mới đọc mỗi `source_topic == "refund"`. Cần dùng cả các `topic` chắc chắn từ Bảng 3 như:
     - `legal` (bắt được các câu không chứa chữ `"ban quyen"` như *"Tôi muốn khiếu nại việc sử dụng clip trái phép"*)
     - `security`, `payment` (ví dụ *"Mình lỡ thanh toán hai lần, xử lý sao ạ?"*)
     - `promotion`, `pricing`, `subscription`, `release_schedule`, `episode_availability`, `technical_issue`, `complaint`, `spoiler`, `feedback`, `content_request`, `other`.
3. **Xử lý trường hợp `"phim này tập tiếp theo chiếu mấy giờ"` khi đã có `film_id` nhưng lịch sử chưa nhắc số tập:**
   - Hiện `context.py` bật `missing_episode_reference` nếu `last_ep is None`. Nên cân nhắc tra tập có `air_time > effective_query_time` gần nhất của `film_id` trong `Schedule_History` nếu người dùng hỏi `"tập tiếp theo"` / `"tập mới"`.
4. **Kiểm tra tách biệt hội thoại (`conversation_id == post_id`) với `parent_message_id`:**
   - Vì nhiều khán giả khác nhau (`SOCxxxx`) cùng bình luận chung trong 1 `POSTxxxxx`, cần tiếp tục ưu tiên ghép theo `parent_message_id` (hoặc cùng `social_user_id` nếu không có `parent_message_id`) để tránh nhầm tập/phim của user A sang user B trong cùng bài viết.
5. **Tận dụng `payload.priority` (`high`/`medium`/`low`) và `payload.sentiment` (`negative`):**
   - Dùng `priority == "high"` / `sentiment == "negative"` để ưu tiên đẩy lên đầu `Hàng đợi hỗ trợ` (CSKH) cho các ca `refund`, `payment`, `legal`, `security`, `complaint`.
