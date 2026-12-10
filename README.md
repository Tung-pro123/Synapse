# Synapse

**Bắt đầu ở đây khi tiếp quản dự án:** [Bối cảnh sản phẩm, kiến trúc, hướng dẫn chạy và tiến trình](docs/ban-giao-synapse.md). Tài liệu ghi rõ phần đã có trên GitHub, phần đang phát triển trong workspace và kế hoạch phòng live.

## Nền tảng ban đầu từ SEAL Hackathon

Synapse chuẩn bị cho Track 2 **AI Response Engine**. Luồng mẫu nhận tương tác, giới hạn tải gọi AI, ghi kết quả và đưa tương tác vào một trong ba nhánh `reply`, `ignore`, `escalate`. [Hợp đồng JSON nội bộ](contracts/message_contract.json) là bản dùng để tích hợp trong lúc chờ đề BTC.

Đề chính thức hướng đến trợ lý LumaPlay trả lời theo tài liệu, lịch sử cập nhật và ngữ cảnh hội thoại. [Trạng thái dự án và cách chạy Kafka](docs/trang-thai-du-an-track-2.md) · [Phân tích đề LumaPlay](docs/phan-tich-de-thi-track-2.md) · [Dashboard X-Ray](apps/dashboard/README.md)

## Chạy thử ngay

Cả đội có thể bắt đầu bằng một lệnh diễn tập và dùng bảng phân công cho giờ đầu khi nhận đề. [Kế hoạch trước ngày thi](docs/ke-hoach-truoc-ngay-thi.md)

Tài liệu chung của Tùng, Bình và Nhật bao gồm cách chọn kiến trúc, số worker, giải pháp AI và cách đánh giá theo đề. [Công nghệ và cách làm Track 2](docs/cong-nghe-va-cach-lam-track-2.md)

Mở PowerShell tại thư mục gốc repo. Phần batch chạy với Python 3.10 trở lên và AI mẫu theo từ khóa.

```powershell
python -m services.streaming simulate --output tmp/demo-input.jsonl
python -m services.streaming batch tmp/demo-input.jsonl --run-id demo-batch --output tmp/demo-output.jsonl --failures-output tmp/demo-failures.jsonl
python -m services.streaming eval tmp/demo-output.jsonl data/samples/demo-labels.jsonl
```

Sáu tương tác mẫu cho ra hai `reply`, một `ignore`, hai `escalate` và một lỗi hết lượt thử. Một trong hai `reply` thành công sau retry. Lệnh `eval` so sánh `action` với năm nhãn mẫu, tính cả dự đoán bị thiếu vào mẫu số và in bảng nhầm lẫn. Các nhãn này minh họa cách đánh giá.

Chạy lại các test bằng `python -m unittest discover -s tests -v`.

### Đánh giá & kiểm thử (Module 03)

Bộ test độc lập được lưu tách biệt tại [data/eval/](data/eval/) gồm 2 tập chính:
- `data/eval/testset_core_v1.json` (10 ca: giá gói, lịch phát sóng, time-travel tại điểm cắt `18:00`, khuyến mãi, mã lỗi, coreference & từ chối ngoài KB).
- `data/eval/testset_policy_v1.json` (10 ca: hoàn tiền, bảo mật/OTP, pháp lý/bản quyền, spam, lịch chưa công bố/thiếu tập, đa lượt `conversation_history`, clarify `POL010`).

Chạy kiểm thử và đánh giá tự động:

```powershell
# Chạy toàn bộ unit + integration + regression tests (33 tests)
python -m unittest discover -s tests -v

# Chạy CLI đánh giá so sánh System vs Baseline (BM25 thuần) + xuất báo cáo Markdown
python -m services.sync_and_eval.evaluation --testset core_v1 --testset policy_v1 --engine deterministic --report docs/eval_report_latest.md --min-pass-rate 0.8

# Đánh giá với mô hình Ollama qwen3:8b đang chạy cục bộ (ollama serve)
python -m services.sync_and_eval.evaluation --testset core_v1 --testset policy_v1 --engine ollama --min-pass-rate 0.7
```

- Báo cáo kiểm thử đầy đủ (Data Validation 9 tiêu chí, kết quả `core_v1` & `policy_v1` trên `deterministic` và `ollama`, hồi quy & API): [docs/TEST_REPORT.md](docs/TEST_REPORT.md).
- Quy trình CI/CD tự động: [.github/workflows/ci.yml](.github/workflows/ci.yml) tự chạy `unittest`, hồi quy `core_v1` & `policy_v1` (`--min-pass-rate 0.9`), upload artifact báo cáo và build `apps/dashboard` mỗi lần push/PR vào `main`.
- Lưu ý test skip: 1 test (`test_kafka_outbox_is_durable_and_result_is_idempotent` trong `tests/test_track_receiver.py`) được đánh dấu `@unittest.skipUnless(..., "Install streaming/requirements.txt")` vì phụ thuộc `confluent_kafka` chỉ dùng khi chạy cụm Kafka/Docker trong `services/streaming/requirements.txt`.

