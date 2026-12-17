# Bộ thử nghiệm mỉa mai tiếng Việt v1

10.000 bình luận tổng hợp, chưa được người duyệt xác nhận. Xem bằng Excel qua preview.csv. Mỗi dòng CSV chỉ hiện khía cạnh chính. JSONL chứa đầy đủ các khía cạnh và đoạn bằng chứng.

100 cặp ý gốc × 5 cách mở đầu × 10 biến thể × 2 phía đối chứng. Mỗi cặp có một câu mang ý mỉa mai theo chủ đích người soạn và một câu hiểu theo nghĩa trực tiếp. Một số câu vẫn có thể hiểu khác, đặc biệt khi có emoji, phủ định hoặc nói giảm. Tỷ lệ mỉa mai 50% do thiết kế.

| Tệp | Số dòng | Số họ câu | Mục đích |
|---|---:|---:|---|
| train.jsonl | 7.000 | 70 | Ứng viên huấn luyện sau rà soát |
| dev.jsonl | 1.000 | 10 | Chọn ngưỡng và phân tích lỗi |
| test.jsonl | 2.000 | 20 | Kiểm thử hồi quy, gồm ví dụ lỗi đã biết |

Các họ câu giữ nguyên trong một tập. Cách mở đầu và khung biến thể dùng chung giữa các tập. 10.000 dòng không tương đương 10.000 quan sát độc lập. Tránh dùng kết quả này để ước lượng độ chính xác thực tế. Cần thêm tập bình luận thật được duyệt độc lập.

- Dùng trường text làm đầu vào. ID, cue, theme, pair_id, family, ironic và các nhãn đều có thể tiết lộ đáp án. Không đưa chúng vào văn bản cho model.
- ironic biểu thị lối nói. target_sentiment biểu thị cảm xúc hàm ý với target_aspect. Một câu mỉa mai có thể khen. annotation theo định dạng ABSA hiện có. Trình train hiện tại chưa học trường ironic.
- Khi duyệt, đọc câu trước khi xem nhãn, đánh dấu câu mơ hồ, sửa bằng chứng và lưu kết quả riêng. Không thêm cả ba tệp vào extra-authored vì bước chuẩn bị corpus có thể chia lại tập.
- Nên báo cáo tỷ lệ gán nhầm lời chê thành lời khen, tỷ lệ từ chối và tỷ lệ cặp đúng cả hai phía theo từng chủ đề. Tách riêng kết quả kiểm thử ngoài bộ tổng hợp.

Tạo lại từ thư mục gốc bằng python -m scripts.build_irony_dataset. Lệnh ghi lại các tệp sinh tự động. Kiểm tra bằng python -m unittest tests.test_irony_dataset.
