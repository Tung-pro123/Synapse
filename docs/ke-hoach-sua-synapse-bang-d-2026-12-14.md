# Synapse | Bàn giao sửa sản phẩm và chuẩn bị thi bảng D

Ngày 14/12/2026 · Mốc đối chiếu `a81f8e4` và các thay đổi local có sẵn. [Kịch bản trình diễn và tiêu chí chạy thử](demo-synapse-bang-d-2026-12-14.md).

**Giữ đề tài Synapse.** Mục tiêu là chứng minh một bình luận có thể khen phim, báo lỗi phát và hỏi lịch cùng lúc. Khán giả nhận câu trả lời có căn cứ. Người vận hành thấy từng ý, bằng chứng, số đếm và có thể sửa sai. Nếu đủ thời gian, gom nhiều phản ánh thành một cảnh báo để nhân viên xử lý.

## Giao cho model khác

Sao chép đoạn này, thay mã công việc ở dòng đầu. Dùng một cuộc trò chuyện cho mỗi việc nếu cần tiết kiệm ngữ cảnh.

```text
Làm S0 theo docs/ke-hoach-sua-synapse-bang-d-2026-12-14.md.
Chỉ đọc phần Bàn giao, quy ước, task được giao và các file cần thiết. Kiểm tra git status, git diff và HEAD trước khi sửa. Giữ nguyên thay đổi của người khác. Viết test tái hiện trước, ghi nhận đỏ, sửa, chạy lại và ghi nhận xanh. Với tính năng mới, viết test hành vi mong muốn trước.
Dùng DB tạm riêng cho từng lần chạy. Không dùng DB hiện hành, không gửi dữ liệu đi, không train, không gọi Gemini/API tính phí, không đổi model đang chạy. Chặn mạng ngoài trong test. Không đưa secrets, DB, checkpoint, file dữ liệu hay thay đổi có sẵn vào commit.
Chỉ hoàn thành task được giao. Báo lại file đã sửa, lệnh và kết quả test, điều chưa kiểm chứng, cách chạy demo và task kế tiếp. Chỉ commit/push khi người giao việc yêu cầu trong phiên triển khai.
```

## Bàn giao và bằng chứng

- [Review A–I](review-va-ke-hoach-sua-absa-2026-12-14.md) là ảnh chụp trước khi sửa. Đã có các commit B–I từ `cbd6bf8` đến `a81f8e4`, gồm cả migration A. Không giao lại nguyên danh sách đó. Giữ bảo vệ nhãn người duyệt, tách tập dữ liệu, giới hạn chi phí, điều kiện thay model và cơ chế phục hồi. Chưa có bằng chứng v3 tốt hơn v2.
- Lúc kiểm tra có diff local ở nhiều component, `tests/test_viewer_product_loops.py`, `docs/kich-ban-kiem-thu-e2e.md` và tài liệu khác. Đối chiếu trước khi chuyển máy. Không giả định clone mới có file trong `tmp/`, dữ liệu phim, tài khoản hoặc model.
- Đã chạy đạt hai test của `test_viewer_product_loops` và test `SentimentEndToEndTests.test_end_to_end_public_comments_idempotency_edits_privacy_and_offline_llm` với DB tạm, cô lập collector. Những test này tắt model ABSA thật. Chúng kiểm tra nghiệp vụ, không đo chất lượng model.
- Kiểm tra riêng qua FastAPI TestClient với ViSoBERT `visobert-absa-v2-ep3` trên CPU, không teacher, không collector. Lượt đầu dùng danh mục SQLite tối thiểu để gửi 9 tin vào FILM002, bộ trả lời đọc KB local. Fixture trong test viewer cũng gán FILM002 là series, trong khi danh mục local thật là movie. Dùng FILM001 cho ca hỏi tập. Các quan sát dưới đây là ví dụ riêng lẻ, không phải chỉ số chính xác.

