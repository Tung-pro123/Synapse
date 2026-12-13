# Synapse — Nền tảng AI Phân tích Bình luận & Hỗ trợ Cộng đồng Phim

**Cuộc thi:** HUTECH IT Got Talent — Bảng D  
**Tên đề tài:** *Synapse - Nền tảng AI phân tích bình luận và hỗ trợ phản hồi cho cộng đồng phim*  
**Trải nghiệm sản phẩm:** **SynapseCinema** (Khán giả) & **LumaPlay Command Center** (Quản trị & AI)

---

## 1. Giới thiệu bài toán & Điểm nhấn công nghệ

Các nền tảng xem phim và phòng chiếu trực tuyến thường gặp ba vấn đề lớn khi tương tác cộng đồng tăng cao: bình luận chứa nhiều ý trái chiều hoặc mỉa mai dễ bị đếm nhầm (ví dụ: *"Hay ghê, app văng ba lần 🙃. Nhạc phim thì cuốn thật. Tập sau mấy giờ chiếu?"*), trợ lý tự động hay spam dưới lời khen hoặc trả lời sai mốc thời gian phát sóng, và quy trình xử lý sự cố/báo cáo giữa khán giả với nhân viên bị đứt quãng.

**Synapse** giải quyết trọn vẹn quy trình từ **Khán giả -> AI -> Nhân viên vận hành**:

1. **Hiểu sâu bình luận tiếng Việt với Hybrid ABSA v2 (`ViSoBERT + Selective Classification + Gemini`):**
   - Phân tích đồng thời **7 khía cạnh** (`Phim nói chung`, `Cốt truyện`, `Diễn xuất`, `Đạo diễn`, `Âm nhạc`, `Hình ảnh`, `Trải nghiệm phát / playback`) và **4 ý định** (`opinion`, `schedule_question`, `question`, `other`), gắn **bằng chứng nguyên văn theo từng mệnh đề**.
   - Tách bạch rõ khen nội dung phim với phản ánh lỗi kỹ thuật ứng dụng; tự chuyển các ca khó (mỉa mai, phủ định tinh vi, độ tin cậy `< 0,65`) sang LLM `gemini-3.5-flash-lite` qua bộ xoay vòng key `RotatingLLMClient`.
2. **Hỏi đáp RAG theo thời điểm thực & Guardrails (`M3 -> M1 -> M2 -> M4`):**
   - Giải mã ngữ cảnh hội thoại nhiều lượt (*"Tập đó chiếu kênh nào?"*), truy xuất theo mốc hiệu lực thời gian thực (`UTC+7`, chặn `FUTURE_LEAK` và tài liệu hết hạn), kiểm chứng 7 bước trước khi trả lời.
   - Dưới bình luận công khai `/phim`: tự động im lặng trước lời khen đơn thuần, chỉ đăng phản hồi sạch (ẩn mã nguồn nội bộ) khi khán giả hỏi lịch/gói cước/hỗ trợ, hoặc mời mở chat riêng nếu liên quan giao dịch/tài khoản.
3. **Không gian Xem phim, Phòng chiếu Live & Kiểm duyệt khép kín:**
   - **Khán giả (`/phim`, `/live`):** Giao diện **SynapseCinema** tìm/gợi ý phim từ danh mục 540 tác phẩm, phát video mẫu, xem danh sách tập & lịch phát sóng, lưu Watchlist & khôi phục mốc giây xem dở, đánh dấu/che Spoiler, báo cáo bình luận vi phạm, chat CSKH 2 chiều và tham gia **Phòng chiếu Live (`/live`)** hỗ trợ WebSocket bù tin nhắn tự động sau mất mạng (`after_seq`).
   - **Vận hành & Active Learning:** Hàng đợi SQLite bền vững `absa_jobs` (tự phục hồi sau restart), khóa `human_verified` chống ghi đè, tab **Báo cáo cộng đồng** (Che Spoiler / Gỡ bình luận khỏi thống kê ABSA), hàng đợi **CSKH 2 chiều**, xuất dữ liệu `.jsonl` cho vòng tái huấn luyện `ViSoBERT` & `RouteLLM`.

---

