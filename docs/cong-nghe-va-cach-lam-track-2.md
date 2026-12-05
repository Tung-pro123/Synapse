# Synapse | Công nghệ và cách làm Track 2 – AI Response Engine

**Mục tiêu đầu tiên của đội là tạo được một kết quả đúng định dạng mà BTC có thể chấm.** Khi chưa có đề, đội đã chuẩn bị hai đường chạy dùng chung bộ xử lý Python, kho kết quả SQLite và AI mẫu. Ba hành động `reply`, `ignore`, `escalate` là ví dụ nội bộ. Sáng thi, cả đội chốt lại các trường đầu vào, đầu ra và cách tính điểm bằng một ví dụ thật. [Contract hiện tại](../contracts/message_contract.json)

## 1. Chọn kiến trúc theo cách BTC nhận kết quả

| BTC yêu cầu gì? | Tùng chọn gì? | Kết quả cần bàn giao |
| --- | --- | --- |
| Phát file và thu file dự đoán | Batch Python đọc CSV, JSON hoặc JSONL. SQLite lưu kết quả theo từng lần chạy | File đúng tên cột, ID và thứ tự BTC yêu cầu. Đối chiếu riêng những dòng lỗi |
| Gọi API và đợi phản hồi ngay | Bổ sung endpoint đồng bộ, chẳng hạn bằng FastAPI, gọi hàm của Bình với timeout theo đề | Một request mẫu từ phía BTC nhận đúng HTTP status và response body |
| Tin đến liên tục, cần xem trực tiếp hoặc đọc lại luồng | Dùng Redpanda qua giao thức Kafka. Producer gửi tin với key là mã hội thoại. Worker gọi AI. Kafka UI cho Nhật xem các topic | Một input đi hết luồng và có thể truy kết quả theo ID |

**Có 10.000 dòng vẫn có thể chọn batch.** File gốc dùng được để chạy lại sau khi Bình sửa model. Kafka đáng dùng khi AI, dashboard và các consumer khác cần đọc cùng luồng theo tiến độ riêng. Đội đã có sẵn Redpanda, worker và Kafka UI trong repo. [Hướng dẫn Kafka và Docker](../services/streaming/README.md)

## 2. Tùng điều phối tải và giữ kết quả

Python dùng `ThreadPoolExecutor` để chạy nhiều worker. Với batch, mỗi hội thoại được xử lý tuần tự, các hội thoại khác nhau có thể chạy song song. Với Kafka, các tin cùng key vào cùng partition và mỗi worker xử lý tuần tự các tin được giao. Worker ghi kết quả vào SQLite, chờ broker xác nhận output rồi mới commit offset đầu vào. Nếu có sự cố ở giữa các bước, downstream dùng cặp `(run_id, message_id)` để nhận diện output trùng.

| Engine của Bình | Mức thử đầu tiên | Cách chốt |
| --- | --- | --- |
| Gọi AI qua API | 4 worker. Đặt thêm `--requests-per-second` theo quota thực tế | So 2, 4 và 6 worker trên cùng tập. Ghi số tin hoàn tất/phút, độ trễ, lỗi 429 và timeout |
| Model local trên một GPU | 1 worker | Thử 2 worker, đo tốc độ và bộ nhớ GPU |

Ví dụ API cho phép bắt đầu 2 lượt gọi mỗi giây và mỗi lượt mất trung bình 2 giây. Khoảng 4 lượt đang xử lý đồng thời có thể duy trì tốc độ đó. Khi so cấu hình, dùng **run ID mới cho mỗi lần** để tránh lấy lại kết quả SQLite của lần trước. Nếu có giới hạn token/phút, đo thêm lượng token thực tế.

Lỗi kết nối, timeout hoặc HTTP 429 được thử lại có giới hạn. Tin hết lượt thử đi vào hàng lỗi `ai-dlq`. Trước khi nộp, Tùng đối chiếu ID trong kết quả thành công và hàng lỗi với toàn bộ ID đầu vào.

## 3. Bình chọn AI theo đầu ra

| Dạng bài | Cách làm đầu tiên | Nhật kiểm tra gì? |
| --- | --- | --- |
| Dự đoán nhãn, có nhiều ví dụ đã gắn nhãn | Huấn luyện TF-IDF theo cụm ký tự + Logistic Regression với scikit-learn. Giữ dấu tiếng Việt | So với cách luôn đoán lớp phổ biến nhất. Xem lớp hiếm và các nhãn hay nhầm |
| Sinh câu trả lời hoặc có ít ví dụ | Nếu được dùng API ngoài, thử một lượt gọi LLM với chỉ dẫn, ví dụ từ tập train và định dạng output. Nếu thi offline, thử model instruct hỗ trợ tiếng Việt trên máy thi | Đúng yêu cầu, đúng dữ kiện, đúng format, chi phí và thời gian mỗi tin |
| Hỏi đáp theo FAQ hoặc chính sách | Với ít tài liệu, đưa đoạn liên quan vào prompt. Khi kho lớn, dùng BM25 lấy đoạn trước khi sinh câu trả lời. Giữ ID đoạn nguồn | Đoạn đúng có được tìm thấy không? Câu trả lời có bám đoạn đó không? Thử embedding đa ngôn ngữ nếu hay bỏ sót cách diễn đạt tương đương |
| Cần lịch sử hội thoại hoặc dữ kiện riêng | Ghép các lượt tới thời điểm dự đoán. Với tình trạng đơn, tra theo mã đơn từ dữ liệu hoặc API BTC cấp | Dùng đúng hội thoại, đúng đơn và xử lý được trường hợp thiếu dữ liệu |