| Ca | Hiện tượng quan sát | Tiêu chí sau sửa |
|---|---|---|
| Phim hay nhưng app cứ đứng hình | Có cả khen phim và lỗi phát, không trả lời công khai | Giữ hai nhãn, mỗi bộ đếm tăng 1, tổng chỉ tăng 1 |
| Phim này có hay không? | Không cộng lời khen. Hỏi ngay sau tin trên từng thấy 1 tích cực nhưng ABSA ghi 0 khen lúc đang xử lý | Không trình bày kết quả đang chờ như đã hoàn tất. Câu hỏi không tự làm tăng số lời khen |
| Hay quá, tập sau khi nào ra? | Chỉ có ý hỏi lịch | Đo riêng tỷ lệ bỏ sót lời khen trong câu đa ý |
| Hay ghê, đợi 40 phút vẫn chưa vào được 🙃 | Bị tính khen phim | Sửa bằng duyệt tay được ngay. Đưa vào nhóm kiểm tra mỉa mai, không viết luật khớp nguyên câu |
| Mình bị trừ tiền hai lần gói PLUS, làm sao hoàn tiền? | Hướng người dùng sang hỗ trợ riêng | Giữ nguyên, nội dung chat riêng không xuất hiện trong ABSA công khai |

**Kết quả với kho phim đầy đủ.** Đã gửi thêm 5 câu ở FILM001, chờ worker hoàn tất sau từng câu. Câu ba ý trong [demo](demo-synapse-bang-d-2026-12-14.md) trả đúng lịch SCH0001 nhưng thiếu nhãn playback. Sau khi worker xong, câu hỏi tiếp theo vẫn ghi 1 trung tính ở thống kê tổng quát và 1 khen phim theo ABSA. Đây là hai phép đo khác nghĩa, tách biệt với lỗi đếm pending. Trên DB tạm mới, gửi lại riêng câu ba ý và thêm playback bằng PUT duyệt nhãn. Tổng / khen / phản ánh chuyển từ 1 / 1 / 0 thành 1 / 1 / 1. Lưu lại bằng phiên bản cũ trả 409. Phản hồi lịch giữ nguyên. Gửi hỗ trợ riêng giữ 1 / 1 / 1, ID hỗ trợ không xuất hiện trong GET bình luận.

**Luồng hiện tại.** Trong `services/sync_and_eval/dashboard_api.py`, `save_film_turn` gọi `run_demo_query` rồi `_evaluate_and_save_public_reply` trước khi đưa việc vào `absa_jobs`. Khi sửa tin, `edit_film_comment` cũng có đường trả lời riêng. ABSA được dùng trong thống kê và một số câu hỏi về phản hồi khán giả qua `services/ai_engine/trends.py`. Nhãn của chính bình luận hiện tại chưa quyết định câu trả lời đầu tiên. Live chat dùng đường lưu và phát riêng. Chưa có cảnh báo sự cố theo cụm.

## Thứ tự thực hiện đề xuất

| Khi nào | Mã | Phụ thuộc | Mức suy luận gợi ý | Kết quả cần có |
|---|---|---|---|---|
| 14–15/12 | S0 | Không | Vừa | Môi trường demo lặp lại được |
| 15–16/12 | S1 | S0 | Cao | Số liệu nhất quán, có trạng thái đang xử lý |
| 16–17/12 | S2 | S0 | Cao | Gửi lại, sửa, xóa không làm sống lại câu cũ |
| 17–18/12 | S3 | S1, S2 | Cao | Nhãn dẫn tới hành động và phản hồi có kiểm soát |
| 15–19/12 | S4 | S0, kiểm tra lại sau S3 | Vừa | Đánh giá chất lượng trên mẫu giữ riêng |
| 19–20/12 | S5 | S1–S3 đạt | Cao | Tùy chọn, cảnh báo cụm lỗi phát |
| 20–21/12 | S6 | S0–S4 | Vừa | Diễn tập hai vai, báo cáo bằng chứng, video dự phòng |

Mốc trên là lịch nội bộ đề xuất. Nếu S3 chưa ổn định, tắt đường mới và dùng kịch bản cơ sở. Cắt S5 trước. Không đánh đổi luồng chính để thêm Kafka, live AI, huấn luyện v3 hoặc đổi giao diện toàn trang.

