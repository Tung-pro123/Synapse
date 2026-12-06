**S E A L H A C K A T H O N / S O C I A L R E S P O N D E R**

# HƯỚNG DẪN PHÁT TRIỂN SẢN PHẨM

Ba module chức năng • Định hướng chung dành cho sinh viên

**Phạm vi:** áp dụng linh hoạt theo bài toán được giao; ưu tiên chức năng chạy được, kết quả có căn cứ và khả năng kiểm chứng.

**MODULE 01 | Dashboard, Visualization & Reporting**

_Quản lý và trực quan hóa thông tin theo thời gian thực._

- **Overview & Social Analytics:** Tổng số bình luận, phân bố theo nhãn social, intent, sentiment (nếu có).
- **Response Analytics:** Thống kê câu trả lời, confidence, action và tỷ lệ cần hỗ trợ.
- **Visualization & Filtering:** Biểu đồ theo thời gian, phim, tập; tìm kiếm và lọc.
- **Reporting:** Xuất báo cáo CSV/Excel.

**MODULE 02 | Intelligent Q&A with Retrieval & Explainability**

_Trả lời người xem dựa trên nguồn chính thức và ngữ cảnh._

- **Context:** Chỉ cung cấp ngữ cảnh phù hợp với dữ liệu và câu hỏi.
- **Retrieval & Generation:** Tìm kiếm và trả lời chính xác dựa trên dữ liệu được cung cấp.
- **Explainability & Citation:** Có minh chứng, nguồn tham chiếu và giải thích được căn cứ của thông tin.
- **Guardrails & Handoff:** Hỏi lại hoặc chuyển hỗ trợ khi thiếu bằng chứng; cho phép người hỗ trợ cập nhật thông tin.

**MODULE 03 | Data Validation, AI Model Evaluation & Automated Testing**

_Đánh giá dữ liệu, độ chính xác mô hình và chất lượng hệ thống._

- **Data Validation:** Kiểm tra dữ liệu thiếu, trùng, định dạng, liên kết phim/tập và thời gian hiệu lực.
- **Evaluation:** Quản lý tập test độc lập; Precision@10, Recall@10, F1-Score.
- **Automated Testing:** Kiểm thử API, nguồn, facts, hội thoại, policy, fallback và hồi quy.
- **Evaluation Dashboard:** Chọn tập test/cấu hình model, chạy đánh giá, xem Pass/Fail, latency và so sánh baseline.

## GENERAL REQUIREMENTS & ACCEPTANCE CRITERIA

| **BẮT BUỘC**     | **End-to-end & dữ liệu:** Chạy xuyên suốt theo phạm vi được giao; dùng dữ liệu BTC hoặc dữ liệu mô phỏng có ghi rõ, không hard-code kết quả.                     |
| ---------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **BẮT BUỘC**     | **Automation Testing:** Chạy test trên API/pipeline thực tế với tập test độc lập, assertions, Expected/Actual và PASS/FAIL. Mentor có thể đổi input và chạy lại. |
| **BẮT BUỘC**     | **Traceability & Safety:** Truy vết input, nguồn và output; kiểm soát dữ liệu nhạy cảm, lỗi và fallback khi thiếu căn cứ.                                        |
| **ĐẦU RA**       | **Minh chứng đầu ra:** Ứng dụng chạy được, source code, README (lệnh chạy app/test), test data và Test Report.                                                   |
| **KHUYẾN KHÍCH** | Enterprise RAG có cập nhật tri thức; so sánh baseline trên cùng tập test; regression testing qua CI/CD.                                                          |