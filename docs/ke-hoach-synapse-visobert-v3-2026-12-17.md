# Bàn giao Synapse V3 — phát hiện mỉa mai trong bình luận phim

Ngày 17/12/2026 · Mốc local main e3716de và các thay đổi chưa commit. Đây là kế hoạch kỹ thuật. Chưa có V3 được huấn luyện, kết quả so sánh hay quyết định đưa V3 lên hệ thống.

## Lệnh giao việc cho model tiếp theo

> Đọc phần quy ước và đúng mục đang làm của docs/ke-hoach-synapse-visobert-v3-2026-12-17.md. Bắt đầu V3.2a. Kiểm tra git status và các tệp đầu vào ở local. Đọc đúng source liên quan, viết test tái hiện lỗi hoặc hợp đồng mong muốn trước, chạy để thấy lý do thất bại, sửa tối thiểu rồi chạy nghiệm thu. Giữ nguyên thay đổi có sẵn. Không ghi DB đang dùng, không gọi dịch vụ ngoài, không train thật, không kích hoạt model hoặc push nếu chưa được chủ dự án giao riêng. Tự tiếp tục các việc offline độc lập nếu bị thiếu dữ liệu. Cuối mỗi mục cập nhật nhật ký ở cuối file, ghi lệnh, số liệu thực đo, tệp kết quả và bước kế tiếp. Không đánh dấu hoàn thành cho bước chỉ chạy bằng mock.

## Mục tiêu và quyết định

Giảm số lời chê bị cộng thành lời khen, nhất là khi ViSoBERT tự tin cao. Giữ được lời khen thật, câu hỏi và lỗi ứng dụng. Đo cả lượng bình luận phải chuyển cho người duyệt hoặc LLM. Không tối ưu bằng cách đẩy tất cả sang trạng thái chưa chắc chắn.

- **ViSoBERT ABSA** là model local cần tinh chỉnh. Đã có 7 khía cạnh, ý định và độ bất định. V3 thử thêm một đầu nhị phân dự đoán lối nói mỉa mai ở cấp bình luận. Cảm xúc vẫn thuộc từng khía cạnh. Không tự đảo cực tính khi có mỉa mai.
- **Router** chọn ca cần đánh giá lại. So sánh chính sách đơn giản trước khi quyết định có cần huấn luyện lại RouteLLM. **Gemini** chỉ là nguồn đánh giá bổ sung nếu được bật. Không xem bất đồng là bằng chứng model sai.
- **Mốc bàn giao** V3.1 đã tạo dữ liệu tổng hợp và test cấu trúc. V3.2 đến V3.7 dưới đây là việc tiếp theo. Ưu tiên V3.2a → V3.2b → V3.3 → V3.4. Có thể làm V3.7a sớm để lấy mẫu duyệt. V3.5 chạy thật phụ thuộc phê duyệt. V3.6 cần cả checkpoint và dữ liệu độc lập. V3.7b triển khai thử offline trước khi bật thật.

## Quy ước làm việc

1. Tại thư mục gốc, kiểm tra git status --short -uall. Dataset, script và test V3.1 hiện chưa được Git theo dõi ở mốc bàn giao. Nếu dùng clone khác, kiểm tra đủ các tệp trước. Không reset, không ghi đè file duyệt, không stage toàn repo. Đặc biệt giữ sửa đổi local trong sentiment_runtime.py và tests/test_sentiment_e2e.py.
2. Dùng thư mục riêng tmp/irony-v3/<run_id>/ cho báo cáo, dự đoán, checkpoint, manifest và SQLite tạm. Test dùng TemporaryDirectory. Không tự chạy cron, run_retrain_pipeline hay reload vì có thể đổi trạng thái đang dùng. Dùng checkpoint local chỉ đọc. Không tải model tự động.
3. PowerShell khởi tạo môi trường kiểm thử. Đặt mock chặn query_teacher_llm và HTTP trong test. Biến môi trường riêng lẻ không bảo đảm mọi đường gọi đều bị chặn.

