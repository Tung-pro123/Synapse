# Synapse Demo Dashboard (Nhật)

Kafka UI ở `http://localhost:8080` dùng để xem luồng demo hiện tại. Lọc event theo `run_id` hoặc xuất dữ liệu bằng `python -m services.streaming export`. [Cách chạy demo](../../README.md)

Phạm vi dashboard dự kiến cho Nhật
- Theo dõi luồng tin nhắn real-time qua 3 nhánh (`Trả lời` / `Bỏ qua` / `Chuyển lên cao`).
- Màn hình xử lý Escalation cho nhân viên (Human-in-the-loop).
- Thống kê độ trễ, tỷ lệ retry, độ chính xác và log chặn bảo mật.

## Kết nối WebSocket Track 2

Dashboard có chế độ Kafka cho luồng thật và chế độ xử lý trực tiếp trong Python. Xem lệnh chạy Redpanda, trạng thái tích hợp và các phần đang làm tại [Trạng thái dự án Track 2](../../docs/trang-thai-du-an-track-2.md).

Mở PowerShell ở thư mục gốc repo. Dashboard dùng Python 3.10 trở lên.

```powershell
python -m pip install -r apps/dashboard/requirements.txt
python -m apps.dashboard
```

Mở [dashboard cục bộ](http://127.0.0.1:8765). Ô URL điền sẵn URL production từ tài liệu. Bấm **Kết nối / đổi URL** để mở luồng. Nếu BTC cấp URL khác, dán URL mới rồi bấm lại nút đó. Dùng `--port` để đổi cổng dashboard hoặc `--url` để điền sẵn URL demo khác khi khởi động. `ws://` dùng được với server giả lập trên máy, còn URL BTC dùng `wss://`.

Dashboard hiển thị track, môi trường và trạng thái. Khi nhận `connection_established`, trạng thái là **Đã kết nối · chờ BTC phát**. Bảng hiển thị nội dung bình luận, phim, chủ đề và thời điểm. Chọn một bình luận để xem ID hội thoại, cảm xúc, độ ưu tiên, lịch sử hội thoại và JSON gốc. Có thể tìm theo nội dung, ID hoặc chủ đề và lật trang để xem những bản tin cũ.

Toàn bộ event được lưu theo thứ tự đến trong bảng `track_events` của `tmp/track2-events.sqlite3`. Bản ghi vẫn xem được sau khi đổi URL hoặc mở lại dashboard với cùng file SQLite. Bấm **Tải toàn bộ JSONL** để lấy một bản tin gốc trên mỗi dòng, kể cả retry. Dữ liệu runtime nằm trong `tmp/`, thư mục được Git bỏ qua. Dùng `--db` để chọn file khác, chẳng hạn khi diễn tập với luồng giả lập. Bấm **Ngắt kết nối** để dừng phiên và retry.

X-Ray hiển thị kết quả AI đã nối với event. Chọn bản tin mới để xem căn cứ, hành động đề xuất và thông tin Kafka nếu chạy qua broker. [Phân tích đề Track 2](../../docs/phan-tich-de-thi-track-2.md)

Kafka UI ở `http://localhost:8080` dùng cho luồng Kafka đã chuẩn bị. [Cách chạy demo Kafka](../../README.md)
