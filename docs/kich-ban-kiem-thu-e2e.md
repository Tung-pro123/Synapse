# Kịch bản kiểm thử E2E — Trọng tâm Module Gán Nhãn Cảm Xúc & Ý Định (ABSA v2)

Tài liệu hướng dẫn từng bước bấm trực tiếp trên giao diện để kiểm tra **mọi bình luận đi vào có được gán đúng nhãn khía cạnh, cảm xúc, ý định, trích dẫn bằng chứng và tính đúng mẫu số trên Dashboard hay không**.
*(Các ca kiểm thử tính năng phụ ngoài module gán nhãn như Video/Watchlist, Kiểm duyệt báo cáo, Phòng chiếu Live nằm ở phần **Phụ lục** cuối tài liệu.)*

---

## Phần A — Khởi động Full Stack & Mở 2 trình duyệt đối chiếu

### 1. Khởi động 3 dịch vụ (mở 3 terminal PowerShell tại thư mục gốc repo)

1. **Terminal 1 — Collector & AI Engine (cổng `8768`):**
   ```powershell
   .\.venv\Scripts\python -m apps.dashboard --port 8768 --db tmp/track2-events.sqlite3
   ```
2. **Terminal 2 — FastAPI Backend (cổng `8000`, bắt buộc giữ `--env-file .env` để trỏ đúng DB `tmp/react-dashboard.sqlite3`):**
   ```powershell
   $env:SYNAPSE_TRACK_URL="http://127.0.0.1:8768"; $env:SYNAPSE_LLM_URL="http://127.0.0.1:8768"; $env:SYNAPSE_TRACK_DB="tmp/track2-events.sqlite3"
   .\.venv\Scripts\python -m uvicorn services.sync_and_eval.dashboard_api:app --env-file .env --host localhost --port 8000
   ```
3. **Terminal 3 — Frontend React/Vite (cổng `5180`):**
   ```powershell
   cd apps/dashboard; npm.cmd run dev
   ```

### 2. Mở 2 cửa sổ trình duyệt song song để đăng bình luận và soi nhãn ngay lập tức

1. **Trình duyệt A (cửa sổ thường — Khán giả `viewer` để đăng bình luận):**
   - Mở `http://localhost:5180/login`, nhập `viewer_test01@synapse.local` / `ViewerTest123!` -> bấm **`Đăng nhập để xem phim`**.
   - Vào thẳng phim **Chuyến Xe Cuối (`FILM002`)** bằng cách bấm thẻ phim trong mục **`Sẵn sàng phát ngay`** (hoặc mở `http://localhost:5180/phim?film=FILM002`), cuộn xuống mục **`Bình luận cộng đồng`**.
2. **Trình duyệt B (cửa sổ Ẩn danh `Ctrl + Shift + N` — Vận hành `operator` để kiểm tra từng nhãn được gán):**
   - Mở `http://localhost:5180/login`, nhập `operator_test01@synapse.local` / `OperatorTest123!` -> bấm **`Đăng nhập để xem phim`**.
   - Ở thanh menu bên trái, bấm **`Xu hướng Phim`**, cuộn xuống thẻ **`Phân tích khía cạnh & Trải nghiệm phát (ABSA v2)`** -> xem ngay bảng **`Kiểm tra nhãn ABSA từng bình luận đi vào`** (tự cập nhật mỗi 2 giây, có bộ lọc `Tất cả`, `Khen phim`, `Lỗi phát`, `Chuyển Gemini`, `Chưa đủ căn cứ`).

---

## Phần B — Kiểm thử Trọng tâm: Độ chính xác Gán nhãn trên từng kiểu Bình luận