Bình nối engine bằng hàm Python `respond(message) -> dict` hoặc endpoint HTTP nhận JSON. Nếu đề chỉ yêu cầu văn bản hoặc một bộ nhãn khác, Bình và Tùng sửa kiểm tra output, routing và định dạng xuất theo mẫu BTC. Chỉ thử thêm agent khi xác định được lỗi cụ thể và có tập đo để biết bước mới có cải thiện kết quả. [Mẫu prompt và phương án AI](../services/ai_engine/track2.md)

### Khi một câu hỏi cần cả tài liệu lẫn dữ liệu trong hệ thống

**Phương án phân loại và điều hướng bằng Jev.** Bình có thể dùng kiểu `Choice` của Jev để chọn nhánh từ danh sách đội định nghĩa, chẳng hạn tra đơn, tra chính sách hoặc tra cả hai. Code Python thực thi nhánh được chọn. Sau khi LLM viết phản hồi, Nhật có thể dùng Jev chấm một tiêu chí cụ thể bằng rubric, rồi đối chiếu với điểm người chấm trên mẫu tiếng Việt. Đây là phương án thử nghiệm khi BTC cho phép dùng dịch vụ ngoài. [Tài liệu Jev](https://github.com/jevmodel/jev-ai)

Ví dụ khách hỏi “Đơn 123 của tôi giao tới đâu rồi, nếu hộp bị móp thì có được đổi không?”. Engine cần hai nguồn bằng chứng trước khi viết phản hồi.

1. **Tra dữ kiện nghiệp vụ qua SQL hoặc API.** Hàm đọc đơn nhận mã đơn và danh tính khách đã xác thực, kiểm tra quyền xem rồi trả các trường cần thiết như trạng thái và thời điểm cập nhật. Với bài thi, dùng bảng dữ liệu hoặc API do BTC cấp. SQLite đang có trong repo lưu kết quả chạy của đội.
2. **Tra điều khoản bằng RAG.** Tách chính sách thành đoạn và gắn mã nguồn. Tìm các đoạn liên quan tới hàng hư hỏng khi giao bằng BM25. Nếu hay bỏ sót các cách nói như “móp hộp”, thử tìm kiếm theo embedding và so kết quả trên cùng bộ câu hỏi.
3. **Sinh câu trả lời từ kết quả tra cứu.** Đưa trạng thái đơn và đoạn điều khoản vào ngữ cảnh của LLM. Giữ mã nguồn để Nhật đối chiếu. Nếu chính sách yêu cầu ảnh, câu trả lời cần nêu điều kiện đó. Nếu chưa tra được đơn, hỏi lại thông tin cần thiết.

Nếu người dùng chỉ hỏi trạng thái đơn, có thể trả bằng mẫu câu từ kết quả SQL/API. Nếu chỉ hỏi chính sách, chạy nhánh tìm tài liệu. Đây là phương án tích hợp khi nhận được nguồn dữ liệu thật.

## 4. Nhật đánh giá và chuẩn bị demo

- **Dữ liệu**. Kiểm tra ID trống, ID lặp, cột text và phân bố nhãn. Chia train/validation theo hội thoại nếu có nhiều lượt. Chỉ đưa vào engine những cột được cung cấp lúc chấm.
- **Đánh giá**. Ưu tiên metric của BTC. Với nhãn, đối chiếu từng ID và xem bảng nhầm lẫn. Với câu trả lời, giữ một bảng gồm input, nguồn, output, lỗi và phiên bản engine. Chạy các phiên bản trên cùng tập validation.
- **Demo**. Chọn ba tin thể hiện một ca thông thường, một ca cần dữ liệu hoặc người xử lý và một ca AI lỗi rồi thử lại. Có thể xem luồng bằng Kafka UI hoặc mở file kết quả khi thi batch. [Công cụ giả lập và đánh giá](../services/sync_and_eval/README.md)

## 5. Chạy thử từ thư mục gốc

Các lệnh PowerShell sau chạy AI mẫu bằng Python. Chọn run ID mới khi thay engine hoặc cấu hình.

```powershell
python -m services.streaming simulate --output tmp/team-input.jsonl
python -m services.sync_and_eval.inspect_data tmp/team-input.jsonl --text-field text --id-field message_id
python -m services.streaming batch tmp/team-input.jsonl --run-id team-w4 --workers 4 --output tmp/team-output.jsonl --failures-output tmp/team-errors.jsonl
python -m services.streaming eval tmp/team-output.jsonl data/samples/demo-labels.jsonl
```

Dữ liệu mẫu có 6 tin. Kỳ vọng là 5 kết quả, 1 lỗi được giả lập và 5 nhãn để đối chiếu. Khi dùng dữ liệu BTC, thay đường dẫn, ánh xạ cột và thay AI mẫu bằng handler của Bình. [Lệnh tích hợp AI và chạy Kafka](../README.md)

## 6. Phối hợp trong 45 phút đầu

| Thời gian gợi ý | Tùng | Bình | Nhật |
| --- | --- | --- | --- |
| 0–15 phút | Đọc cách nộp, ID, timeout và quota | Xác định đầu vào được phép dùng và đầu ra cần dự đoán | Đọc rubric, chọn vài ca đại diện |
| 15–30 phút | Map một nhóm input thật, nối đường xuất | Làm baseline cho output đã chốt | Chuẩn bị đáp án hoặc tiêu chí đọc từng ca |
| 30–45 phút | Xuất file hoặc gọi endpoint từ đầu đến cuối | Kiểm tra những câu sai và nguyên nhân | Chấm bản đầu, báo nhóm lỗi mất nhiều điểm nhất |

Sau mốc này, đội chọn thay đổi tiếp theo theo điểm có thể cải thiện và thời gian còn lại. Tùng giữ cấu hình của bản chạy tốt nhất để cả đội có thể tái tạo kết quả khi nộp.
