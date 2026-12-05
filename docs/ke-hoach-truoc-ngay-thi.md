# Synapse — Kế hoạch trước và sau khi mở đề

**Phần có thể chốt trước là cách nhận dữ liệu, nối AI, đo chất lượng và tái tạo kết quả.** Quyết định về nhãn, model, nguồn tri thức và cách nộp cần dựa trên ví dụ chấm thật. Tài liệu này dành cho Tùng, Bình và Nhật ở thời điểm đội mới biết tên Track 2.

## Bàn giao trước ngày thi

| Người | Phần đã có trong repo | Cách tự kiểm tra |
| --- | --- | --- |
| Tùng | Bộ đọc CSV/JSON/JSONL, batch + SQLite, Kafka/Redpanda, giới hạn số lượt gọi đồng thời, retry và hàng lỗi | Chạy diễn tập bên dưới, mở file lỗi để đối chiếu ID. Nếu cần demo Kafka, dùng lệnh trong README |
| Bình | AI mẫu và điểm tích hợp qua hàm Python hoặc HTTP. Contract mẫu có input và output | Mở một dòng input và output trong thư mục diễn tập. Xác định hàm AI nhận gì, phải trả trường nào |
| Nhật | Kiểm tra cấu trúc dữ liệu, bộ tạo tin giả, so nhãn theo ID và Kafka UI để quan sát | So năm nhãn với năm kết quả thành công. Tìm ID của ca lỗi giả lập trong file lỗi |

### Diễn tập trên máy từng thành viên

Từ thư mục gốc repo, chạy bằng Python 3.10 trở lên. Lệnh tự tạo dữ liệu, chạy AI mẫu, so nhãn và kiểm tra mỗi ID xuất hiện đúng số lần trong kết quả thành công hoặc file lỗi. Mỗi lần chạy có thư mục và SQLite riêng.

```powershell
python scripts/rehearse.py
```

Kỳ vọng là dòng `PASS`, 6 ID được đối chiếu, 5 nhãn đúng và 1 lỗi giả lập. Mở đường dẫn in ra để xem input, output và lỗi. Kết quả này kiểm tra đường chạy với dữ liệu giả. Điểm chất lượng của AI thật sẽ đo theo đề BTC.

## Cách quyết định công nghệ khi có đề

### Phần bổ sung tối 05/12