### [ ] Ca 1: Kiểm tra nhanh 4 câu khó trực tiếp qua bộ suy luận Hybrid ABSA (`ViSoBERT v2 + Selective -> Gemini`)
Mở **Terminal 4** tại thư mục gốc repo và chạy:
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
  - `"Hay ghê, app văng ba lần 🙃"` -> `praise=False`, `pb=True` (không bị chữ *"Hay ghê"* đánh lừa thành khen phim).
  - `"Nhạc phim cuốn thật, mà app cứ đứng hình. Tập sau ra khi nào?"` -> `praise=True`, `pb=True`, `intents=['opinion', 'schedule_question']`, trích đúng 2 mệnh đề `music: positive` và `playback: negative`.
  - `"Không thể khen được diễn xuất này"` -> `routing=escalated_selective` (tự chuyển lên Gemini), ra `acting: negative`.
  - `"Phim này có hay không?"` -> `praise=False`, `intents=['question']`, `opinions=[]`.

---

### [ ] Ca 2: Bình luận khen thuần & chê nội dung phim
1. Trên **Trình duyệt A** (`Bình luận cộng đồng` của `FILM002`), lần lượt gõ vào ô **`Viết bình luận công khai hoặc hỏi lịch tập tiếp theo…`** rồi bấm **`Đăng bình luận`**:
   - Câu 1: `Phim này hay quá, xem cuốn từ đầu tới cuối!`
   - Câu 2: `Cốt truyện hơi chậm và rời rạc quá`
2. Sang **Trình duyệt B** -> **`Xu hướng Phim`** -> bảng **`Kiểm tra nhãn ABSA từng bình luận đi vào`** (đợi ~2 giây):
- **Kết quả đạt:**
  - Câu 1 hiển thị: `Ý định: Nhận xét`, badge **`+1 Khen phim`**, nhãn **`Tổng thể phim · tích cực`** kèm trích dẫn bằng chứng; tổng `Bình luận khen nội dung phim` tăng `+1`.
  - Câu 2 hiển thị: `Ý định: Nhận xét`, badge **`0 Khen phim`**, nhãn **`Cốt truyện · tiêu cực`** kèm trích dẫn; `Cốt truyện` tăng `-1`.

---

### [ ] Ca 3: Câu mỉa mai + phàn nàn lỗi ứng dụng (`playback` vs `overall`)
1. Trên **Trình duyệt A** (`Bình luận cộng đồng`), gửi:
   `Hay ghê, app văng ba lần 🙃` -> bấm **`Đăng bình luận`**.
2. Kiểm tra dòng đầu tiên trong bảng **`Kiểm tra nhãn ABSA từng bình luận đi vào`** trên **Trình duyệt B**:
- **Kết quả đạt:**
  - Hiển thị badge **`0 Khen phim`** và **`+1 Lỗi phát`**.
  - Khía cạnh gán đúng **`Trải nghiệm phát · tiêu cực`** (bằng chứng chứa `app văng ba lần`), **không** cộng nhầm vào `Bình luận khen nội dung phim`.

---

### [ ] Ca 4: Bình luận đa ý (vừa khen âm nhạc, vừa chê lỗi phát, vừa hỏi lịch chiếu)
1. Trên **Trình duyệt A**, gửi:
   `Nhạc phim Chuyến Xe Cuối cuốn thật, mà xem trên app cứ đứng hình. Tập sau mấy giờ chiếu?` -> bấm **`Đăng bình luận`**.
2. Kiểm tra trên **Trình duyệt B** (`Kiểm tra nhãn ABSA từng bình luận đi vào`):
- **Kết quả đạt:**
  - `Ý định` hiển thị đủ cả 2 nhãn: **`Nhận xét`** + **`Hỏi lịch chiếu`**.
  - Hiển thị đồng thời **`+1 Khen phim`** và **`+1 Lỗi phát`**.
  - Có 2 nhãn khía cạnh riêng với 2 đoạn bằng chứng tách biệt: **`Âm nhạc · tích cực`** và **`Trải nghiệm phát · tiêu cực`**.
  - Bộ đếm tổng trên card ABSA v2 tăng `Mẫu số +1`, `Âm nhạc +1`, `Trải nghiệm phát -1`.

---

### [ ] Ca 5: Phủ định tinh vi (kiểm tra tự chuyển tầng `Selective -> Gemini`)
1. Trên **Trình duyệt A**, gửi:
   `Không thể khen được diễn xuất này` -> bấm **`Đăng bình luận`**.
