# Phân tích đề thi Bảng 2 — LumaPlay AI Response Engine

Đội xây một trợ lý LumaPlay trả lời người xem về giá gói, lịch phát hoặc thông tin liên quan bằng dữ liệu đã có tại thời điểm hỏi. Trợ lý phải hiểu những lượt nối tiếp như “tập đó”, trả lời ngắn, trích đúng mã nguồn và chuyển sang hỏi lại hoặc hỗ trợ khi thiếu căn cứ. Nguồn là tài liệu BTC `Bang_2_AI_Response_Engine.docx`.

## Dữ liệu và đầu ra

| Thành phần | Đề yêu cầu | Cách tiếp cận khi thấy dữ liệu thật |
| --- | --- | --- |
| Đầu vào | `Activity` Bảng 3, luồng `Social_Events` ở giai đoạn `ANALYZED_ONLY` | Lưu bản tin WebSocket nguyên gốc. Xác định trường câu hỏi, ID hội thoại hoặc quan hệ trả lời, thời điểm hỏi, thứ tự và các ID trong `payload`. Kiểm tra `event_time` có phải thời điểm hỏi trong bản mẫu hay cần dùng thời điểm gốc của tin nhắn |
| Căn cứ lịch | `Films`, `Episodes` và `Schedule_History` thuộc bộ Films | Xác định phim/tập đúng bằng khóa của workbook. Lọc phiên bản lịch theo thời điểm thông tin đã có, sau đó lấy giờ phát từ phiên bản phù hợp |
| Căn cứ thông tin | `Knowledge`, `QA`, `Brand_Policy` | Tra mục phù hợp với câu hỏi, sản phẩm và thời điểm. Giữ mã gốc của bản ghi để trích dẫn. Với giá và con số, ưu tiên lấy trực tiếp từ nguồn hợp lệ |
| Đầu ra | Câu trả lời, nguồn, độ tin cậy, hành động đề xuất | Chốt tên trường và kiểu dữ liệu sau khi đối chiếu mẫu BTC. Bản nội bộ có thể dùng `reply_text`, `source_ids`, `confidence`, `action` cùng ID bản tin để đối chiếu |
| Nộp và demo | Mã nguồn, README hướng dẫn chạy, bộ kiểm thử. Demo ba ca BTC chọn qua API hoặc dashboard chạy trực tiếp trên dữ liệu đầu vào | Dashboard hiện nhận và hiển thị bản tin. Khi nối engine, hiển thị câu trả lời, mã nguồn, độ tin cậy và hành động cạnh bản tin |

Luồng đã phát payload với các trường `message_id`, `content`, `created_at`, `film_id`, `parent_message_id`, `conversation_id` và `conversation_history`. Trong các bản tin đã kiểm tra, lịch sử có dạng chuỗi hoặc giá trị null. Đội cần thêm workbook Films để xác nhận khóa nối, múi giờ, giới hạn hiệu lực và cách định danh nguồn.

## Bốn yêu cầu cần chứng minh

1. **M1 — Chọn đúng nguồn.** Tách ba câu hỏi cần giải quyết: người xem muốn biết gì, đang nói đến đối tượng nào, và hệ thống đã biết gì vào thời điểm hỏi. Giờ **công bố hoặc hiệu lực của phiên bản lịch** và giờ **tập lên sóng** phục vụ hai mục đích khác nhau.
2. **M2 — Viết câu trả lời ngắn.** Lấy sự kiện từ bản ghi đã chọn. Có thể render giờ phát bằng mẫu câu. Nếu dùng LLM để diễn đạt, chỉ cung cấp dữ kiện đã kiểm tra và gắn mã nguồn từ code. Nguồn đề xuất ban đầu vẫn cần qua bước lọc trước khi đem đi trích dẫn.
3. **M3 — Xử lý ngữ cảnh và thiếu căn cứ.** Với “tập đó”, tìm lượt trước thuộc đúng hội thoại. Nếu còn hai tập có thể khớp, hỏi người xem chỉ rõ tập. Nếu biết tập nhưng thiếu lịch đáng tin cậy, ghi nhận phần thiếu và đề xuất hỗ trợ khi phù hợp. Dùng thời điểm của lượt hiện tại để tra thông tin cho chính lượt đó.
4. **M4 — Đánh giá riêng nguồn và nội dung.** Kiểm tra đúng mã nguồn, đúng phim/tập và đúng phiên bản theo thời gian trước. Sau đó đối chiếu giờ, giá hoặc điều khoản trong câu trả lời. Mức tin cậy nội bộ có thể dựa vào đối tượng đã xác định rõ hay chưa và có nguồn hợp lệ hay không.

