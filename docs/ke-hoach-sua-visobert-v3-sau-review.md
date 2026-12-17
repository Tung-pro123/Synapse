# Synapse V3 — Kế hoạch sửa sau review Sol 6.2

Tài liệu tiếp nối [kế hoạch V3](ke-hoach-synapse-visobert-v3-2026-12-17.md). Các mục dưới đây đang chờ triển khai. Bắt đầu từ R1. Mục tiêu đầu tiên là chứng minh một bình luận đã duyệt đi đúng phân vùng, giữ đúng nhãn và tạo đúng tín hiệu học cho ViSoBERT.

## Giao việc cho model tiếp theo

> Đọc quy ước và từng mục trong docs/ke-hoach-sua-visobert-v3-sau-review.md. Làm R1 đến R7 theo thứ tự. Chỉ mở source liên quan tới mục hiện tại. Viết test tái hiện lỗi, chạy và xác nhận nguyên nhân, sửa tối thiểu, chạy nghiệm thu rồi cập nhật nhật ký cuối file. Giữ thay đổi local của người khác. Nếu thiếu dữ liệu hoặc quyền, ghi rõ và tiếp tục phần độc lập. Dùng dữ liệu giả lập, SQLite tạm và encoder giả. Không ghi DB đang dùng, gọi Gemini tính phí, train model thật hoặc thay model production. R8 cần người dùng cho phép train riêng. Báo cáo ngắn gọn từng mục kèm bằng chứng.

## Mốc đối chiếu

Kết quả tính lại từ dự đoán đã lưu tại `tmp/irony-v3/v2-test/` trên 2.000 câu tổng hợp chưa duyệt, gồm 1.000 cặp thuộc 20 họ câu.

| Chỉ số | V2 gốc | V2 sau hậu xử lý |
|---|---:|---:|
| Nhầm âm thành dương trên cùng khía cạnh, gồm cả playback | 576/1.000 | 497/1.000 |
| Trong đó có điểm dương ≥ 0,90 | 162 | 136 |
| Đúng cả hai phía của cặp | 39/1.000 | 34/1.000 |
| Chưa chắc chắn | 0 | 177 |

Cả 79 lỗi giảm đi đều chuyển sang chưa chắc chắn. Khi báo cáo cần đếm riêng sửa đúng, từ chối, sai mới và vẫn sai trên cùng ID. Đo thêm lỗi cộng nhầm lời khen phim trên dashboard, loại playback khỏi chỉ số khen phim. Không ngoại suy kết quả này cho khán giả thật.

## Quy ước kiểm thử

- Chạy từ gốc repo. Kiểm tra `git status --short -uall` trước mỗi mục. Giữ các file đang sửa và các file chưa được Git theo dõi. Không chạy script tạo lại dataset đè lên bản đã duyệt.
- Dùng `tmp/irony-v3/<run_id>/` riêng cho mỗi lần thử. Kiểm thử bằng thư mục tạm, chặn HTTP và mock teacher. Ghi lệnh, mã thoát, số test, hash dữ liệu, bằng chứng và giới hạn. Ghi rõ kết quả từ fixture.
- Cấu hình PowerShell và bộ test chung hiện có

```powershell
$env:PYTHONPATH = "tests;."
$env:PYTHONIOENCODING = "utf-8"
$env:HF_HUB_OFFLINE = "1"
$env:TRANSFORMERS_OFFLINE = "1"
$env:SYNAPSE_ABSA_TEACHER_ENABLED = "0"
$py = ".\.venv\Scripts\python.exe"
& $py -m unittest discover -s tests -p "test_irony*.py"
git diff --check
```

## R1 · P0 · Giữ nhãn và khóa nguồn dữ liệu

**Đọc** `scripts/review_irony_dataset.py`, `scripts/plan_irony_experiment.py`, `services/streaming/sentiment_corpus.py` và phần gộp bản ghi trong `sentiment_split.py`.