2. Trên **Trình duyệt B**, bấm lọc **`Chuyển Gemini`** (hoặc xem ngay dòng mới nhất trong **`Kiểm tra nhãn ABSA từng bình luận đi vào`**):
- **Kết quả đạt:**
  - Cột tầng xử lý hiển thị **`escalated_selective`** (do độ tin cậy local thấp hơn ngưỡng `tau = 0.65` nên tự chuyển sang Gemini).
  - Nhãn gán ra **`Diễn xuất · tiêu cực`**, badge **`0 Khen phim`**.

---

### [ ] Ca 6: Câu hỏi bẫy chứa từ khen (`"hay"`, `"đỉnh"`)
1. Trên **Trình duyệt A**, gửi lần lượt 2 câu:
   - `Phim này có hay không mọi người?`
   - `Dàn diễn viên có đỉnh thật ko mn?`
2. Kiểm tra trên **Trình duyệt B**:
- **Kết quả đạt:**
  - Cả 2 dòng hiển thị `Ý định: Câu hỏi`, badge **`0 Khen phim`**, không gắn nhãn khía cạnh khen phim; `Mẫu số` tăng `+2` nhưng `Bình luận khen nội dung phim` giữ nguyên.

---

### [ ] Ca 7: Sửa bình luận & Xóa bình luận (cập nhật nhãn mới, không đếm trùng, loại tin đã xóa)
1. Trên **Trình duyệt A**, tìm bình luận `"Phim này có hay không mọi người?"` ở Ca 6 -> bấm nút **`Sửa`** -> đổi nội dung thành:
   `Cốt truyện phim này đỉnh thật sự, xem cuốn lắm` -> bấm **`Lưu sửa`**.
2. Kiểm tra trên **Trình duyệt B**:
   - **Kết quả đạt:** `Mẫu số` **giữ nguyên** (không sinh dòng mới), nhãn của dòng đó tự đổi thành **`Cốt truyện · tích cực`** và **`+1 Khen phim`**.
3. Quay lại **Trình duyệt A**, bấm **`Xóa`** ngay trên bình luận vừa sửa -> kiểm tra lại **Trình duyệt B**:
   - **Kết quả đạt:** Dòng đó biến mất khỏi bảng **`Kiểm tra nhãn ABSA từng bình luận đi vào`** và `Mẫu số` trên card ABSA giảm đúng `1`.

---

### [ ] Ca 8: Tách biệt tuyệt đối **Nút tròn Hỗ trợ riêng** khỏi thống kê gán nhãn công khai
1. Trên **Trình duyệt A** (đang ở `/phim?film=FILM002`), nhìn xuống **góc dưới bên phải màn hình**:
   - Bấm vào **nút hình tròn màu vàng (biểu tượng tai nghe)** để mở khung chat nổi **`Hỗ trợ & Giải đáp riêng`** (tách biệt hoàn toàn với khung bình luận công khai).
   - Nhập vào ô **`Nhập thắc mắc gửi riêng CSKH...`**:
     `App lỗi V502 bực quá, mình muốn hoàn tiền gói tháng này`
   - Bấm nút gửi màu vàng (biểu tượng máy bay giấy).
2. Kiểm tra trên **Trình duyệt B** (`Xu hướng Phim`):
- **Kết quả đạt:** Tin nhắn trong khung chat tròn riêng tư **tuyệt đối không xuất hiện** trong bảng **`Kiểm tra nhãn ABSA từng bình luận đi vào`** và **không làm thay đổi** `Mẫu số` hay bất kỳ bộ đếm ABSA công khai nào.

---

## Phần C — Active Learning, Khóa chống ghi đè, Crash Recovery & Gold Test

### [ ] Ca 9: Gán nhãn câu mơ hồ (`uncertain`) & Vận hành duyệt/sửa tay Active Learning
1. Trên **Trình duyệt A** (`Bình luận cộng đồng`, đảm bảo không đang bấm *Trả lời* câu nào), gửi:
   `Cái đó thì sao nhỉ?` -> bấm **`Đăng bình luận`**.