### S0 · Cô lập bản demo và ghi lại kết quả gốc

- Đọc `tests/dashboard_test_auth.py`, `tests/test_viewer_product_loops.py`, `services/sync_and_eval/{db,load_official_data,dashboard_api}.py` phần khởi động và `apps/dashboard/vite.config.ts`.
- Viết test chứng minh hai lần khởi tạo không ghi đè nhau, từ chối đích đang dùng, không phụ thuộc tài khoản có sẵn. Thêm script tạo thư mục mới dưới `tmp/demo/<run-id>/`, tự tạo viewer A/B và operator, đưa thông tin đăng nhập tạm ra terminal cục bộ. Không đăng ký thêm endpoint cấp quyền. Không xóa file cũ khi chạy lại.
- Đặt `SYNAPSE_DASHBOARD_DB` trước mọi import vì đường dẫn DB được đọc khi import. Cô lập đường nạp .env, đồng bộ workbook, xuất JSON và collector. Có thể dùng loader với `export_json=False` và bản sao thư mục dữ liệu, kiểm tra cả bước tự đồng bộ khi gửi câu hỏi. Không để launcher trỏ vào collector mặc định 8768. Chạy một worker. Dùng KB cùng phiên bản cho API lẫn engine. Kiểm tra FILM001, SCH0001, FILM002 và model thực nạp.
- Thêm smoke test đóng băng giờ hỏi, gửi cả ca trong bảng và ca demo. Lưu JSON rút gọn theo ID, phiên bản, routing, model thực, thời gian, nhãn, bằng chứng, trạng thái phản hồi. Tách chế độ fixture khỏi chế độ ViSoBERT thật. Nếu thiếu checkpoint, ghi rõ fallback và dừng phần đo model.
- **Đạt** khi có một lệnh khởi động được ghi vào tài liệu demo, hai lần chạy cho dữ liệu sạch độc lập, không chạm DB/JSON hiện hành, 0 request tới nhà cung cấp. Thiếu dữ liệu hoặc cổng bận phải báo rõ trước khi demo.

### S1 · Thống nhất số liệu và thời điểm hiển thị

- Đọc `aggregate_absa_rows` trong `services/streaming/sentiment_runtime.py`, `_dashboard_absa_summary` trong `services/ai_engine/trends.py`, `get_film_absa_summary`, `get_film_sentiment_trends`, `get_absa_labeled_comments` trong API và `apps/dashboard/src/components/TrendsAnalytics.tsx`.
- **Test đỏ** bằng cách chặn worker trước khi lưu kết quả. Đăng câu khen kèm lỗi phát rồi hỏi thống kê khi hàng đợi còn bận. Đối chiếu API phim, `absa_summary` trong trends, bảng nhãn và câu trả lời. Lặp lại khi worker xong, sửa, xóa, bị gỡ, nhãn cũ, tin riêng, ngoài khoảng thời gian và hơn 40 bản ghi.
- Dùng một quy ước cho cùng phạm vi phim, kênh, thời gian và phiên bản còn hiển thị. Tránh tính bản cũ, tin riêng, tin đã gỡ và câu trả lời của nhân viên. Tách `pending` khỏi số đã xử lý. Giữ tương thích trường cũ, bổ sung số đang chờ và số đã xử lý nếu cần. Với cùng tập hợp, đã xử lý = labeled + uncertain. Chỉ labeled góp lời khen/lỗi phát. Một bình luận nhiều ý cùng loại chỉ cộng một lần cho loại đó.
- Không đồng nhất cảm xúc chung của event với số khen nội dung phim theo ABSA. Gắn tên nguồn, mẫu số và trạng thái. Khi chưa xong, ghi đang phân tích hoặc chỉ nêu phần đã xong. Không suy ra lượt xem. Bảng nhãn hiện chỉ lấy 40 dòng gần nhất, phải ghi rõ phạm vi hoặc lọc phía server. Giữ hành vi truy vấn lịch sử theo thời điểm và không trộn dữ liệu demo vào luồng chính.
- **Đạt** khi các số ABSA cùng phạm vi khớp, tổng không bị tăng kép, phản hồi cũ không mang số liệu tương lai. Kiểm tra cả lúc worker lỗi và giao diện đang lọc ngày.