```powershell
$env:PYTHONPATH = "tests;."
$env:PYTHONIOENCODING = "utf-8"
$env:HF_HUB_OFFLINE = "1"
$env:TRANSFORMERS_OFFLINE = "1"
$env:SYNAPSE_ABSA_TEACHER_ENABLED = "0"
$py = ".\.venv\Scripts\python.exe"
& $py -m unittest tests.test_irony_dataset
```

4. Sau mỗi mục chạy test mới, test cũ liên quan và git diff --check trên các tệp đã chạm. Tên script và test ghi **mới** là đề xuất cần tạo. Dùng cùng seed, phiên bản, hash dữ liệu, cấu hình và phần cứng khi so sánh. Tách rõ kết quả fixture, tổng hợp chưa duyệt, tổng hợp đã duyệt và dữ liệu thật.

## V3.2a — Khóa dữ liệu và ngăn rò rỉ

**Đọc** data/sentiment/irony_v1/README.md, scripts/build_irony_dataset.py, tests/test_irony_dataset.py, hàm canonical trong sentiment_pilot.py, prepare trong sentiment_corpus.py và row_sample_weight trong sentiment_absa.py. Các module Python này nằm trong services/streaming/.

- Viết test **trên file đã lưu** vì test hiện tại chỉ gọi generate(). Thử sửa một offset, thiếu một phía đối chứng, trùng ID, chuyển một family qua tập khác, thay reviewed thành chuỗi "false". Mỗi lỗi phải bị từ chối kèm ID và lý do.
- Tạo scripts/audit_irony_dataset.py **mới**, chỉ đọc. Đối chiếu file với generator theo ID. Kiểm tra canonical, cue có trong text, target khớp opinion, pair_id có hai phía, mỗi family nằm đúng một split. So trùng sau chuẩn hóa Unicode, chữ hoa, khoảng trắng, dấu câu. Báo cáo gần trùng bằng n-gram với ngưỡng ghi rõ và kiểm tra thủ công các cặp nghi ngờ. Không xóa tự động.
- Ghi dataset_manifest.json, audit.json và suspects.csv. Ghi SHA-256 từng file, số dòng, chủ đề, nhãn, family, pair, tỷ lệ reviewed và nguồn đã so trùng. Không so được với tập cũ thì đánh dấu chưa kiểm tra.
- Chặn nạp trực tiếp cả ba file bằng extra-authored. prepare có thể bỏ các trường riêng rồi chia lại tập. synthetic_irony_v1 chưa tự là silver, trọng số mặc định có thể thành 1.0. Mặc định loại mẫu chưa duyệt khỏi luồng train chuẩn. Nếu làm thí nghiệm nhãn yếu phải bật riêng, giới hạn tỷ trọng và ghi cấu hình.

**Đạt khi** 7.000/1.000/2.000 dòng, 70/10/20 family, tổng 5.000 cặp, không có trùng ID hay family xuyên tập, toàn bộ lỗi giả lập bị bắt. Không tính preview.csv là nguồn thứ tư. Không đưa ID, family, cue, ironic, target hoặc nhãn vào văn bản model.

## V3.2b — Chuẩn hóa nhãn và tạo tập độc lập

**Đọc** sentiment_pilot.py, scripts/review-sentiment.html và phần xuất mẫu trong real_comments.py. Tái sử dụng công cụ duyệt nếu phù hợp.

1. Thêm hướng dẫn duyệt và tệp kết quả riêng. Người duyệt đọc text và ngữ cảnh hợp lệ trước khi thấy dự đoán. Ghi mã người duyệt, phiên bản, lý do, ý định, aspect, sentiment, bằng chứng và ironic thuộc true/false/null. Null là chưa đủ ngữ cảnh. Tách cờ không chắc về mỉa mai khỏi status ABSA. Không tự ký tên người thật, không đổi reviewed bằng dự đoán model.
2. Đợt thử đề xuất gồm 200 câu tổng hợp, một cặp mỗi family. Giữ phân vùng gốc, không dùng câu test đã xem để chỉnh ngưỡng. Nếu muốn giữ test kín, giao phần test cho người đánh giá riêng. Kiểm tra câu gượng, emoji làm đổi nghĩa, nói giảm vẫn là chê, phê bình app không đồng nghĩa chê phim. Duyệt một cặp không xác nhận cả 100 biến thể.
3. Với dữ liệu thật được phép dùng, ẩn danh trước khi xuất, tránh log nguyên văn công khai. Tách mẫu ngẫu nhiên đại diện khỏi mẫu chuyên tìm lỗi. Đề xuất bắt đầu 300 câu thật, ghi rõ số thực có. Tách theo luồng hội thoại, nội dung gần trùng và thời gian. Không để bản chỉnh sửa cùng bình luận hoặc câu đã dùng train/tune vào test. Nếu không kiểm chứng được lịch sử train V2 thì ghi giới hạn đó.
4. Hai người duyệt độc lập cho tập đánh giá nếu có thể. Báo tỷ lệ đồng thuận, số ca bất đồng và kết quả phân xử. Không có người duyệt thì chỉ xuất hàng đợi, tiếp tục test kỹ thuật. Không tạo gold giả. Khóa danh sách ID và hash trước khi so sánh.