1. Tạo fixture gồm hai người duyệt độc lập, mẫu tổng hợp chưa duyệt, mẫu ABSA cũ thiếu trường mỉa mai và hai bản sửa cùng bình luận. Thử nạp cùng mẫu qua authored, extra_authored và extra_active. Tái hiện mất trường và đường nhận Gold sai.
2. Thống nhất quy tắc chuyển đổi cho dữ liệu irony. Bảo toàn ID, nguồn gốc ban đầu, phiên bản nội dung, split, family, pair_id, reviewed, label_origin, ironic, annotation và trọng số. Tách nguồn tổng hợp/thật khỏi trạng thái duyệt. Duyệt một câu tổng hợp vẫn giữ nguồn tổng hợp.
3. Chặn nạp nhầm file phân vùng qua các đường nhập chung. Tạo đường nhập tôn trọng split đã khóa. Với mẫu tổng hợp chưa duyệt, mặc định loại khỏi train. Chỉ nhận nhãn yếu khi bật rõ trong thí nghiệm, giới hạn trọng số theo dry-run. Yêu cầu nguồn hợp lệ trước khi nhận Gold. Giữ tương thích dữ liệu cũ qua test hồi quy.
4. Khi gộp Silver thành Gold, cập nhật nhãn, bằng chứng và revision cùng nhau. Nếu bản mới đổi nội dung thì yêu cầu duyệt lại. Kiểm tra giao nhau theo ID, family, nội dung chuẩn hóa và hội thoại trước khi xuất.

**Đạt khi** test đi qua hàm prepare và bước chia tập thực tế. Mẫu chưa duyệt không thể trở thành Gold bằng cách đổi đường nhập. Mọi ID dev/test được loại khỏi train. Báo cáo số dòng nhận, loại, lý do và trọng số theo nguồn. Chạy thêm `tests.test_sentiment_split` và `tests.test_irony_audit`.

## R2 · P0 · Nối cấu hình V3 từ lệnh chạy đến checkpoint

**Đọc** `services/streaming/sentiment_absa.py`, `sentiment_retrain.py` và hai loader trong `sentiment_runtime.py`, `sentiment_router.py`.

1. Dùng spy ghi đối số tại train_and_evaluate và train_fn giả. Tái hiện mất irony_loss_weight từ CLI và luồng retrain. Dùng thư mục tạm, khóa mọi thao tác activate, reload và gọi mạng.
2. Truyền cùng cấu hình qua CLI, retrain và dry-run. Mặc định V2 cho lời gọi cũ. Với V3 yêu cầu hệ số hữu hạn dương, có nhãn bool hợp lệ và xác định cách khởi tạo từ V2 hoặc V3. Báo lỗi rõ nếu checkpoint được chỉ định bị thiếu hoặc không tương thích.
3. Lưu phiên bản kiến trúc, hệ số loss, seed, backbone, hash dữ liệu và cấu hình tokenizer. Kiểm tra nạp lại bằng cả hai loader với encoder giả. Khi nâng từ V2 chỉ được thiếu trọng số đầu mới. Từ chối phiên bản lạ.

**Đạt khi** test từ CLI đến hàm train giả thấy đúng hệ số. Kiểm tra V2 → V2, V2 → V3, V3 → V3, checkpoint lỗi và cấu hình tắt. Chạy `tests.test_irony_head`, `tests.test_sentiment_absa` và các test retrain dùng fixture.

## R3 · P0 · Làm cho báo cáo đánh giá dùng được ở cổng phát hành

**Đọc** `scripts/evaluate_irony.py`, `scripts/compare_irony.py`, `scripts/review_irony_dataset.py` và evaluate_promotion_gate.

1. Tạo test đi xuyên từ file dự đoán và manifest đến quyết định. Tái hiện báo cáo luôn ghi synthetic_unreviewed. Kiểm tra dữ liệu tổng hợp đã duyệt, dữ liệu thật chưa duyệt, tập thật độc lập đã duyệt và tập pha trộn.
2. Xác định nguồn từ manifest đã kiểm chứng bằng hash nội dung, ID, phân vùng, lịch sử sử dụng và nhãn. Cờ CLI hoặc reviewed=True riêng lẻ không đủ để chứng nhận độc lập. Với dữ liệu thật thiếu pair_id, vẫn tính chỉ số theo câu và ghi N/A cho chỉ số cặp.
3. Ràng buộc báo cáo cũ và mới với đúng hai checkpoint, cùng dữ liệu và phương pháp đánh giá. Chặn báo cáo khác hash, thiếu chỉ số, toàn từ chối, sai số lượng, thiếu bằng chứng giới hạn vận hành. Giữ bốn điều kiện phát hành cũ. Xuất lý do cụ thể trong decision.json và comparison.md.

**Đạt khi** fixture độc lập hợp lệ có thể đi hết cổng, các ca sai bị chặn đúng lý do. Kết quả fixture chỉ kiểm tra logic. Chạy `tests.test_irony_eval`, `tests.test_irony_gate`, `tests.test_absa_promotion_gate`.

