# Synapse · Hồ sơ bàn giao sản phẩm

**Mốc đối chiếu 08/12/2026.** Đọc tài liệu này trước khi tiếp tục một phiên làm việc mới. Sản phẩm đang phát triển trên nhánh `main` của [Tung-pro123/Synapse](https://github.com/Tung-pro123/Synapse). Tại mốc viết tài liệu, local và `origin/main` cùng trỏ tới `32299d5`, nhưng working tree còn các thay đổi về phân quyền, trang phim, bình luận và kiểm thử. Một checkout chỉ đến commit này sẽ thiếu các chức năng đó. Chạy `git status -sb` và `git log -4 --oneline` để xác định bản đang cầm.

## Sản phẩm và người sử dụng

Synapse bắt đầu từ đội thi SEAL Track 2, xây trợ lý trả lời câu hỏi về dịch vụ phim giả lập LumaPlay. Đội đang phát triển tiếp cho hướng dự thi HUTECH IT Got Talent, Bảng D. Tên đề tài đang dùng là **Synapse - Nền tảng AI phân tích bình luận và hỗ trợ phản hồi cho cộng đồng phim**.

Khách hàng mục tiêu là đơn vị vận hành trang phim, kênh thể thao hoặc phòng chiếu trực tiếp. Khán giả xem phim, thảo luận với nhau và hỏi riêng bộ phận hỗ trợ. Người vận hành theo dõi phản hồi, sự cố và các câu cần hỗ trợ. Trang phim là nơi trải nghiệm sản phẩm đầu tiên. **Ưu tiên do chủ dự án chốt là hoàn thiện các chức năng khán giả trước, rồi mới phát triển quy trình xử lý bên quản trị.**

Ba track diễn đạt mục tiêu dài hạn: Track 1 thu thập và phân loại, Track 2 hiểu ngữ cảnh và trả lời có nguồn, Track 3 áp dụng chính sách để thực hiện hành động. Các module dashboard, AI và đánh giá trong tài liệu SEAL cũ là cách tổ chức kỹ thuật của bản thi.

## Tiến trình và phạm vi hiện tại

| Mốc | Phần sử dụng được | Giới hạn hoặc việc còn mở |
| --- | --- | --- |
| SEAL, đến `4f851c1` | Nhận sự kiện, lưu vết, tra cứu theo thời điểm, dashboard hội thoại và xu hướng | Nguồn BTC từng phát sự kiện đã phân tích. Trạng thái collector và dịch vụ mô hình phụ thuộc máy chạy |
| `c2cf050` → `32299d5` | Import review TMDB theo phim, phân loại bằng luật, lưu SQLite, xem thống kê trên dashboard | Lệnh chạy theo yêu cầu. Đã thử dữ liệu mô phỏng, phân trang, bản ghi lặp và bản chỉnh sửa. Cần token để kiểm tra nguồn thật |
| Workspace 08/12 | Đăng ký viewer, phân luồng sau đăng nhập, xem danh mục, trình phát khi có URL, bình luận công khai, trả lời có trích dẫn, báo cáo, chat hỗ trợ riêng | Khu cộng đồng gồm 100 bình luận gần nhất; tải lại mỗi 3 giây khi tab hiển thị. Chưa có phân trang lịch sử hoặc phòng chat live cho khán giả |
| Kế hoạch tiếp | Một buổi chiếu live có player, chat và phục hồi sau mất mạng | Ghim tin, gửi chậm, kiểm duyệt spoiler theo phòng, duyệt báo cáo và thử tải là công việc dự kiến |

## Kiến trúc và công nghệ

| Thành phần | Công nghệ và nhiệm vụ | Điểm bắt đầu đọc |
| --- | --- | --- |
| Web | React, TypeScript, Vite, Tailwind CSS; Recharts cho biểu đồ. Một ứng dụng phục vụ cả viewer và operator | [App.tsx](../apps/dashboard/src/App.tsx), [FilmPage.tsx](../apps/dashboard/src/components/FilmPage.tsx), [các component](../apps/dashboard/src/components/) |
| API | FastAPI, Pydantic, Uvicorn; REST cho thao tác, WebSocket cho sự kiện quản trị. Vite dev proxy chuyển `/api` và `/ws` đến cổng 8000 | [dashboard_api.py](../services/sync_and_eval/dashboard_api.py), [vite.config.ts](../apps/dashboard/vite.config.ts) |
| Dữ liệu | SQLite, aiosqlite; openpyxl đọc workbook. Schema và khởi tạo DB ở backend; TMDB có bảng upsert riêng | [db.py](../services/sync_and_eval/db.py), [load_official_data.py](../services/sync_and_eval/load_official_data.py), [review_store.py](../services/streaming/review_store.py) |
| AI | M3 giải ngữ cảnh → M1 truy xuất theo thời điểm → M2 sinh câu trả lời → M4 kiểm chứng. BM25 và embedding tùy cấu hình hỗ trợ tìm văn bản. Thống kê tương tác dùng dữ liệu đã lưu. Có sinh đáp án theo nguồn bằng luật và tùy chọn LLM | [pipeline.py](../services/ai_engine/pipeline.py), [context.py](../services/ai_engine/context.py), [retriever.py](../services/ai_engine/retriever.py), [generator.py](../services/ai_engine/generator.py), [verifier.py](../services/ai_engine/verifier.py) |
| Thu thập | Python CLI cho batch, TMDB và Kafka; Redpanda tương thích Kafka, confluent-kafka cho producer/worker, Docker Compose cho broker và Kafka UI | [CLI](../services/streaming/__main__.py), [TMDB](../services/streaming/tmdb.py), [classifier](../services/streaming/classification.py), [Compose](../infra/docker-compose.yml) |
| Hạ tầng SEAL | Collector WebSocket, lưu archive và cầu nối Kafka; dashboard Python cũ có entry point riêng | [track2.py](../apps/dashboard/track2.py), [kafka_bridge.py](../apps/dashboard/kafka_bridge.py), [hướng dẫn Track 2](trang-thai-du-an-track-2.md) |

### Theo dấu một bình luận

1. `App.tsx` xác thực phiên. Tài khoản đăng ký mới nhận vai trò `viewer` và vào `/phim`; `operator` hoặc `admin` có dashboard. API kiểm tra Bearer token. WebSocket quản trị kiểm tra token trong tin đầu tiên.
2. Trang phim đọc `GET /api/films`. Danh mục đến từ `kb_films`; ánh xạ `SYNAPSE_FILM_VIDEOS` cung cấp URL video theo mã phim. Bộ dữ liệu thi có thông tin phim giả lập; nội dung video cần nguồn phát riêng.
3. `GET/POST /api/films/{film_id}/comments` dùng cho cộng đồng. Client truyền `request_id` và có thể truyền `parent_id`. Backend xác nhận bình luận cha thuộc cùng phim. Việc xử lý đang dùng chung hàm `run_demo_query` với đường API demo; nhánh người xem tạo ID `WEB_`, lưu nội dung vào `messages` và kết quả vào `ai_results`. Luồng đọc công khai tổng hợp từ kênh `film_community`. Lượt đăng từ web đi trực tiếp qua FastAPI.
4. `POST /api/films/{film_id}/comments/{comment_id}/report` ghi vào `film_comment_reports`; khóa theo bình luận và người báo. Hệ thống hiện xác nhận đã nhận báo cáo. Quyết định ẩn, gỡ, phạt và quy trình khiếu nại còn ở giai đoạn thiết kế.
5. `GET/POST /api/films/{film_id}/support` dùng cuộc trò chuyện theo tài khoản và phim. Tin nhắn hỗ trợ chỉ hiển thị cho đúng khán giả trong giao diện người dùng, được loại khỏi truy vấn thống kê bình luận phim. Nhân viên có quyền vận hành vẫn có nghiệp vụ hỗ trợ. Nội dung hỗ trợ cũ giữ nguyên phạm vi riêng tư.

### Các nguồn và quy ước dễ nhầm

- **LumaPlay** có 540 phim trong workbook, cùng Episodes, Schedule_History, Knowledge, QA và Brand_Policy. ID dạng `FILM002`. Mốc nguồn theo UTC+7; câu hỏi về lịch hoặc khuyến mãi phải tra nguồn còn hiệu lực tại lúc hỏi. Hồ sơ xã hội giả lập độc lập với tài khoản người dùng trong bộ thi. [Workbook](../data/official/), [KB đã chuyển đổi](../data/knowledge_base/).
- **TMDB** dùng token ở backend, đọc review qua HTTP; ID dạng `tmdb:movie:550` và `tmdb:review:…`. Classifier hiện gán ý định và cảm xúc bằng luật, có nhãn chưa xác định. Lượt nhập lại dùng cùng ID; bản sửa mới cập nhật lại thống kê. Chu kỳ làm mới dashboard và chu kỳ thu thập từ TMDB là hai việc riêng.
- **Tương tác**: Bình luận, lời khen, lượt thích và lượt xem là các đại lượng khác nhau. “Phim này có hay không?” là câu hỏi. “Phim hay, có phần 2 chưa?” có thể vừa chứa lời khen vừa có yêu cầu tra cứu. Khi báo cáo độ chính xác cần tập nhãn độc lập.
- **Live**: WebSocket hiện có cho collector và dashboard quản trị. Thiết kế phòng chiếu cần kênh theo `room_id`, lịch sử sự kiện riêng và con trỏ để khán giả nối lại. Kafka có thể phục vụ worker xử lý nền. Khả năng chịu tải ở quy mô lớn còn cần benchmark.

## Chạy bản phát triển trên Windows

Dùng hai terminal PowerShell ở thư mục gốc. CI của repo dùng Python 3.13 và Node 22. Nếu đã có môi trường thì bỏ qua bước cài đặt tương ứng.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r apps/dashboard/requirements.txt -r services/sync_and_eval/requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python -m uvicorn services.sync_and_eval.dashboard_api:app --env-file .env --host localhost --port 8000
```

```powershell
cd apps/dashboard
npm.cmd ci
npm.cmd run dev
```

Mở `http://localhost:5180`. Kiểm tra backend bằng `http://localhost:8000/health`. Đăng ký hai tài khoản thử để kiểm tra cộng đồng. Tài khoản vận hành phải có role thích hợp trong DB; form tự đăng ký tạo viewer. File mặc định là `services/sync_and_eval/synapse.db`. Nếu dùng DB khác, đặt cùng `SYNAPSE_DASHBOARD_DB` cho API và importer.

| Cấu hình | Dùng khi |
| --- | --- |
| `SYNAPSE_FILM_VIDEOS` | JSON ánh xạ ví dụ `{"FILM002":"/media/film002.mp4"}`. URL phải truy cập được từ trình duyệt; với đường dẫn ví dụ, có thể đặt video được phép dùng tại `apps/dashboard/public/media/film002.mp4` |
| `TMDB_READ_ACCESS_TOKEN` | Nhập review TMDB từ CLI |
| `LLM_PROVIDER`, `LLM_MODEL`, `LLM_BASE_URL` | Chọn backend sinh trả lời. Xem tên biến khóa được hỗ trợ trong [llm_client.py](../services/ai_engine/llm_client.py). Có thể dùng `LLM_PROVIDER=none` cho thử nghiệm deterministic |
| `SYNAPSE_EMBED_ENABLED`, `SYNAPSE_EMBED_MODEL`, `OLLAMA_BASE_URL` | Embedding Ollama; mặc định model `nomic-embed-text:latest`. Dùng `SYNAPSE_EMBED_ENABLED=0` khi muốn chạy không dùng embedding |
| `SYNAPSE_TRACK_DB`, `SYNAPSE_TRACK_URL`, `SYNAPSE_LLM_URL` | Kết nối archive/collector/engine riêng khi tái hiện luồng SEAL |
| `SYNAPSE_INGEST_TOKEN` | Cùng một secret cho API và chương trình ngoài gửi sự kiện. Giữ token, DB người dùng và nội dung `.env` ở máy chạy |

Nhập review và cập nhật bảng TMDB trong Xu hướng Phim:

```powershell
.\.venv\Scripts\python -m services.streaming tmdb-reviews 550 --max-pages 3 --output tmp/tmdb-550.jsonl --save-to-dashboard
```

Nếu cần thử Kafka, cài thêm `services/streaming/requirements.txt` và chạy `docker compose -f infra/docker-compose.yml up -d`. Broker local ở 9092, Kafka UI ở 8080. Lệnh publish, worker, retry và export có trong [hướng dẫn streaming](../services/streaming/README.md).

## Kiểm tra trước khi bàn giao

```powershell
.\.venv\Scripts\python -m unittest discover -s tests -v
.\.venv\Scripts\python -m services.sync_and_eval.evaluation --testset core_v1 --testset policy_v1 --engine deterministic --report tmp/product-eval.md --min-pass-rate 0.9
npm.cmd --prefix apps/dashboard run build
```

- **Đã kiểm tra ở các mốc trước:** trước thay đổi viewer, có lần chạy 53 test Python đạt và 20/20 ca eval deterministic đạt. Sau khi thêm luồng công khai/riêng, phản hồi và báo cáo, frontend build đạt và ca API đa tài khoản đạt. Test kiểm tra người dùng B thấy bình luận công khai của A, chat hỗ trợ giữ riêng, phản hồi đúng cha, từ chối tham chiếu khác phim và báo cáo lặp tạo một dòng. [Test tích hợp](../tests/test_module_api.py).
- **Cần xác minh tiếp:** trải nghiệm hai trình duyệt với video thật, mất mạng ngay sau khi gửi, hành vi cuộn khi có tin mới và độ trễ khi AI trả lời chậm. API đăng bình luận hiện chờ engine trước khi trả kết quả. Chưa có số đo production về lưu lượng, số phiên đồng thời, độ chính xác trên review thật hoặc token/1.000 review.

## Công việc kế tiếp đã thống nhất

Đề xuất nghiệp vụ cho câu hỏi của khán giả dưới phim, gồm điều kiện đăng phản hồi công khai, chuyển chat riêng và chống đăng trùng: [Quy tắc AI trả lời bình luận](quy-tac-ai-tra-loi-binh-luan.md).

1. **Mốc 08–10/12, khán giả trên trang phim.** Hoàn tất kiểm thử bằng hai phiên trình duyệt độc lập: đăng, trả lời, báo cáo, đăng lại sau mất mạng và kiểm tra số bản ghi. Hiện phản hồi có trích dẫn; nếu bổ sung thu gọn theo luồng hoặc phân trang thì cần test bình luận cha nằm ngoài 100 tin gần nhất.
2. **Mốc 11–14/12, khán giả trong phòng live.** Xây một phòng chiếu có video được phép dùng, chat công khai theo buổi chiếu, ID gửi lại an toàn và thứ tự sự kiện để phát bù. Nghiệm thu khi hai tài khoản nhận tin của nhau, một người ngắt mạng rồi quay lại vẫn theo đúng luồng.
3. **Sau luồng khách hàng**, bổ sung công cụ quản lý phòng, ghim, gửi chậm, hàng đợi báo cáo. Với spoiler, chính sách phụ thuộc phòng và thời điểm phát. Đề xuất Track 3 là giữ tin nghi vấn trước khi phát, ghi lý do và cho phép xem xét lại. Đây là mục tiêu phát triển.
4. **Đánh giá khi có dữ liệu thật.** Đo nhầm câu hỏi thành lời khen, bỏ sót báo lỗi dịch vụ, độ trễ p95, số người nhận và chi phí mô hình. Tình huống thử mẫu: “Phim hay nhưng app lag, có phần 2 chưa?”. Giữ riêng bằng chứng về lời khen, sự cố và câu hỏi.

## Bắt đầu phiên AI tiếp theo

> Đọc `docs/ban-giao-synapse.md`, kiểm tra branch, remote và working tree trước khi sửa. Repo sản phẩm là Tung-pro123/Synapse. Ưu tiên trải nghiệm khán giả. Với tác vụ dưới phim hãy đọc FilmPage, các endpoint /api/films, schema SQLite và test_module_api trước. Bình luận cộng đồng công khai theo phim; chat hỗ trợ riêng theo tài khoản. Đối chiếu code hiện tại với mốc bàn giao, giữ các thay đổi local đang dở, rồi kiểm tra bằng luồng sử dụng thực tế. Khi hoàn tất, cập nhật mốc, commit, kiểm thử và việc còn mở trong tài liệu này.

Đọc sâu theo nhu cầu: [đề Track 2 gốc](phan-tich-de-thi-track-2.md), [hợp đồng API thời SEAL](api-contract-track-2.md), [tài liệu AI engine](../services/ai_engine/README.md), [sơ đồ thời SEAL](diagrams/), [workflow CI](../.github/workflows/ci.yml). Với luồng sản phẩm mới, đối chiếu endpoint và schema hiện hành trước khi dùng ví dụ cũ.
