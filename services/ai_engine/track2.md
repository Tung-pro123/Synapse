# Phương án kỹ thuật cho ngày nhận đề

Đọc ví dụ input ở **thời điểm chấm** và một output hợp lệ. Ghi lại các trường bắt buộc, danh sách nhãn, ngôn ngữ, nguồn tài liệu, quy định dùng API ngoài và tiêu chí tính điểm. Ba nhánh trong demo là giả định của đội. Nếu đề chấm nhãn khác hoặc chỉ chấm văn bản, sửa bộ kiểm tra output và logic chọn route trong `services/streaming/pipeline.py` trước khi chạy.

| Dấu hiệu trong đề | Bản đầu tiên có thể đo | Phép thử quyết định bước tiếp |
| --- | --- | --- |
| Một tin cần dự đoán nhãn, có tập huấn luyện | Bình dùng TF-IDF n-gram ký tự và Logistic Regression bằng scikit-learn. Giữ nguyên dấu tiếng Việt. Dùng lớp phổ biến nhất làm mốc | Nhật so điểm theo metric BTC trên tập giữ riêng. Xem macro-F1 và lỗi theo từng lớp nếu nhãn lệch |
| Nhãn ít ví dụ hoặc cần sinh phản hồi tự do | Một lượt gọi LLM được BTC cho phép. Đưa chỉ dẫn, các trường input và vài ví dụ từ tập train vào prompt. Yêu cầu JSON theo schema nếu đầu ra có cấu trúc | Chạy cùng một tập trên hai cấu hình. So độ đúng, lỗi format, chi phí và độ trễ trước khi chọn model |
| BTC cấp FAQ hoặc chính sách | Nếu tài liệu ngắn, đưa nguyên phần liên quan vào ngữ cảnh. Khi tài liệu lớn, truy xuất theo từ khóa bằng BM25, giữ mã đoạn nguồn rồi sinh phản hồi | Kiểm tra đoạn đúng có nằm trong top-k. Thử embedding đa ngôn ngữ nếu thường bỏ sót câu diễn đạt khác nghĩa đen nhưng cùng ý |
| Input có nhiều lượt hội thoại | Ghép lịch sử tới đúng lượt hiện tại, giữ vai người nói và thứ tự thời gian | Giữ trọn một hội thoại trong cùng tập khi chia train/validation. Kiểm tra câu ngắn như “còn cái kia thì sao?” |
| Cần dữ kiện động như trạng thái đơn | Dùng hàm tra cứu theo ID trong dữ liệu hoặc API BTC cấp, rồi truyền kết quả cho bước sinh | Kiểm tra ID không tồn tại và trường thiếu. Chỉ đưa sự kiện có căn cứ vào câu trả lời |

## Mẫu chỉ dẫn cho Bình

```text
Nhiệm vụ: {mục tiêu từ đề}
Đầu ra bắt buộc: {schema hoặc định dạng văn bản}
Các nhãn và định nghĩa: {nếu có}
Quy tắc khi thiếu dữ kiện: {theo đề}
Ví dụ đã được phép dùng: {ví dụ từ tập train}
Dữ liệu để xử lý: {tin hiện tại, lịch sử được phép, tri thức liên quan}
Chỉ trả về đầu ra đã yêu cầu.
```

Nếu BTC yêu cầu chạy offline, ưu tiên baseline CPU cho phân loại. Với sinh văn bản, thử một model instruct hỗ trợ tiếng Việt đã có trên máy và đo trên phần cứng thi trước khi chọn. Multi-agent là thử nghiệm sau khi đội đã xác định một bước riêng cần cải thiện và có phép đo lợi ích.

## Đường chạy và tiêu chí demo

- **Tùng** dùng batch + SQLite để xuất file đầu tiên. Dùng Kafka/Redpanda nếu cần phân phối event cho nhiều consumer hoặc replay luồng trực tiếp. Số worker và tốc độ gọi AI phải theo hạn mức model. Nếu BTC gọi API đồng bộ, dựng endpoint đúng contract và trả kết quả trong timeout của họ.
- **Bình** chuẩn bị một baseline và một biến thể cho lỗi hay gặp nhất. Ghi model, phiên bản prompt, cấu hình truy xuất và run ID cho từng lần so sánh.
- **Nhật** giữ một tập validation riêng. Với nhãn, tính điểm theo ID và đếm dòng thiếu. Với câu trả lời, đọc đối chiếu sự thật, mức độ đáp ứng yêu cầu và thông tin tự thêm. Với RAG, tách lỗi lấy sai tài liệu khỏi lỗi trả lời sai dù tài liệu đúng.
- **Cả đội** trong 15 phút đầu đọc đề và xác nhận một output hợp lệ. Mục tiêu 30 phút kế tiếp là xuất một bộ kết quả nhỏ đúng format. Chọn bước tối ưu tiếp theo theo nhóm lỗi làm mất nhiều điểm nhất.