### S2 · Chống ghi đè khi retry và sửa tin

- Đây là rủi ro đọc từ code cần tái hiện trước. Xem `ingest_event` có UPSERT nội dung theo ID và `film_comments` nối phản hồi theo ID. UI `FilmPage.tsx` tải lại bình luận định kỳ. Không sửa đường nhận sự kiện BTC nếu không cần.
- **Test đỏ** gửi A với request X, sửa thành B, phát lại request A/X, kiểm tra nội dung, phiên bản, nhãn và phản hồi vẫn thuộc B. Chặn xử lý A rồi sửa/xóa trước khi A xong. Gây lỗi engine lúc sửa và đọc GET khi phiên bản mới chưa có phản hồi. Thử hai POST đồng thời, hai người gửi cùng câu, đổi phim, cùng ID khác nội dung và phát lại sau khi gỡ.
- Trả kết quả hiện hành cho retry đúng yêu cầu ban đầu. Nếu cần phân biệt payload, lưu dấu vân tay của yêu cầu gốc theo người, phim, kênh và request ID. Xung đột thực trả 409. Không chạy lại hành động đã thành công. GET chỉ ghép reply cùng `content_version`, kiểm tra lại điều kiện hiển thị lúc ghi. UI bỏ phản hồi muộn sai phim/sai phiên bản, không làm mất trang bình luận cũ vừa tải.
- **Đạt** khi retry không sinh thêm ticket/hành động và không hồi sinh nội dung. Hai người gửi cùng câu vẫn là hai tin. Không phá quy trình sửa nhãn có bảo vệ phiên bản của task C.

### S3 · Dùng ABSA để ra quyết định mà không làm chậm việc đăng bình luận

Chia hai lần bàn giao. Giữ mặc định hiện tại tới khi đường mới qua kiểm thử. Chỉ áp dụng cho `film_community`. Giữ chat riêng, live, TMDB và luồng nhập sự kiện độc lập.

**S3a · Chính sách có thể kiểm thử độc lập**

- Đọc `_decide_public_film_reply`, `_evaluate_and_save_public_reply`, `save_film_turn`, `edit_film_comment`, `process_next_absa_job` và [quy tắc phản hồi](quy-tac-ai-tra-loi-binh-luan.md). Tách quyết định thành hàm thuần nhận kết quả phân tích, tín hiệu rủi ro, ngữ cảnh và kết quả tra cứu. Không nối thêm một lời gọi LLM chỉ để định tuyến.
- **Test trước** bằng nhãn giả, giữ nguyên văn bản và thay đổi ý định, trạng thái hoặc bằng chứng. Chứng minh đường xử lý thay đổi theo nhãn. Nếu bỏ tham số ABSA mà mọi test vẫn đạt thì chưa chứng minh được tích hợp. Sau đó chạy với model thật, ghi cả sai lệch.

| Đầu vào | Hành động nội bộ | Phản hồi cho người xem |
|---|---|---|
| Tin bị gỡ, spam, spoiler được đánh dấu | Tôn trọng kiểm duyệt và quyền hiển thị | Không lặp lại nội dung |
| Khiếu nại tài khoản hoặc giao dịch dù có câu hỏi khác | Giữ quy tắc riêng tư ưu tiên cao | Chỉ hướng sang hỗ trợ riêng |
| Chỉ nhận xét | Cập nhật thống kê theo khía cạnh | Tránh phản hồi thừa |
| Có khen, lỗi phát và hỏi tập cụ thể | Giữ cả hai tín hiệu, tra lịch theo phim, tập và thời điểm hỏi | Trả lời một lần về lịch nếu có căn cứ |
| Tập không có lịch được xác nhận | Lưu lý do thiếu nguồn | Nói chưa có lịch xác nhận |
| “Tập đó” mà không xác định được | Chỉ xét chuỗi hội thoại phù hợp, không mượn tập của người khác | Hỏi lại tập/phim |
| Không chắc, worker lỗi hoặc hết thời gian chờ | Đánh dấu cần duyệt, giữ nội dung đã đăng, không tự tạo kết luận | Chỉ dùng nhánh an toàn có căn cứ hoặc bỏ qua |