**Test và nghiệm thu** round-trip JSON tiếng Việt có emoji, null khác false, xung đột hai người duyệt không tự vào gold, số dòng không mất, không lẫn sample kiểm tra vào train. Xuất review_queue.jsonl, reviewed.jsonl và split_manifest.json khi có dữ liệu tương ứng.

## V3.3 — Đo V2 trước khi sửa kiến trúc

**Đọc** sentiment_absa.py ở predict_records, score_predictions, count_high_confidence_praise_errors và sentiment_runtime.py ở analyze_comment_absa, _materialize_local_output. Xem tests/test_sentiment_e2e.py phần conflicting_clauses.

- Viết scripts/evaluate_irony.py **mới**. Chạy fixture nhỏ trước. Đo riêng V2 đầu ra model và V2 runtime có xử lý xung đột từng vế, allow_llm=False. Xác minh đúng model_version và hash checkpoint, không chấp nhận fallback luật làm baseline. V2 chưa có đầu mỉa mai nên chỉ số mỉa mai ghi N/A.
- Dùng dev để phân tích lỗi. Chạy test khóa sau khi cố định cấu hình. Câu “Phim này tôi xem hay nha có thể ngủ hết phim” đã được dùng sửa runtime nên là ca hồi quy đã biết. Không coi đây là bằng chứng tổng quát hóa.
- Kiểm thử bộ đo bằng dự đoán giả có TP/FP/FN, một ca từ chối, thiếu ID, trùng ID và nhóm không có mẫu dương. Báo thiếu dữ liệu thay vì tự điền 0 hoặc 100%. Đếm theo đúng aspect. Câu “Phim hay nhưng app đứng hình” phải giữ cả hai ý.
- Xuất predictions.jsonl, metrics.json, errors.csv và report.md theo phiên bản. Báo riêng từng nguồn, chủ đề và số family. Khi thiếu checkpoint, ghi BLOCKED cho phép đo thật, vẫn bàn giao test bộ đo.

**Các chỉ số dùng chung cho V3.3 và V3.6**

| Chỉ số | Cách tính |
|---|---|
| Chê bị tính thành khen | Số ca nhãn đích âm nhưng dự đoán dương cùng khía cạnh / tất cả ca âm. Báo riêng phần có điểm dương ≥ 0,90 và số đếm |
| Đếm nhầm trên dashboard | So has_film_praise với nhãn khen phim tổng hợp từ các khía cạnh phim, tách playback và báo lỗi đếm trên câu hỏi |
| Đúng cả cặp | Cặp có cả hai phía đúng cảm xúc đích / tổng cặp đầy đủ. Từ chối không tính đúng |
| Độ phủ và sai số | Tỷ lệ tự gán nhãn trên tổng, tỷ lệ sai trong phần tự gán, tỷ lệ uncertain, chuyển LLM và số lần gọi thực tế |
| Chất lượng cũ | Film6 macro-F1, praise F1, playback negative F1, ý định, contrast và hồi quy trên cùng dữ liệu cũ |
| Mỉa mai V3 | Precision, recall, F1, ma trận nhầm lẫn trên nhãn đã xác nhận, bỏ null và báo số bỏ |
| Vận hành | p50/p95 sau khởi động, thông lượng, thiết bị, batch size, số mẫu. Phân biệt chạy model với thời gian chờ hàng đợi |