Ví dụ giả lập, một lịch 20:00 được biết lúc 09:00, sau đó đổi thành 21:00 lúc 10:00. Câu hỏi lúc 09:30 mang căn cứ 20:00. Nếu cùng hội thoại hỏi lại lúc 10:30, engine giữ đúng tập từ ngữ cảnh và có thể dùng phiên bản lịch mới. Tình huống này kiểm tra cả việc ghép hội thoại và lọc nguồn theo thời điểm.

## Nhận dữ liệu trực tiếp

```text
WebSocket BTC → lưu event gốc trong SQLite → chuẩn hóa payload → tìm căn cứ → phản hồi
                                                        ↘ dashboard / ca kiểm thử
```

Client mở URL WSS BTC cung cấp, đợi `connection_established` và kiểm tra `track_code` cùng `environment`. BTC phát các bản tin `event` khi phiên chạy. Dashboard hiện hai trạng thái riêng cho việc đã xác nhận kết nối và đang nhận dữ liệu. Luồng chỉ đọc, vì vậy ứng dụng chỉ nhận bản tin. Mất kết nối sẽ thử lại với thời gian chờ tăng dần tối đa 30 giây. Bản ghi đã lưu giúp điều tra các khoảng trống nếu luồng tiếp tục ở sequence cao hơn. Nguồn là tài liệu BTC `Hướng dẫn kết nối WebSocket – Bảng 2 – AI Response Engine.docx`.

Giữ `run_id`, `sequence_number`, `event_id`, `event_time`, `business_event_id` nếu có và `payload` nguyên gốc. Những bản ghi retry cùng ID nghiệp vụ vẫn được lưu riêng. Khi xử lý nghiệp vụ, chọn khóa chống tác động trùng theo yêu cầu BTC. Tách việc thu luồng khỏi tác vụ AI để model chậm vẫn có thể tiếp tục nhận dữ liệu.

Tài liệu đưa một URL production hiện tại và hướng dẫn liên hệ BTC nếu track hoặc môi trường bị khóa hay báo không tồn tại. Việc BTC thay URL khi demo chưa được nêu. Nếu họ cấp URL mới, dán URL vào dashboard rồi bấm **Kết nối / đổi URL**. [Cách chạy dashboard](../apps/dashboard/README.md)

## Phân công và kiểm thử

- **Tùng** dùng dashboard để xác nhận kết nối và kiểm tra event nguyên gốc. Khi có payload thật, chốt ánh xạ sang message nội bộ và thêm worker đọc dữ liệu đã lưu. Phương án đầu tiên là dùng SQLite làm vùng đệm. Kafka có thể dùng thêm nếu cần phân phối luồng cho nhiều consumer.
- **Bình** chốt khóa giữa phim, tập và lịch sử. Xây trước nhánh lịch phát theo thời điểm, rồi xử lý lượt nối tiếp và mở rộng sang giá gói/chính sách. Bộ FAQ/BM25 hiện có dùng được để tìm ứng viên văn bản sau khi có dữ liệu.
- **Nhật** chuẩn bị các ca có nguồn, câu nối tiếp và hết hiệu lực như BTC gợi ý. Thêm hai ca hồi quy cho bản lịch cập nhật sau thời điểm hỏi và hai lựa chọn phim/tập còn mơ hồ. Ghi riêng đối tượng kỳ vọng, mã nguồn kỳ vọng, nội dung phải đúng và hành động kỳ vọng.
