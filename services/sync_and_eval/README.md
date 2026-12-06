# Knowledge Sync, Traffic Simulator & Evaluation (Nhật)

`dataset.py` tạo dữ liệu giả và so sánh nhãn `action` theo ID. Các lệnh sau chạy từ thư mục gốc.

```powershell
python -m services.streaming simulate --count 10000 --namespace load --output tmp/load.jsonl
python -m services.streaming eval tmp/demo-output.jsonl data/samples/demo-labels.jsonl
```

Khi có dữ liệu BTC, dùng `--id-field` và `--label-field` để chỉ định cột trong file nhãn. Chỉ số hiện tại là độ chính xác phân loại `action` và số kết quả bị thiếu. Đồng bộ kho tri thức, tiêu chí chất lượng câu trả lời và màn hình demo sẽ nối theo đề.