## V3.4 — Thêm đầu mỉa mai tùy chọn, giữ V2 hoạt động

**Đọc** sentiment_absa.py ở encode_record_targets, dataset, collate, forward, loss, collect_raw_logits, decode và train_and_evaluate. Kiểm tra loader trong sentiment_router.py và sentiment_runtime.py.

1. Test trước với encoder giả. Checkpoint V2 phải tải và cho cùng dự đoán. Trường bị thiếu hoặc null không được học thành false. Batch không có nhãn mỉa mai phải có loss hữu hạn. Một câu khen mỉa mai không tự động thành chê.
2. Thêm cấu hình kiến trúc có phiên bản, mặc định V2. V3 dùng chung encoder, thêm linear head một logit từ biểu diễn toàn câu. Dùng BCEWithLogitsLoss có mask và hệ số riêng. Giữ các loss cũ. Tách đường trả kết quả mở rộng để không phá caller đang unpack bốn giá trị.
3. Khi khởi tạo V3 từ V2 chỉ cho phép thiếu trọng số đầu mới. Sai cấu trúc khác phải báo lỗi. Lưu schema, cấu hình, tokenizer, seed và hash. Chỉ trả irony_probability khi có đầu đã huấn luyện hợp lệ. Không dùng điểm ngẫu nhiên trong runtime.
4. Dùng fixture offline kiểm tra lưu/nạp, mask, kích thước batch, backward với mạng giả, logit và tương thích V2. Chạy tests.test_sentiment_absa và các test runtime liên quan. Chưa sửa dashboard, chưa bật router mới.

**Đạt khi** V2 đọc được như trước, fixture V3 đi hết đường dữ liệu, không gọi mạng, không huấn luyện checkpoint thật.

## V3.5 — Thiết kế và chạy thí nghiệm có kiểm soát

**Phần làm ngay** tạo dry-run lập danh sách train theo ID, tỷ lệ nguồn, trọng số, seed và đường dẫn output mới. Test lỗi đọc nhầm dev/test, tệp đã đổi hash, mất nhãn ironic, mẫu chưa duyệt có trọng số như gold và output đè checkpoint. Không dùng dry-run có tác dụng phụ lên DB.

**Chỉ chạy thật khi chủ dự án cho phép train và đã có tập phù hợp.** Không tự gộp 10.000 câu. Giữ dữ liệu ABSA cũ để tránh mất khả năng nhận diện phim, câu hỏi, lỗi app. Giới hạn đóng góp của 100 biến thể trong một họ bằng lấy mẫu theo family. So sánh với cùng ngân sách bước train, seed và cấu hình encoder.

| Mốc | Mục đích |
|---|---|
| A | V2 hiện hành, không train |
| B | Kiến trúc V2 tinh chỉnh thêm với dữ liệu đã chọn, không đầu mỉa mai |
| C | Cùng dữ liệu và lịch train như B, bật đầu mỉa mai |

So B với A để đánh giá gói tinh chỉnh, C với B để tách lợi ích của đầu mới. Chọn trọng số loss, checkpoint và ngưỡng trên dev. Không chỉnh bằng test. Lưu config, hashes, learning curves, model card, chi phí thời gian và đường dẫn ứng viên riêng. Không tự activate.

## V3.6 — So sánh và quyết định giữ hay thay

**Đọc** evaluate_checkpoint, evaluate_escalated_regression_set, evaluate_promotion_gate trong sentiment_retrain.py và tests/test_absa_promotion_gate.py.

