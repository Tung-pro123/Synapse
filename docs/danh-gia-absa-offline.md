# Đánh giá ABSA offline

Chạy từ gốc repo với checkpoint ViSoBERT v2 đã có trên máy.

```powershell
.\.venv\Scripts\python.exe -m scripts.evaluate_demo_absa --output tmp/demo/absa-comparison-$(New-Guid).json
```

Lệnh so sánh luật dự phòng và ViSoBERT CPU trên cùng trường hợp. File kết quả lưu dự đoán, nhãn tham chiếu, bằng chứng, phiên bản model, độ trễ sau làm nóng, độ trễ lần đầu chế độ lạnh và các chỉ số theo nhãn. Tỷ lệ vào diện cần duyệt dùng trạng thái chưa chắc hoặc điểm dưới 0,72. Chi phí hoặc chất lượng hybrid cần dữ liệu riêng nên báo cáo ghi số mẫu hybrid bằng 0.

Tệp mặc định gồm 13 câu do nhóm triển khai soạn để kiểm tra các mẫu đối lập và câu demo đã biết. Dùng nó để tìm lỗi hồi quy. Bộ này chưa có hai người gán nhãn độc lập. Khi có tập đã duyệt, truyền `--cases` trỏ đến tệp có `kind` là `human_reviewed`. Mỗi ca có cùng trường `id`, `text`, `expected`, thêm hai nhãn gốc trong `independent_reviews` và tên người tổng hợp trong `adjudicated_by`. Chọn câu từ nguồn độc lập với dữ liệu train/hiệu chỉnh, loại các biến thể cùng ngữ cảnh trước khi đo. Mẫu đầu vào đi kèm là định dạng cho công cụ, không phải nhãn Gold.

## Phép chạy ngày 14/12/2026

| Chế độ | Khớp toàn bộ nhãn | Khen phim nhầm | Bỏ sót lỗi phát | Trung vị suy luận đã làm nóng |
| --- | ---: | ---: | ---: | ---: |
| Luật dự phòng | 3/13 | 2 | 1 | 0,64 ms |
| ViSoBERT v2 ep3, CPU | 10/13 | 0 | 1 | 329,68 ms |

Đây là kết quả trên 13 câu phát triển. Mẫu nhỏ và có kỳ vọng do đội soạn. Chưa dùng số liệu này để suy ra độ chính xác hoặc độ trễ khi triển khai.