**S3b · Nối vào luồng thực**

- Dùng cờ cấu hình mới mặc định tắt. Tách phần ghi tin khỏi phần tra cứu nếu đường cũ buộc phải gọi engine trước. Lưu tin, phiên bản và việc xử lý bền vững cùng giao dịch. Không giữ giao dịch SQLite trong lúc chạy AI. Dùng lại hàng đợi và luồng khôi phục sẵn có. Không gọi lại `run_demo_query` nguyên khối nếu nó ghi thêm tin hoặc lấy lịch sử tương lai.
- Với cờ bật, POST xác nhận đã lưu. GET và UI phân biệt “đang phân tích” với chủ động không trả lời. Giữ trường cũ cho client hiện hành, nguồn và lý do chỉ hiện bên vận hành. Dùng chung đường tạo và sửa. Đảm bảo chỉ một hành động công khai cho mỗi ID và phiên bản, kể cả khi restart, phản hồi muộn hay duyệt nhãn lại. Không để lỗi trả lời làm mất phân tích đã lưu.
- **Đạt** khi có test giữ worker đứng yên mà người xem vẫn thấy tin, thả worker thì nhận tối đa một phản hồi, timeout không treo UI, sự kiện gỡ tin thắng kết quả đến muộn. Chạy cả bật/tắt cờ. Lưu trace cho operator gồm ID, phiên bản, model, nhãn, căn cứ, lý do quyết định và thời gian. Demo phải chỉ ra được nhãn nào dẫn đến hành động nào.

### S4 · Đánh giá chất lượng và giới hạn của model local

- Đọc `services/streaming/sentiment_runtime.py`, `sentiment_router.py` và test liên quan. Dùng bộ câu demo để **phát triển**. Không dùng lại các câu này, biến thể sát nghĩa hoặc cùng chuỗi hội thoại để tuyên bố chất lượng độc lập.
- Tạo trước các cặp đối lập về mỉa mai, phủ định, câu hỏi chứa lời khen, khen kèm lịch, khen kèm lỗi phát, câu có nhiều khía cạnh. Thêm cặp đã thử ở FILM001 trong kịch bản. Test đầu tiên kiểm tra người chấm phát hiện đúng trường hợp bỏ sót khía cạnh dù trả lời đúng lịch.
- Mục tiêu khả thi ban đầu là 60 bình luận tách riêng, phân bố đều các nhóm. Hai người duyệt độc lập trước khi xem dự đoán, thống nhất bất đồng. Báo số thật nếu ít hơn. Nhãn máy chưa duyệt không được coi là Gold. Không tự ký thay người duyệt. Không lấy mốc 60 làm điều kiện đổi model.
- So cùng mẫu giữa luật dự phòng và ViSoBERT. Chỉ so thêm hybrid nếu có dự đoán cache hợp lệ cho cùng đầu vào, ngữ cảnh và cấu hình. Báo độ phủ cache, số câu đánh giá, số lời khen giả, lỗi phát bỏ sót, precision/recall từng nhãn, tỷ lệ khớp toàn bộ ý, tỷ lệ chuyển duyệt và p50/p95 theo tầng. Phân biệt khởi động lạnh với sau làm nóng. Không suy ra chi phí tiết kiệm khi thiếu phép đo tương ứng.
- Nếu chỉnh ngưỡng, chỉ dùng tập hiệu chỉnh riêng. Với ca chưa chắc, ưu tiên hiển thị cho người duyệt, không tự biến thành khen. Không sửa luật để khớp câu demo, không ép model luôn chuyển Gemini. Nếu thiếu dữ liệu, bàn giao danh sách lỗi và tập cần duyệt.
- **Đạt** khi có lệnh chạy offline, báo cáo tái lập được với dự đoán gốc và sau duyệt tách riêng, ghi rõ mẫu số và hạn chế. Chất lượng chưa cải thiện thì giữ v2.