- Trên cùng ID, hash và phương pháp, chạy A/B/C với cùng chính sách runtime. So thêm đầu ra model thuần để thấy hiệu quả luật. Báo theo nguồn, nhóm lỗi và từng cặp. Ước lượng khoảng tin cậy theo family hoặc cuộc hội thoại, tránh coi các biến thể là độc lập.
- Giữ bốn điều kiện hiện có. Film6 macro-F1 giảm tối đa 0,005 theo mặc định, praise F1 và playback negative F1 không giảm, số nhóm contrast đúng không giảm, exact match của gold hồi quy không giảm và tỷ lệ escalation không tăng.
- Điều kiện bổ sung đề xuất trước khi mở test là giảm lỗi chê thành khen trên dữ liệu thật độc lập ở độ phủ không thấp hơn baseline, đồng thời báo độ trễ và ngân sách đã chốt. Nếu không đủ ca âm, thiếu gold, thiếu nguồn đối chứng hoặc chưa có giới hạn vận hành thì ghi chưa đủ bằng chứng và giữ V2. Chỉ cải thiện trên bộ sinh không đủ để phát hành.
- Test từ chối báo cáo khác hash, thiếu metric, dự đoán toàn uncertain và trường hợp V3 kém hơn. Xuất comparison.md và decision.json. Kết quả đạt chỉ là đề nghị phát hành.

## V3.7a — Kiểm tra ngẫu nhiên và học từ lỗi

Có thể thực hiện song song về mặt tiến độ với V3.2b. Đọc real_comments.py, luồng active learning trong dashboard_api.py, tests/test_active_learning_retrain.py và tests/test_absa_teacher_cache.py. Kiểm tra phần đã có trước khi viết thêm.

- Xây bộ lấy mẫu ngoại tuyến trên fixture trước. Chọn ngẫu nhiên có thể lặp bằng hash của seed, nguồn, ID bình luận và revision. Tỷ lệ thử 1% là cấu hình đề xuất, mặc định tắt. Không chỉ lấy ca bất đồng. Lưu xác suất chọn, lý do, phiên bản và revision để kiểm toán. Tách mẫu đại diện và mẫu nghi ngờ khi báo cáo.
- Không chặn gửi bình luận. Không tự gọi LLM cho mẫu audit. Đưa vào hàng đợi người duyệt, tránh trùng khi retry. Không cho bản sửa cũ ghi đè revision mới. Chỉ nhãn được xác nhận mới vào gold. Giữ phần đánh giá độc lập ngoài vòng retrain.
- Test 0%, 100%, tính lặp lại sau restart, retry, sửa nội dung, chặn rò rỉ thông tin cá nhân và phân quyền trên SQLite tạm. Đo trên fixture, không thay DB thật.

## V3.7b — Router, chạy thử và quay lui

1. So offline chính sách hiện tại, selective threshold và selective kết hợp điểm mỉa mai cùng tín hiệu xung đột. Chỉ thử RouteLLM mới nếu có đủ kết quả đối chiếu local, teacher và nhãn người duyệt. Không dùng nhãn mỉa mai làm nhãn bắt buộc gọi LLM.
2. Chọn ngưỡng trên dev theo số lỗi sửa được tại cùng ngân sách. Dùng snapshot teacher hợp lệ có sẵn hoặc mock cho test. Không suy ra hiệu quả Gemini từ mock. Không có snapshot thì chỉ báo tỷ lệ dự kiến chuyển đi. Khi tắt LLM, timeout hoặc vượt ngân sách, trả uncertain cho ca rủi ro theo chính sách đã kiểm thử.
3. Test off, cache, lỗi teacher, middleware retry, ràng buộc ngân sách, V2 thiếu điểm mỉa mai, dashboard không cộng khen khi uncertain. Chạy shadow trên dữ liệu ngoại tuyến, ghi kết quả riêng, không đẩy kết quả thử lên giao diện thật.
4. Trước khi phát hành cần phê duyệt riêng, lưu manifest V2 và router tương ứng, thử quay lui trên thư mục tạm và xác minh bằng hash cùng dự đoán mẫu. Thiếu điều kiện thì giữ nguyên phiên bản chạy.

## Nhật ký bàn giao

| Mục | Trạng thái | Bằng chứng | Tiếp theo |
|---|---|---|---|
| V3.1 | Có dữ liệu local, chưa duyệt | tests.test_irony_dataset chạy đạt 1 test generator ngày 17/12/2026 | V3.2a kiểm tra file lưu thực tế |

