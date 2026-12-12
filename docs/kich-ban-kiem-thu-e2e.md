# Kịch bản kiểm thử E2E Synapse (Gemini + ABSA v2 + Active Learning)

Tài liệu hướng dẫn kiểm thử toàn diện theo từng bước cho luồng chạy thật trên Windows PowerShell 5.1. Xem tổng quan kiến trúc và số liệu đối chiếu tại [Bàn giao phân tích bình luận](ban-giao-phan-tich-binh-luan.md) và [Hồ sơ sản phẩm Synapse](ban-giao-synapse.md).

---

## Phần A — Chuẩn bị, tài khoản đăng nhập & khởi động Full Stack

### 1. Sao lưu DB trước khi test (tùy chọn)
```powershell
Copy-Item tmp/react-dashboard.sqlite3 tmp/react-dashboard.sqlite3.bak -Force
```

### 2. Khởi động 3 dịch vụ (mở 3 terminal PowerShell tại thư mục gốc repo)

1. **Terminal 1 — Collector & RAG Engine (cổng `8768`, tự đọc `.env` Gemini + fallback Ollama):**
   ```powershell
   .\.venv\Scripts\python -m apps.dashboard --port 8768 --db tmp/track2-events.sqlite3
   ```
   - **Đạt khi thấy log:** `Synapse dashboard · http://127.0.0.1:8768 · LLM=gemini/gemini-3.5-flash-lite`

2. **Terminal 2 — FastAPI Backend (cổng `8000`, bắt buộc giữ `--env-file .env` để `DB_PATH` trỏ đúng `tmp/react-dashboard.sqlite3`):**
   ```powershell
   $env:SYNAPSE_TRACK_URL="http://127.0.0.1:8768"; $env:SYNAPSE_LLM_URL="http://127.0.0.1:8768"; $env:SYNAPSE_TRACK_DB="tmp/track2-events.sqlite3"
   .\.venv\Scripts\python -m uvicorn services.sync_and_eval.dashboard_api:app --env-file .env --host localhost --port 8000
   ```

3. **Terminal 3 — Frontend React/Vite (cổng `5180` theo [vite.config.ts](../apps/dashboard/vite.config.ts)):**
   ```powershell
   cd apps/dashboard; npm.cmd run dev
   ```

### 3. Tài khoản test local đã tạo sẵn
Mở `http://localhost:5180`, bấm dòng **Sign in** ở cuối form (*Already have an account? Sign in*) và đăng nhập bằng:

| Vai trò | Email hoặc Username | Mật khẩu | Màn hình sau đăng nhập |
| --- | --- | --- | --- |
| **Viewer** | `viewer_test01@synapse.local` *(hoặc `viewer_test01`)* | `ViewerTest123!` | `/phim` (Trang phim & bình luận) |
| **Operator** | `operator_test01@synapse.local` *(hoặc `operator_test01`)* | `OperatorTest123!` | Dashboard quản trị (`/`, `/trends`, `/conversations`) |

> Lưu ý: nếu muốn tự tạo tài khoản mới trên form **Create an account**, ô **Email** cần đúng định dạng email có `@` (hệ thống tự sinh `username` từ phần trước `@`).

---

## Phần B — Kiểm thử Gemini & Hybrid ABSA (`ViSoBERT v2 + Selective`)

Mở thêm **Terminal 4** tại thư mục gốc repo.

### [ ] Ca 1: Kiểm tra Collector đã nạp đủ 28 Gemini key & Backend sống
```powershell
Invoke-RestMethod http://127.0.0.1:8768/api/kb/summary | Select-Object -ExpandProperty llm
Invoke-RestMethod http://localhost:8000/health
```
- **Kết quả đạt:** `provider = "gemini"`, `model = "gemini-3.5-flash-lite"`, `key_count = 28`, `enabled = True`; `/health` trả HTTP 200.

### [ ] Ca 2: Hỏi đáp RAG & Lời khen qua `LumaResponseEngine` (Gemini)
Trên tab **Hội thoại khán giả** hoặc **Kiểm thử & Đánh giá**:
1. Gửi câu hỏi giá gói: `"Gói PREMIUM mỗi tháng bao nhiêu tiền?"` (mốc `2026-10-01T12:00:00+07:00`).
2. Gửi lời khen: `"Đoạn nhạc cuối Bức ảnh Bãi Sậy hay quá"`.
- **Kết quả đạt:**
  - Câu 1 trả đúng giá `179.000đ/tháng`, trích nguồn `KB0005`, `guardrail_passed = true`.
  - Câu 2 trả lời cảm ơn phù hợp, **không** dính nhầm hướng dẫn kỹ thuật `"Video tải chậm..."`.

