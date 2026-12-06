# Kiểm tra phản hồi WebSocket Track 2

Ngày 06/12/2026, lần kiểm tra trước khi push chạy lại **1.700 yêu cầu nghiệp vụ** lấy từ **75.403 dòng thu** trên ba file SQLite. Nhiều dòng là lượt phát lại hoặc cùng một bản tin được lưu bởi nhiều phiên thu. Mỗi yêu cầu được chọn theo run và ID nghiệp vụ giống cách engine nhận diện bản tin trùng. Phiên kiểm tra dùng workbook BTC với engine deterministic để tái lập kết quả.

| Hành động khi chạy lại | Số yêu cầu |
| --- | ---: |
| Tự trả lời từ căn cứ | 1.082 |
| Hỏi lại | 55 |
| Chuyển nhân viên hỗ trợ | 495 |
| Bỏ qua | 68 |

Có 466 đầu ra đổi nội dung, nguồn hoặc hành động so với kết quả đã lưu gần nhất. Bộ kiểm tra tự động không đánh dấu lỗi trên bản chạy lại theo các tiêu chí đã cài, gồm lỗi xử lý, thiếu nguồn, nguồn hết hiệu lực, hỏi mơ hồ, giọng điệu khi được khen hoặc gặp spoiler và phản hồi tự động cho khiếu nại hay yêu cầu bổ sung nội dung. Chưa có đáp án chuẩn cho từng bản tin. Lần chạy này dùng chế độ deterministic và không đo độ chính xác của Gemini hoặc Hybrid Search trên toàn bộ luồng.

## Ca đối chiếu ở bài viết POST00486

| Tin nhắn | Kết quả đã đối chiếu |
| --- | --- |
| “Vậy còn cái kia thì thế nào ạ?” | Hỏi lại nội dung cần tra, căn cứ POL010 |
| Khen đoạn nhạc cuối của Bức ảnh Bãi Sậy | Cảm ơn về lời khen, dẫn KB2299 |
| Hỏi phim Bức ảnh Bãi Sậy dài bao lâu | Trả **102 phút**, dẫn KB2299 |
| Nhắc đừng kể hết đoạn cuối | Trấn an người xem sẽ tránh tiết lộ đoạn kết, dẫn POL005 |

Các bình luận cùng bài viết được hiển thị chung trên React. Engine dùng lượt của cùng người xem hoặc lượt cha được tham chiếu để chọn ngữ cảnh. Tên phim có các chữ “Cuộc hẹn” và “Chiều” được loại khỏi đoạn dùng để đoán chủ đề nhằm tránh gán nhầm câu khen sang cước phí hoặc lịch.

## Chạy lại

```powershell
python scripts/audit_track2.py tmp/track2-events.sqlite3 tmp/track2-demo-8767.sqlite3 tmp/track2-kafka-8768.sqlite3 --output tmp/track2-answer-audit.jsonl
```

File JSONL ghi câu hỏi, kết quả trước và sau, nguồn và cờ cần xem của từng yêu cầu. File `track2-answer-audit.summary.json` chứa số liệu tổng hợp. Các file xuất nằm trong `tmp/`.