2. Trên **Trình duyệt B** (`Xu hướng Phim`):
   - Thấy dòng `"Cái đó thì sao nhỉ?"` gắn nhãn **`Chưa đủ căn cứ (uncertain)`** ở cả bảng kiểm tra lẫn khu vực **`Active Learning & Hàng đợi ABSA`** bên dưới.
   - Bấm **`Đúng`** (hoặc **`Xác nhận nhãn`**); thử sửa 1 bình luận bất kỳ bằng **`Sửa: Lỗi phát (-)`** hoặc **`Sửa: Khen phim (+)`**.
- **Kết quả đạt:** Dòng vừa duyệt gắn huy hiệu **`Đã duyệt tay`** (`human_verified = 1`), biến khỏi hàng đợi chờ duyệt, số liệu card ABSA cập nhật ngay.

### [ ] Ca 10: Kiểm tra khóa bảo vệ `human_verified = 1` trước Reprocess
Chạy ở **Terminal 4**:
```powershell
$login = Invoke-RestMethod -Method POST http://localhost:8000/api/auth/login -ContentType "application/json" -Body '{"username":"operator_test01@synapse.local","password":"OperatorTest123!"}'
$h = @{ Authorization = "Bearer $($login.token)" }
Invoke-RestMethod -Method POST http://localhost:8000/api/analytics/absa/reprocess -Headers $h -ContentType "application/json" -Body '{"film_id":"FILM002","only_pending":false,"allow_llm":false}'
Invoke-RestMethod -Method GET "http://localhost:8000/api/analytics/absa/active-learning?film_id=FILM002" -Headers $h
```
- **Kết quả đạt:** Dòng đã duyệt tay giữ nguyên `routing = "human_corrected"` và `human_verified = 1`, không bị model tự động ghi đè lại ở cùng `content_version`.

### [ ] Ca 11: Xuất Active Learning & Kiểm thử Crash / Restart Persistence của hàng đợi `absa_jobs`
1. Trên **Trình duyệt B** (`Xu hướng Phim` -> **`Active Learning & Hàng đợi ABSA`**), bấm **`Xuất Active Learning (.jsonl)`** -> tải xuống `active-learning-absa.jsonl`.
2. Tại **Terminal 2** (Uvicorn), nhấn `Ctrl + C` tắt backend. Chạy ở **Terminal 4** để giả lập 1 job treo ở `'processing'` lúc sập:
   ```powershell
   .\.venv\Scripts\python -c "import sqlite3; db=sqlite3.connect('tmp/react-dashboard.sqlite3'); row=db.execute('SELECT message_id, content_version FROM absa_jobs ORDER BY job_id DESC LIMIT 1').fetchone(); print('Target:', row); db.execute(\"UPDATE absa_jobs SET status='processing' WHERE message_id=? AND content_version=?\", row); db.execute(\"UPDATE comment_sentiment_analyses SET status='pending', routing='queued' WHERE message_id=?\", (row[0],)); db.commit()"
   ```
3. Khởi động lại **Terminal 2**, đợi 2 giây rồi kiểm tra lại ở **Terminal 4**:
   ```powershell
   .\.venv\Scripts\python -c "import sqlite3; db=sqlite3.connect('tmp/react-dashboard.sqlite3'); print(db.execute('SELECT status, COUNT(*) FROM absa_jobs GROUP BY status').fetchall())"
   ```
- **Kết quả đạt:** `recover_absa_jobs` tự khôi phục job treo về `'queued'` và xử lý xong về **`'done'`**.

### [ ] Ca 12: Dữ liệu thật (`App Store VN`), Duyệt chéo Gold Test 150 câu & Vòng lặp train `ViSoBERT v3`
1. Kéo bình luận thật từ App Store VN (`FPT Play`, `VieON`, `TV360`, `Galaxy Play`):
   ```powershell
   .\.venv\Scripts\python -m services.streaming.real_comments appstore --max-pages 1 --out tmp/sentiment-pilot/test-appstore-1p.jsonl
   ```