Tìm kiếm công khai theo tên mùa, chủ đề và track chưa xác minh được rulebook FA26. Bài của trường mô tả thử thách IoT của mùa Summer 2026. Căn cứ để chuẩn bị đọc file có nhãn là thông tin đội đã nghe từ BTC. Nhánh FAQ là phương án thử khi đề cấp tài liệu hỏi đáp. [Bài của Đại học FPT về mùa Summer](https://daihoc.fpt.edu.vn/hcm/7569-2/)

**Bình** có thể chạy baseline FAQ offline với tài liệu tự cung cấp gồm ba trường chuỗi `id`, `question`, `answer`. Handler trả nguyên đáp án và mã nguồn khi câu hỏi khớp sau chuẩn hóa chữ hoa, Unicode và dấu câu. Với cách diễn đạt khác, BM25 xếp hạng câu hỏi mẫu và đưa ID ứng viên vào `candidate_sources` cho nhánh chuyển người xử lý. Bình có thể gọi `FAQ.search(text)` để lấy cả nội dung làm ngữ cảnh cho model. Cách dò từ khóa có thể bỏ sót từ đồng nghĩa. Dữ liệu demo bên dưới là giả lập.

```powershell
$env:SYNAPSE_FAQ_FILE = 'data/samples/demo-faq.jsonl'
python -m services.streaming batch data/samples/demo-faq-input.jsonl --run-id faq-demo-v1 --handler services.ai_engine.faq:respond --output tmp/faq-predictions.jsonl
python -m services.sync_and_eval.submission data/samples/demo-faq-input.jsonl tmp/faq-predictions.jsonl tmp/faq-submission.csv --column id=message_id --column label=action
```

**Tùng và Nhật** có thể dùng lệnh cuối nếu đề chấm file có ID. Đọc tên cột từ file mẫu BTC, chọn từng cột bằng `--column tên_nộp=tên_nội_bộ`. Dùng `--input-id` và `--prediction-id` khi hai file dùng tên ID khác nhau. Công cụ kiểm tra dòng thiếu, thừa, trùng ID và trường bị thiếu trước khi xuất theo thứ tự input. Nếu một tin rơi vào DLQ, xử lý lại tin đó trước khi xuất. Nhật vẫn cần kiểm tra kiểu dữ liệu, tập nhãn hợp lệ và nội dung theo rubric thật.

- **BTC cấp file, yêu cầu dự đoán nhãn** → Tùng chọn batch. Bình tạo mốc so sánh bằng nhãn phổ biến nhất, thử TF-IDF + Logistic Regression nếu có tập train. Nhật giữ riêng validation trước khi đội chỉnh model hoặc prompt để tránh rò rỉ đáp án. [Hướng dẫn tránh rò rỉ dữ liệu của scikit-learn](https://scikit-learn.org/stable/common_pitfalls.html#data-leakage)
- **BTC yêu cầu viết phản hồi** → Bình bắt đầu bằng một lần gọi model được phép, đưa lịch sử và dữ kiện được cấp vào prompt. Với chính sách dài, thử RAG. Với trạng thái đơn, dùng SQL/API theo ID. Nhật chấm tính đúng sự thật và mức độ đáp ứng yêu cầu.
- **Có nhiều nhánh xử lý thực sự khác nhau** → Bình thử router, có thể so Jev với cách phân loại hiện có trên cùng tập tiếng Việt nếu quy định cho phép dịch vụ ngoài. Chỉ thêm bước đánh giá tự động nếu nó bắt được lỗi quan trọng mà đội đo được. [Nghiên cứu về routing và evaluator](https://www.anthropic.com/research/building-effective-agents)
- **BTC gọi endpoint đồng bộ** → Tùng dựng endpoint theo contract và timeout chính thức. **Nếu cần luồng sự kiện, nhiều consumer hoặc replay**, dùng Kafka đã chuẩn bị. Đo số worker với AI thật và quota trước khi chạy toàn bộ.

## Kế hoạch 60 phút đầu

Nếu BTC chấm nhãn, Nhật có thể chạy ngay lệnh sau với hai đường dẫn thật.

```powershell
python -m services.streaming eval tmp/demo-output.jsonl data/samples/demo-labels.jsonl
```

Ngoài accuracy, báo cáo có precision, recall, F1 và số mẫu của từng lớp (`per_class`). Ví dụ, recall thấp ở `escalate` nghĩa là engine bỏ sót nhiều ca cần chuyển người. Macro-F1 lấy trung bình F1 trên các nhãn xuất hiện trong đáp án hoặc dự đoán của những ID có đáp án. Dự đoán thiếu làm giảm recall của lớp đúng. Nếu BTC quy định một danh sách lớp cố định hoặc cách tính khác, dùng quy ước BTC khi báo điểm thi.

| Mốc gợi ý | Việc cả đội cần hoàn thành | Bằng chứng để chuyển bước |
| --- | --- | --- |
| 0–10 phút | Tùng ghi hình thức nộp, deadline và ID. Bình đánh dấu trường nào thấy lúc dự đoán. Nhật chép tiêu chí chấm và quy định dùng dữ liệu/API/code chuẩn bị sẵn | Cùng đọc một input chính thức và thống nhất một output hợp lệ |
| 10–30 phút | Tùng map cột và đường xuất. Bình viết baseline nhỏ nhất phù hợp. Nhật chọn mẫu giữ riêng có cả ca dễ, ca thiếu dữ kiện và ca dễ nhầm nếu có | Chạy đầu đến cuối vài dòng thật hoặc một request theo mẫu BTC |
| 30–45 phút | Nhật chấm baseline. Bình phân nhóm lỗi. Tùng đo thời gian, tỉ lệ lỗi và ước lượng thời gian chạy hết input | Có kết quả phiên bản đầu, điểm hoặc rubric, lỗi tiêu biểu và run ID |
| 45–60 phút | Chọn một thay đổi theo lỗi mất điểm nhiều nhất. Chạy lại trên cùng tập và so kết quả. Giữ bản tốt nhất có thể nộp | Một file hoặc endpoint đúng contract và bảng so hai lần chạy |

Mỗi lần thử, Nhật ghi một dòng gồm **run ID, tập dữ liệu, cấu hình model/prompt, điểm theo BTC, số dòng thiếu hoặc lỗi, thời gian và quyết định giữ hay bỏ**. Đổi run ID khi thay engine để đo kết quả mới.

[Hướng dẫn chạy dự án](../README.md) · [Chi tiết công nghệ và phân công](cong-nghe-va-cach-lam-track-2.md)