### [ ] Ca 3: Kiểm tra phân luồng Hybrid ABSA (`local_visobert` vs `escalated_selective`)
```powershell
@'
from services.ai_engine.llm_client import load_local_env
from services.streaming.sentiment_runtime import analyze_comment_absa
load_local_env()
for s in [
    "Hay ghê, app văng ba lần 🙃",
    "Nhạc phim cuốn thật, mà app cứ đứng hình. Tập sau ra khi nào?",
    "Không thể khen được diễn xuất này",
    "Phim này có hay không?",
]:
    r = analyze_comment_absa(s)
    print(s, "=>", r["routing"], "|", r["model_version"], "| praise=", r["has_film_praise"], "pb=", r["has_playback_issue"], "|", r["intents"], "|", [(o["aspect"], o["sentiment"], o["evidence"]) for o in r["opinions"]])
'@ | .\.venv\Scripts\python -
```
- **Kết quả đạt:**
  - `"Hay ghê, app văng ba lần 🙃"` -> `praise=False`, `pb=True` (không cộng nhầm khen phim).
  - `"Nhạc phim cuốn thật, mà app cứ đứng hình. Tập sau ra khi nào?"` -> `praise=True`, `pb=True`, `intents` gồm `opinion` + `schedule_question`, trích đúng bằng chứng từng mệnh đề.
  - `"Không thể khen được diễn xuất này"` -> `routing=escalated_selective` (gọi Gemini), ra `acting: negative`.
  - `"Phim này có hay không?"` -> `praise=False`, `intents=['question']`.

---

## Phần C — Kiểm thử Trang `/phim`, Quyền riêng tư & Worker Bền vững

Dùng **Trình duyệt A (cửa sổ thường)** đăng nhập `viewer_test01@synapse.local` và vào phim **Chuyến Xe Cuối (`FILM002`)** (`http://localhost:5180/phim?film=FILM002`).  
Dùng **Trình duyệt B (ẩn danh)** đăng nhập `operator_test01@synapse.local` và mở tab **Xu hướng Phim**.

### [ ] Ca 4: Đăng bình luận đa ý & kiểm tra mẫu số Dashboard
1. Ở **Trình duyệt A**, tab **Bình luận cộng đồng**, gửi bình luận #1:
   `"Nhạc phim Chuyến Xe Cuối hay quá, mà xem trên app cứ đứng hình. Tập sau mấy giờ chiếu?"` -> bấm **Đăng bình luận**.
2. Gửi tiếp bình luận #2:
   `"Phim này có hay không mọi người?"` -> bấm **Đăng bình luận**.