### S5 · Tùy chọn tạo cảnh báo phản ánh lỗi phát

Đây là tính năng đề xuất. Chỉ làm sau khi luồng chính ổn định. Bản đầu giới hạn ở bình luận phim công khai, không áp dụng sang live tự động.

- **Test trước** theo quy tắc minh họa có thể cấu hình. Trong 60 giây, 3 tài khoản khác nhau cùng phản ánh lỗi phát ở cùng phim tạo đúng 1 cảnh báo. Một người gửi 10 tin, phát lại cùng request, tin khác phim, tin riêng, tin bị gỡ, nhãn cũ hoặc chưa chắc đều không đủ điều kiện. Test biên thời gian, sửa/xóa, restart, hai worker và cảnh báo trùng. Dùng đồng hồ giả khi kiểm thử.
- Tính theo thời điểm tin gốc, không theo thời điểm duyệt hay retry. Cập nhật một cảnh báo đang mở, cho operator xem số người, thời gian, bằng chứng đã lọc và đánh dấu đã xem. Sai nhãn được sửa thì cập nhật bằng chứng và trạng thái, giữ lịch sử. Không tự công bố sự cố hay xác định nguyên nhân kỹ thuật.
- **Đạt** khi 2 người chưa báo động, người thứ 3 tạo 1 cảnh báo và người thứ 4 chỉ cập nhật nó. Thử bằng tài khoản giả lập, ghi rõ dữ liệu diễn tập. Đo số cảnh báo sai và độ trễ. Ngưỡng này chưa được hiệu chỉnh cho hệ thống thật.

### S6 · Kiểm thử và bàn giao bản trình diễn

1. Chạy [kịch bản](demo-synapse-bang-d-2026-12-14.md) trên hai phiên trình duyệt tách biệt ba lần liên tiếp, trong đó có một lần restart. Ghi lỗi theo bước. Kiểm tra không có phản hồi và nhãn trùng, quyền viewer bị chặn khỏi nội dung quản trị, operator thấy thay đổi mà không tải lại trang.
2. Đo riêng thời gian POST, từ lúc lưu đến có nhãn, đến khi UI hiển thị. Không công bố p95 từ vài câu demo. Với phép thử lặp, ghi cỡ mẫu, phần cứng, cờ cấu hình và lượng việc còn tồn. Không tuyên bố xử lý hàng triệu tin.
3. Ghi bản demo dự phòng bằng dữ liệu giả, che tài khoản và token. Ghi lại SHA, phiên bản model, tính năng đang bật, kết quả test và lỗi còn mở. Tắt cờ S3/S5 khi cần quay về bản cơ sở. Dùng lại launcher S0 với thư mục mới, không xóa DB.

## Lệnh kiểm tra cho model triển khai

Tại gốc repo, chạy trong môi trường S0 đã chặn mạng và tách dữ liệu. Các test có thiết lập riêng, cần kiểm tra chúng không ghi lại JSON dùng chung khi nạp workbook. Dùng bản sao workspace khi cần. Lần rà soát này đã thay collector bằng hàm trả 503 trong test, nạp KB với `export_json=False` và vô hiệu hóa đồng bộ Excel tự động.

```powershell
$py = '.\.venv\Scripts\python.exe'
$env:PYTHONPATH = 'tests'
$env:HF_HUB_OFFLINE = '1'
$env:SYNAPSE_ABSA_TEACHER_ENABLED = '0'
$env:SYNAPSE_USE_ENV_FALLBACK_LLM = '0'
& $py -m unittest -v test_viewer_product_loops test_sentiment_e2e.SentimentEndToEndTests.test_end_to_end_public_comments_idempotency_edits_privacy_and_offline_llm
& $py -m unittest discover -s tests -p 'test_ai_engine.py'
npm.cmd --prefix apps/dashboard run build
npm.cmd --prefix apps/dashboard run lint
git diff --check
```

Chạy thêm test mới của từng task và toàn bộ suite trong môi trường cô lập trước khi chốt bản thi. Khi bàn giao, ghi riêng lệnh đã chạy và lệnh chỉ đề xuất.