## 2. Kiến trúc thư mục

| Thành phần | Công nghệ chính | Vị trí |
| --- | --- | --- |
| **Giao diện Web** | React 19, TypeScript, Vite, Tailwind CSS, Recharts | [apps/dashboard/](apps/dashboard/) |
| **API & Real-time** | FastAPI, aiosqlite, Pydantic, WebSocket (`/ws/dashboard`, `/ws/rooms/{room_id}`) | [services/sync_and_eval/](services/sync_and_eval/) |
| **AI Engine (RAG M1–M4)** | BM25 tiếng Việt, Ollama embeddings (tùy chọn), Gemini Pool & Ollama fallback | [services/ai_engine/](services/ai_engine/) |
| **Hybrid ABSA & Dữ liệu** | PyTorch `uitnlp/visobert`, Selective/RouteLLM router, App Store/TMDB/YouTube collectors, Kafka | [services/streaming/](services/streaming/), [infra/](infra/) |
| **Kho tri thức & Đánh giá** | 540 phim, 3.097 tập, 3.098 lịch chiếu, `3.663` tri thức, 30 nhóm Contrast Sets | [data/](data/), [scripts/review-sentiment.html](scripts/review-sentiment.html) |
| **Kiểm thử tự động & CI** | Python `unittest` (`77` tests), `oxlint`, `tsc` + `vite build`, GitHub Actions | [tests/](tests/), [.github/workflows/ci.yml](.github/workflows/ci.yml) |

---

## 3. Kết quả đo kiểm hệ thống

### Phân tích cảm xúc & ý định (`splits-v2/test`, `n = 1.196` & `Contrast Sets` 60 câu / 30 nhóm)

| Hệ thống | Tỉ lệ gọi LLM | `Contrast Sets` đúng | `any-film-praise` F1 | `film6` Macro-F1 | `playback` Macro-F1 | Composite Loss |
| --- | --- | --- | --- | --- | --- | --- |
| Luật cơ sở (`review_rules_v1`) | `0%` | `13/30` nhóm | `0,3974` *(v1)* | — | — | — |
| `ViSoBERT v2` local (`2,27 ms/câu`) | `0%` | `25/30` nhóm (`55/60`) | `0,8908` *(subset)* | `0,5786` | `0,7451` | `0,1412` |
| `Gemini 3.5 Flash-Lite` thuần | `100%` | `30/30` nhóm (`60/60`) | `0,9587` | `0,5979` | — | `0,1226` |
| **`ViSoBERT v2 + Selective (tau=0,65)`** | **`30%`** | **`30/30` nhóm** *(ở 35%)* | **`0,9508`** | **`0,6413`** | **`0,8375`** | **`0,1079`** |

- **Kiểm thử hồi quy RAG (`core_v1` & `policy_v1`):** đạt **10/10 PASS (100%)** trên cả hai tập `core_v1` (`F1 = 0,739`) và `policy_v1` (`F1 = 0,815`).
- **Kiểm thử tự động toàn repo:** `77/77` unit & E2E integration tests đạt (`test_ai_engine.py`, `test_dashboard_api.py`, `test_hybrid_search.py`, `test_module_api.py`, `test_pipeline.py`, `test_sentiment_*.py`, `test_track_receiver.py`, `test_viewer_product_loops.py`), `oxlint` `0` cảnh báo, `vite build` đạt.

---

## 4. Cài đặt & Chạy thử trên Windows (PowerShell 5.1)

### Bước 1: Chuẩn bị môi trường (chạy một lần)
```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r apps/dashboard/requirements.txt -r services/sync_and_eval/requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }

cd apps/dashboard; npm.cmd ci; cd ../..
```
> Điền `GEMINI_API_KEYS` (hoặc cấu hình Ollama local) trong `.env`. File `.env` và thư mục `tmp/` luôn nằm ngoài Git.

### Bước 2: Khởi động Full Stack (mở 3 terminal PowerShell tại thư mục gốc repo)

1. **Terminal 1 — AI Collector & Engine (cổng `8768`):**
   ```powershell
   .\.venv\Scripts\python -m apps.dashboard --port 8768 --db tmp/track2-events.sqlite3
   ```
   *(Chế độ hoàn toàn offline không cần internet: chạy `ollama serve` rồi thêm `--llm-provider ollama --llm-model qwen3:8b`.)*