### Chạy cùng Kafka

Cài và khởi động Docker Desktop, sau đó chạy các lệnh sau. Kafka UI tại [localhost:8080](http://localhost:8080) hiển thị input, phản hồi, escalation, sự kiện retry và tin lỗi.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r services/streaming/requirements.txt
docker compose -f infra/docker-compose.yml up -d
.\.venv\Scripts\python.exe -m services.streaming publish tmp/demo-input.jsonl
.\.venv\Scripts\python.exe -m services.streaming worker --run-id demo-stream --workers 3 --idle-seconds 15
python -m services.streaming export --run-id demo-stream --output tmp/demo-stream-output.csv
python -m services.streaming export --run-id demo-stream --failures --output tmp/demo-stream-failures.jsonl
```

Bỏ `--idle-seconds` để worker tiếp tục nghe. Dùng `--run-id demo-replay` để đọc lại các input còn lưu trên broker và ghi một lần chạy riêng. Chạy lại với cùng `--run-id` và cùng SQLite để tiếp tục từ offset cũ. [Chi tiết cách chạy và xử lý lỗi](services/streaming/README.md)

Để giả lập 10.000 input, dùng `simulate --count 10000 --namespace load --output tmp/load.jsonl`. Với dữ liệu giả, đặt `--retry-delay 0` để đo khả năng đưa tin qua pipeline nhanh hơn. Dùng topic đầu vào riêng nếu muốn lần chạy này chỉ đọc bộ test tải.

## Khi nhận đề BTC

Xem [các phương án cho Track 2](services/ai_engine/track2.md) để chọn mô hình, phương thức chạy và cách đo theo đầu ra BTC yêu cầu. Xem nhanh tên cột bằng `python -m services.sync_and_eval.inspect_data tmp/demo-input.jsonl`. Thêm `--text-field text --id-field message_id` để đếm dòng lỗi hoặc ID lặp. Với file nhãn mẫu, thử `python -m services.sync_and_eval.inspect_data data/samples/demo-labels.jsonl --label-field action`.

1. **Tùng** đọc vài dòng thật, xác định cột ID, nội dung, hội thoại và cách nộp. Map tên cột qua CLI. Dùng `batch` để ra file sớm nếu BTC chấm file, hoặc nối `worker` nếu bài cần chạy luồng liên tục.
2. **Bình** chốt nhãn nào hệ thống được nhận, nhãn nào phải dự đoán, rồi nối hàm AI hoặc endpoint HTTP. Chuyển nhãn nội bộ sang nhãn BTC tại lớp xuất theo đề.
3. **Nhật** dùng tập có nhãn để kiểm tra đầu ra, chọn vài ca demo và đọc kết quả từ Kafka UI hoặc file export. Nếu BTC chấm chất lượng câu trả lời, bổ sung tiêu chí của BTC vào bộ đánh giá.
4. Cả đội chạy vài dòng theo đúng định dạng nộp trước khi chạy toàn bộ. Giữ ID gốc và kiểm tra số dòng thành công, số dòng lỗi và thứ tự nếu BTC chấm theo thứ tự.

Ví dụ ánh xạ một file CSV giả định nếu cột `id`, `session` và `comment` là đầu vào. Cờ `--context-field` dùng cho một cột BTC cho phép dùng lúc dự đoán.

```powershell
python -m services.streaming batch data/samples/input.csv --run-id official-v1 --field message_id=id --field conversation_id=session --field text=comment --context-field intent_hint --handler services.ai_engine.engine:respond --output tmp/submission.csv --failures-output tmp/submission-errors.jsonl
```

`input.csv`, `intent_hint` và `services.ai_engine.engine:respond` là ví dụ, thay bằng tên thực tế khi tích hợp. `batch` giữ thứ tự input trong file kết quả. CSV xuất ra dùng các trường nội bộ, cần map schema nộp sau khi có đề. File lỗi giúp đối chiếu các ID chưa có kết quả.

| Thành viên | Thư mục |
| --- | --- |
| Tùng | [Streaming](services/streaming/) và [hạ tầng](infra/) |
| Bình | [AI engine](services/ai_engine/) |
| Nhật | [Demo](apps/dashboard/) và [đồng bộ, giả lập, đánh giá](services/sync_and_eval/) |