2. Mở [review-sentiment.html](../scripts/review-sentiment.html) bằng Chrome/Edge -> nạp `tmp/sentiment-pilot/gold-batch-150.json` + gợi ý `tmp/sentiment-pilot/gold-draft-150.json` -> duyệt mẫu và bấm **Tải bản duyệt đã lưu** (`tmp/sentiment-pilot/tung-gold-sample.json`) -> chấm điểm:
   ```powershell
   .\.venv\Scripts\python -m services.streaming.real_comments gold-eval --gold tmp/sentiment-pilot/tung-gold-sample.json --model-dir tmp/sentiment-models/visobert-absa-v2 --allow-single-reviewer
   ```
3. Kiểm tra xuất Active Learning và nạp lại vào `sentiment_corpus.py`:
   ```powershell
   .\.venv\Scripts\python -m services.streaming.real_comments active-export --db tmp/react-dashboard.sqlite3 --out tmp/sentiment-pilot/test-active-export.jsonl
   $csv = "tmp/sentiment-data/2ceae3b15ece8f9a6c24f7b73465d940b0f8ce18/final_dataset.csv"
   .\.venv\Scripts\python -m services.streaming.sentiment_corpus --vimovie $csv --pilot tmp/sentiment-pilot/tung-codex-100.json --extra-pilot tmp/sentiment-pilot/btc-expand-v2.jsonl --authored data/sentiment/synapse_authored_v1.jsonl --extra-authored data/sentiment/synapse_authored_v2.jsonl --extra-active tmp/sentiment-pilot/test-active-export.jsonl --group-btc-by-core --out tmp/sentiment-pilot/test-corpus-v3.jsonl
   ```

---

## Phụ lục (Tùy chọn) — Kiểm thử các tính năng sản phẩm bổ trợ

- **P1 · Video demo, Tập phim, Watchlist & Tài khoản Viewer (`/phim`):** Bấm phim trong **`Sẵn sàng phát ngay`** -> phát video 3 giây -> bấm **`Lưu xem sau`** -> kiểm tra tab **`Đã lưu (...)`** và nút tên tài khoản góc trên phải header để sửa bio / xem phiên đăng nhập.
- **P2 · Spoiler & Kiểm duyệt Báo cáo cộng đồng:** Trên `/phim`, tích checkbox **`Bình luận có tiết lộ tình tiết (Spoiler)`** khi đăng hoặc bấm **`Báo cáo`** -> chọn **`Tiết lộ nội dung`** / **`Spam`**; trên Dashboard **Trình duyệt B** vào **`Hàng đợi hỗ trợ`** -> tab **`Báo cáo cộng đồng`** -> bấm **`Che Spoiler`** hoặc **`Gỡ bình luận`** (xác nhận bình luận bị gỡ sẽ giảm mẫu số ABSA).
- **P3 · CSKH 2 chiều qua nút tròn nổi:** Trên Dashboard **`Hàng đợi hỗ trợ`** -> tab **`Hàng đợi CSKH`**, tìm phiếu gửi ở Ca 8 -> bấm **`Sửa câu trả lời`** -> **`Lưu bản chỉnh sửa`** -> quay lại **Trình duyệt A** mở nút tròn tai nghe góc phải dưới để thấy khung xanh **`Nhân viên hỗ trợ · Đã phản hồi`**.
- **P4 · Phòng chiếu Live (`/live`):** Mở **`Phòng chiếu Live`** từ header `/phim` (Trình duyệt A) và **`Phòng Live`** từ header Dashboard (Trình duyệt B) -> thử chat đồng thời, tự che spoiler, chế độ **`Chậm 5s`**, **`Ghim`** tin và tự đồng bộ lại sau khi tắt/bật mạng.
- **P5 · Bộ kiểm thử tự động toàn dự án:**
  ```powershell
  $env:HF_HUB_DISABLE_SYMLINKS_WARNING = "1"
  .\.venv\Scripts\python -m unittest discover -s tests -v
  cd apps/dashboard; npm.cmd run lint; npm.cmd run build; cd ../..
  ```