2. **Terminal 2 — FastAPI Backend & WebSocket Server (cổng `8000`):**
   ```powershell
   $env:SYNAPSE_TRACK_URL="http://127.0.0.1:8768"; $env:SYNAPSE_LLM_URL="http://127.0.0.1:8768"; $env:SYNAPSE_TRACK_DB="tmp/track2-events.sqlite3"
   .\.venv\Scripts\python -m uvicorn services.sync_and_eval.dashboard_api:app --env-file .env --host localhost --port 8000
   ```

3. **Terminal 3 — Frontend React / Vite (cổng `5180`):**
   ```powershell
   cd apps/dashboard; npm.cmd run dev
   ```

### Bước 3: Truy cập các màn hình chính
- **Trang giới thiệu & Đăng nhập:** `http://localhost:5180/` · `http://localhost:5180/login`
- **Khán giả xem phim & bình luận:** `http://localhost:5180/phim`
- **Phòng chiếu Live (Watch Party):** `http://localhost:5180/live`
- **API Health & Swagger:** `http://localhost:8000/health` · `http://localhost:8000/docs`

> Làm theo từng bước click chi tiết cho cả hai vai trò (`viewer` và `operator`) tại [Kịch bản kiểm thử E2E](docs/kich-ban-kiem-thu-e2e.md).

---

## 5. Kiểm thử, Đánh giá & Thu thập dữ liệu

```powershell
# Chạy toàn bộ test suite (Backend, AI Engine, ABSA, Moderation, Live Room)
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = "1"
.\.venv\Scripts\python -m unittest discover -s tests -v

# Kiểm tra lint & build Frontend
cd apps/dashboard; npm.cmd run lint; npm.cmd run build; cd ../..

# Chạy bộ đánh giá hồi quy RAG (core_v1 & policy_v1)
.\.venv\Scripts\python -m services.sync_and_eval.evaluation --testset core_v1 --testset policy_v1 --engine deterministic --report tmp/eval_report_latest.md --min-pass-rate 0.9

# Kéo đánh giá thật từ App Store VN (FPT Play, VieON, TV360, Galaxy Play) phục vụ Active Learning
.\.venv\Scripts\python -m services.streaming.real_comments appstore --max-pages 4 --out tmp/sentiment-pilot/appstore-vn-real.jsonl
```

### Chạy cụm Kafka / Redpanda (tùy chọn streaming phân tán)
```powershell
.\.venv\Scripts\python -m pip install -r services/streaming/requirements.txt
docker compose -f infra/docker-compose.yml up -d
```
Chi tiết vận hành Kafka worker, retry và DLQ xem tại [services/streaming/README.md](services/streaming/README.md).

---

## 6. Tài liệu kỹ thuật & Phân công nhóm

| Thành viên | Phụ trách chính |
| --- | --- |
| **Tùng** | ABSA tiếng Việt (`ViSoBERT`, `Selective`/`RouteLLM`), [Streaming & Collectors](services/streaming/), [Hạ tầng Kafka](infra/) |
| **Bình** | [AI Engine (M1–M4 RAG, Time-Aware Retriever, Guardrails)](services/ai_engine/) |
| **Nhật** | [Giao diện Web SynapseCinema & Dashboard](apps/dashboard/), [API, WebSocket & Đánh giá](services/sync_and_eval/) |

Tài liệu chi tiết hơn trong thư mục `docs/`:
- [Hồ sơ bàn giao tổng thể Synapse](docs/ban-giao-synapse.md)
- [Báo cáo & tái lập module phân tích bình luận ABSA](docs/ban-giao-phan-tich-binh-luan.md)
- [Quy tắc AI trả lời công khai dưới bình luận phim](docs/quy-tac-ai-tra-loi-binh-luan.md)
- [Kế hoạch hoàn thiện sản phẩm](docs/ke-hoach-chuc-nang-con-thieu.md)
- [Kịch bản kiểm thử E2E từng thao tác](docs/kich-ban-kiem-thu-e2e.md)
