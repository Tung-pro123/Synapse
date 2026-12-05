# Synapse Demo Dashboard (Nhật)

Kafka UI ở `http://localhost:8080` dùng để xem luồng demo hiện tại. Lọc event theo `run_id` hoặc xuất dữ liệu bằng `python -m services.streaming export`. [Cách chạy demo](../../README.md)

Phạm vi dashboard dự kiến cho Nhật
- Theo dõi luồng tin nhắn real-time qua 3 nhánh (`Trả lời` / `Bỏ qua` / `Chuyển lên cao`).
- Màn hình xử lý Escalation cho nhân viên (Human-in-the-loop).
- Thống kê độ trễ, tỷ lệ retry, độ chính xác và log chặn bảo mật.