## R4 · P1 · Xử lý nhãn chưa rõ và trọng số loss

**Đọc** select_train, masked_irony_loss, train_and_evaluate, dataset và collate. Phụ thuộc R1 và R2.

- Tái hiện lỗi hai người cùng chọn ironic=null khiến select_train từ chối cả lô. Giữ mẫu có nhãn ABSA hữu ích và mask riêng đầu mỉa mai. False là nhãn hợp lệ. Từ chối chuỗi "false". Nếu toàn lô thiếu nhãn bool thì báo số mẫu có thể dùng trước khi cho phép chạy V3.
- Truyền sample_w vào loss mỉa mai. Dùng một batch giả có trọng số 1 và 0,25, so loss và gradient với phép tính tay. Kiểm tra batch chỉ null cho loss hữu hạn bằng 0. Đảm bảo dry-run và dataset dùng cùng chính sách trọng số, kể cả mức sàn hiện hữu.
- Cập nhật test đang mong đợi lỗi với null, chia riêng kiểm tra nguồn sai và nhãn thiếu. Chạy `tests.test_irony_experiments`, `tests.test_irony_review`, `tests.test_irony_head`.

## R5 · P1 · Kiểm thử xuyên suốt trước khi train

**Tạo** `tests/test_irony_pipeline.py`. Dùng hai bản duyệt giả gồm đồng thuận, bất đồng, null, emoji, một câu khen phim kèm chê app và một câu hỏi. Kiểm tra bất đồng vẫn nằm trong hàng chờ. So nhãn, bằng chứng, ID và trọng số sau mỗi bước.

Luồng cần chạy qua gồm duyệt → hợp nhất → chuẩn bị corpus → chia tập → dry-run → collate → forward và backward trên encoder giả → lưu và nạp lại checkpoint giả → đánh giá → kiểm tra cổng phát hành. Dùng các điểm vào của dự án. Chạy thêm ca retry, sửa nội dung và thiếu nhãn. Kiểm thử cả trường hợp có 0 mẫu đủ điều kiện, như dry-run hiện tại.

**Đạt khi** fixture hợp lệ đi hết luồng, mỗi lỗi chủ đích bị bắt ở đúng bước, không có side effect ngoài thư mục tạm. Lưu báo cáo hành trình mẫu, lệnh chạy và bảng số lượng theo nguồn.

## R6 · P1 · Nối Random Audit và Router trong môi trường thử

**Đọc** `scripts/sample_irony_audit.py`, `scripts/shadow_irony_router.py`, `services/streaming/real_comments.py`, điểm ra quyết định trong runtime, worker và API duyệt hiện có.

- Tích hợp lấy mẫu sau khi worker lưu kết quả, mặc định tắt. Dùng ID và revision để chống lặp, so revision hiện hành khi duyệt. Thử 0%, 100%, mất kết nối, retry và bản sửa ngoài mẫu. Chỉ quản trị viên có quyền duyệt. Kiểm tra bằng API với SQLite tạm.
- Đưa irony_probability vào chính sách định tuyến tùy chọn. Đo cùng một tập qua chính sách hiện hành, selective và selective kèm mỉa mai. Dùng chung hàm quyết định khi mô phỏng và chạy worker. V2 thiếu điểm vẫn hoạt động. Giữ mô phỏng tách khỏi phản hồi thật.
- Test budget, cache, teacher tắt, timeout, thiếu snapshot và sửa nội dung. Đo số ca đề nghị chuyển, số lần gọi mô phỏng, tỷ lệ từ chối và lỗi bị cộng nhầm trên dashboard. Kiểm tra tắt tính năng và nạp lại V2 bằng manifest tạm.

**Đạt khi** bình luận được lưu trước khi xử lý nền, xuất hiện đúng một lần trong hàng duyệt khi được chọn và không cộng lời khen cho ca chưa chắc chắn. Chạy thêm `tests.test_irony_shadow`, `tests.test_irony_audit_sample`, `tests.test_absa_teacher_cache` và test worker liên quan.

## R7 · Dữ liệu và quyết định sẵn sàng

Có thể chuẩn bị song song từ R1. Dùng lô 200 câu tại `tmp/irony-v3/review-v1/`. Kiểm tra thiên lệch do blind_queue luôn chọn cặp đầu mỗi họ. Lấy mẫu biến thể theo seed, lưu phiên bản riêng và giữ các bản duyệt cũ. Đo tỷ lệ đồng thuận, bất đồng, bỏ trống và chất lượng từng chủ đề. Hai người duyệt độc lập giữ quyền quyết định nhãn.