| V3.2a | Đạt kiểm tra offline | python -m unittest tests.test_irony_audit tests.test_irony_dataset đạt 3 test. Báo cáo tmp/irony-v3/dataset-v1 có 10.000 dòng, 5.000 cặp, 0 trùng với hai bộ authored và 0 cặp cue qua ngưỡng trigram 0,8 | Xuất lô duyệt V3.2b |
| V3.2b | Lô duyệt sẵn sàng, thiếu nhãn người duyệt và dữ liệu thật độc lập | 7 test review/pilot đạt. 200 câu ẩn nhãn tại tmp/irony-v3/review-v1, có manifest và công cụ hợp nhất hai bản duyệt | Đo baseline V3.3 |
| V3.4 | Qua kiểm thử với encoder giả | tests.test_irony_head và tests.test_sentiment_absa đạt 5 test. Đầu tùy chọn, mask nhãn chưa biết, kiểm tra tương thích V2. Chưa có trọng số V3 thật | V3.5 lập dry-run |
| V3.3 | Đo xong dev tổng hợp | tmp/irony-v3/v2-dev/report.md. Checkpoint local V2, GPU, 1.000 câu. Model chê thành khen 240/500, runtime 187/500. Cặp đúng 65/500 và 29/500. Runtime tự gán 874/1.000. Unit test bộ đo đạt | Giữ test khóa cho phép so sánh cố định |
| V3.5 | Dry-run đạt. Fine-tune B/C chờ phê duyệt và nhãn | tests.test_irony_experiments đạt. tmp/irony-v3/dry-run-v1/dry_run.json khóa SHA-256, chọn 0 mẫu vì dữ liệu hiện có chưa duyệt và nhãn yếu mặc định tắt | Chuẩn bị cổng V3.6 |
| V3.6 | Cổng đối chiếu qua test. So sánh A/B/C chưa đủ đầu vào | tests.test_irony_gate và tests.test_absa_promotion_gate đạt 3 test. Cần checkpoint B/C, gold độc lập và giới hạn vận hành | V3.7a lấy mẫu độc lập |
| V3.7a | Mẫu offline qua test SQLite tạm | tests.test_irony_audit_sample và tests.test_active_learning_retrain đạt 11 test. Queue lưu tham chiếu và revision, không lưu nội dung hoặc gọi teacher | Tích hợp giao diện audit riêng còn chờ |
| V3.3 bổ sung | Test tổng hợp 2.000 câu xong | tmp/irony-v3/v2-test/report.md. Model chê thành khen 576/1.000, runtime 497/1.000. Cặp đúng 39/1.000 và 34/1.000. Runtime tự gán 1.823/2.000. Test hồi quy bắt và sửa lỗi other đi cùng opinion. Kết quả chỉ áp dụng bộ tổng hợp | Đánh giá độc lập khi có nhãn |
| V3.7b | Mô phỏng offline xong trên V2 | tmp/irony-v3/v2-dev-final/shadow.json. Luồng local có 126 ca uncertain. Selective đề nghị chuyển 358/1.000 ca ở ngưỡng 0,65. Nhánh có mỉa mai cũng 358 vì V2 chưa có điểm mỉa mai. Không có teacher snapshot, số lần gọi thực tế bằng 0. 4 test shadow/cache đạt | Chờ checkpoint V3 để đo lợi ích, thiếu dữ liệu để diễn tập quay lui bằng checkpoint thật |

Chạy lại 12 test irony và git diff --check đều đạt ngày 17/12/2026. Nếu chuyển máy, chuyển cả các tệp V3.1 cùng tài liệu, không chuyển .env, DB người dùng hoặc khóa API.

### Duyệt lô đầu tiên

Mở scripts/review-sentiment.html và tải review_train.json hoặc review_dev.json từ tmp/irony-v3/review-v1. Giao review_test.json cho người đánh giá giữ tập test. Mỗi người tự điền ý định, khía cạnh, bằng chứng, mỉa mai và lý do. Chọn “Chưa đủ ngữ cảnh” khi không thể xác định mỉa mai. Tải bản duyệt riêng dưới hai tên người duyệt khác nhau. Lệnh dưới đây hợp nhất các ca đồng thuận. Ca bất đồng nằm trong conflicts.json để phân xử.

```powershell
& $py -m scripts.review_irony_dataset --output tmp/irony-v3/review-v1 --reviews review-a.json review-b.json
```