3. Xem card **Phân tích khía cạnh & Trải nghiệm phát (ABSA v2)** trên **Trình duyệt B**:
- **Kết quả đạt:** Mẫu số tăng **+2**; `Bình luận khen nội dung phim` tăng **+1** (chỉ tính câu #1); `Phản ánh lỗi phát (playback)` tăng **+1**; `Âm nhạc` `+1`, `Trải nghiệm phát` `-1`.

### [ ] Ca 5: Sửa bình luận công khai (cập nhật đếm cũ, không đếm trùng)
1. Ở **Trình duyệt A**, tìm bình luận #2 (`"Phim này có hay không mọi người?"`), bấm **Sửa**.
2. Sửa thành: `"Cốt truyện phim này đỉnh thật sự, xem cuốn từ đầu tới cuối"` -> bấm **Lưu sửa**.
3. Làm mới tab **Xu hướng Phim** trên **Trình duyệt B**:
- **Kết quả đạt:** `Mẫu số` giữ nguyên (không tăng thêm dòng), `Cốt truyện` `+1`, `Bình luận khen nội dung phim` tăng **+1**.

### [ ] Ca 6: Tách biệt tuyệt đối `Chat riêng với hỗ trợ`
1. Ở **Trình duyệt A**, chuyển sang tab **Chat riêng với hỗ trợ**, gửi:
   `"App lỗi V502 bực quá, mình muốn hoàn tiền gói tháng này"` -> bấm **Gửi câu hỏi**.
2. Kiểm tra lại **Hàng đợi hỗ trợ** và card ABSA v2 trên **Trình duyệt B**:
- **Kết quả đạt:** Tin nhắn xuất hiện trong luồng hỗ trợ/escalation, nhưng **tuyệt đối không** làm đổi `Mẫu số` hay bất kỳ bộ đếm nào của card ABSA v2 công khai.

### [ ] Ca 7: Kiểm thử Crash / Restart Persistence của hàng đợi `absa_jobs`
1. Tại **Terminal 2** (Uvicorn), nhấn `Ctrl + C` để tắt backend.
2. Tại **Terminal 4**, kiểm tra trạng thái job và giả lập 1 job bị treo giữa chừng lúc crash:
   ```powershell
   .\.venv\Scripts\python -c "import sqlite3; db=sqlite3.connect('tmp/react-dashboard.sqlite3'); print(db.execute('SELECT status, COUNT(*) FROM absa_jobs GROUP BY status').fetchall())"
   .\.venv\Scripts\python -c "import sqlite3; db=sqlite3.connect('tmp/react-dashboard.sqlite3'); row=db.execute('SELECT message_id, content_version FROM absa_jobs ORDER BY job_id DESC LIMIT 1').fetchone(); print('Target:', row); db.execute(\"UPDATE absa_jobs SET status='processing' WHERE message_id=? AND content_version=?\", row); db.execute(\"UPDATE comment_sentiment_analyses SET status='pending', routing='queued' WHERE message_id=?\", (row[0],)); db.commit()"
   ```
3. Khởi động lại **Terminal 2** bằng lệnh `uvicorn ... --env-file .env --host localhost --port 8000`, đợi 2 giây rồi kiểm tra lại bảng `absa_jobs` và `comment_sentiment_analyses`:
   ```powershell
   .\.venv\Scripts\python -c "import sqlite3; db=sqlite3.connect('tmp/react-dashboard.sqlite3'); print(db.execute('SELECT status, COUNT(*) FROM absa_jobs GROUP BY status').fetchall())"
   ```
- **Kết quả đạt:** `recover_absa_jobs` lúc khởi động tự trả job `'processing'` về `'queued'`, worker xử lý xong về **`'done'`** và khôi phục phân tích của bình luận.

---

## Phần D — Kiểm thử Active Learning & Khóa chống ghi đè trên Dashboard

Trên **Trình duyệt B** (`operator_test01`), mở tab **Xu hướng Phim** -> khu vực **Active Learning & Hàng đợi ABSA**.

### [ ] Ca 8: Đưa câu mơ hồ vào hàng đợi & Operator xác nhận/sửa nhãn
1. Trên **Trình duyệt A** (`viewer_test01`), đăng bình luận gốc (không chọn trả lời câu nào): `"Cái đó thì sao nhỉ?"`.
2. Đợi 2 giây trên **Trình duyệt B** kiểm tra danh sách chờ duyệt: thấy `"Cái đó thì sao nhỉ?"` (`uncertain`) hoặc các câu confidence thấp / escalated.
3. Bấm **Xác nhận nhãn** (hoặc thử bấm **Lỗi phát (-)** / **Khen phim (+)** với một câu nhận xét):
- **Kết quả đạt:** Dòng vừa duyệt biến khỏi hàng đợi chưa duyệt (`human_verified = 1`), số liệu ABSA trên UI cập nhật ngay.

### [ ] Ca 9: Kiểm tra khóa bảo vệ `human_verified = 1` trước Reprocess
Mở `http://localhost:8000/docs` (hoặc gọi API bằng token Operator) chạy `POST /api/analytics/absa/reprocess` với body `{"film_id": "FILM002", "only_pending": false, "allow_llm": false}`:
- **Kết quả đạt:** Nhãn của dòng vừa sửa tay vẫn giữ `routing = "human_corrected"` và `human_verified = 1`, không bị model tự động ghi đè lại ở cùng `content_version`.

### [ ] Ca 10: Xuất Active Learning & đối chiếu Hỏi đáp Xu hướng Phim
1. Trên **Trình duyệt B**, bấm **Xuất Active Learning (.jsonl)** -> trình duyệt tải xuống `active-learning-absa.jsonl` có các bản ghi `human_verified` / `gemini_escalated`.
2. Trên tab **Hội thoại khán giả**, hỏi: `"Phim Chuyến Xe Cuối được khán giả khen chê gì?"`:
- **Kết quả đạt:** AI trả lời khớp đúng các con số và khía cạnh đang hiển thị trong card ABSA v2.

---

## Phần E — Kiểm thử Dữ liệu Thật, Gold Batch 150 câu & Vòng lặp Train

Chạy ở **Terminal 4** (không phụ thuộc UI/server):

### [ ] Ca 11: Kéo bình luận App Store VN & kiểm tra guard YouTube API
```powershell
.\.venv\Scripts\python -m services.streaming.real_comments appstore --max-pages 1 --out tmp/sentiment-pilot/test-appstore-1p.jsonl
.\.venv\Scripts\python -m services.streaming.real_comments youtube --video-id dQw4w9WgXcQ --out tmp/sentiment-pilot/test-yt.jsonl
```
- **Kết quả đạt:**
  - `appstore` kéo thành công ~150–200 bình luận thật từ FPT Play / VieON / TV360 / Galaxy Play.
  - `youtube` báo rõ thông báo cần bật `YouTube Data API v3` cho `YOUTUBE_API_KEY` nếu key hiện tại chưa cấp quyền (`HTTP 403`).

### [ ] Ca 12: Duyệt thử trên `review-sentiment.html` & chấm điểm `gold-eval`
1. Mở [review-sentiment.html](../scripts/review-sentiment.html) bằng Chrome hoặc Edge.
2. Chọn **Lô bình luận (.json)** -> [gold-batch-150.json](../tmp/sentiment-pilot/gold-batch-150.json), điền Tên người duyệt `Tung`.
3. Mở **Gợi ý AI cho lô huấn luyện** -> nạp [gold-draft-150.json](../tmp/sentiment-pilot/gold-draft-150.json) -> bấm **Xem và sửa gợi ý cho câu này** -> duyệt **5–10 câu** -> bấm **Tải bản duyệt đã lưu** (vd lưu thành `tmp/sentiment-pilot/tung-gold-sample.json`).
4. Chạy chấm thử đơn người:
   ```powershell
   .\.venv\Scripts\python -m services.streaming.real_comments gold-eval --gold tmp/sentiment-pilot/tung-gold-sample.json --model-dir tmp/sentiment-models/visobert-absa-v2 --allow-single-reviewer
   ```
- **Kết quả đạt:** Trả về JSON điểm `n_records`, `film6_mean_polarity_macro_f1`, `synapse_any_film_praise`, `intents`, `aspects`. *(Khi lập Gold Test chính thức: 2 người duyệt độc lập đủ bộ -> chạy `sentiment_pilot.py compare` -> bỏ cờ `--allow-single-reviewer`.)*

### [ ] Ca 13: Nạp dữ liệu Active Learning vào `sentiment_corpus.py` (`ViSoBERT v3` loop)
```powershell
.\.venv\Scripts\python -m services.streaming.real_comments active-export --db tmp/react-dashboard.sqlite3 --out tmp/sentiment-pilot/test-active-export.jsonl
$csv = "tmp/sentiment-data/2ceae3b15ece8f9a6c24f7b73465d940b0f8ce18/final_dataset.csv"
.\.venv\Scripts\python -m services.streaming.sentiment_corpus --vimovie $csv --pilot tmp/sentiment-pilot/tung-codex-100.json --extra-pilot tmp/sentiment-pilot/btc-expand-v2.jsonl --authored data/sentiment/synapse_authored_v1.jsonl --extra-authored data/sentiment/synapse_authored_v2.jsonl --extra-active tmp/sentiment-pilot/test-active-export.jsonl --group-btc-by-core --out tmp/sentiment-pilot/test-corpus-v3.jsonl
```
- **Kết quả đạt:** Ghép thành công không lỗi schema hay trùng ID; thống kê in ra có khóa `active_learning`. *(Có thể xóa các file `tmp/sentiment-pilot/test-*` sau khi kiểm tra xong).*

---

## Phần F — Bộ Test Tự Động & Vệ sinh Git Cuối cùng

Sau khi kết thúc test tay, tắt 3 server, khôi phục DB backup (nếu muốn: `Move-Item tmp/react-dashboard.sqlite3.bak tmp/react-dashboard.sqlite3 -Force`), và chạy kiểm tra cuối:

```powershell
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = "1"
.\.venv\Scripts\python -m unittest discover -s tests -v
cd apps/dashboard; npm.cmd run build; cd ../..
git status --short
```
- **Tiêu chí đạt:**
  - `unittest` đạt **75/75** (`0` fail, `0` error).
  - `npm.cmd run build` thành công không lỗi TypeScript/Vite.
  - `git status --short` không chứa `.env`, API key hay thư mục `tmp/`.