Ưu tiên câu chê thật, mỉa mai mang nghĩa khen, câu hỏi, tiếng lóng, phủ định, nhiều khía cạnh và ví dụ cần bình luận cha. Thu thập mẫu thật được phép dùng, ẩn danh, kiểm tra trùng với lịch sử V2 và giữ riêng mẫu đánh giá đại diện. Mốc 300 câu thật trong kế hoạch trước là mục tiêu ban đầu. Báo số thật có, số âm, số họ độc lập và giới hạn thống kê.

**Đạt khi** bảng kiểm ghi rõ số mẫu usable theo từng đầu, checksum, ngân sách dự kiến, độ phủ mục tiêu và các nguồn còn thiếu. Nếu thiếu người duyệt, xuất hàng chờ, ghi trạng thái chờ. Chạy lại bộ test chung trước khi báo cáo.

## R8 · Thí nghiệm sau khi được phép

Sau khi người dùng cho phép huấn luyện, so A là V2 hiện có, B là V2 tinh chỉnh và C là V3 thêm đầu mỉa mai. B và C dùng cùng dữ liệu, seed, khởi tạo và ngân sách bước. Chọn ngưỡng trên dev. Tập tổng hợp đã xem dùng làm hồi quy. Chốt điều kiện đạt và khóa tập thật độc lập trước lần đo cuối.

Xuất ma trận chuyển đổi theo ID, tỷ lệ chê thành khen tại cùng độ phủ, F1 mỉa mai, chất lượng ABSA cũ, khoảng tin cậy theo hội thoại, độ trễ và chi phí. Chỉ đề xuất phát hành khi vượt cổng R3. Việc thay model production cần người dùng cho phép riêng.

## Nhật ký thực hiện

| Mục | Trạng thái | Test lỗi trước sửa | Lệnh nghiệm thu và kết quả | Tệp bằng chứng và việc còn thiếu |
|---|---|---|---|---|
| R1–R8 | Chờ triển khai | — | — | Bắt đầu R1 |
| R1 | Đạt fixture | extra_active và extra_authored nhận nhầm, prepare thiếu đường phân vùng | unittest tests.test_irony_pipeline tests.test_sentiment_split tests.test_irony_audit đạt 8 test | Bảo toàn phân vùng, nguồn và nhãn trong đường nhập riêng |
| R2 | CLI và loader qua test | CLI từ chối --irony-loss-weight | unittest tests.test_irony_cli tests.test_irony_head tests.test_sentiment_absa | Checkpoint cấu hình mới chỉ kiểm thử với encoder giả |
| R3 | Đạt 6 test đánh giá và cổng | Thiếu chứng nhận nguồn độc lập | unittest tests.test_irony_eval tests.test_irony_gate tests.test_absa_promotion_gate | Manifest kiểm tra hash, nguồn duyệt và lịch sử. Chưa có tập thật |
| R4 | Đạt | Nhãn null làm hỏng cả lô | unittest tests.test_irony_experiments tests.test_irony_review tests.test_irony_head | Mẫu null vẫn vào ABSA, gradient đầu mỉa mai dùng trọng số |
| R5 | 9 test đạt | Duyệt bình luận không có khía cạnh đích bị KeyError | unittest tests.test_irony_pipeline tests.test_irony_review tests.test_irony_eval | Kiểm tra từ review đến collate và score, encoder giả được kiểm tra ở R2/R4 |
| R6 | 6 test qua SQLite tạm và mô phỏng | Bình luận bản sửa không xuất hiện khi lấy mẫu 100% | unittest tests.test_irony_shadow tests.test_irony_audit_sample tests.test_absa_teacher_cache và test API revision | Audit nằm cùng snapshot, router dùng chung điều kiện xác suất, hai tùy chọn mặc định tắt |
| R7 | Lô duyệt sẵn sàng. R8 đang chờ | blind_queue chưa nhận seed | 22 test irony và 15 test split/promotion/retrain đạt. Kiểm lại 4 test CLI/dry-run sau khi thêm cấu hình. git diff --check đạt | tmp/irony-v3/review-r7-seed42 có 200 câu. tmp/irony-v3/readiness-r7/dry_run.json có 0 nhãn train đủ điều kiện. Chưa có tập thật độc lập đã duyệt và chờ người dùng cho phép train |
