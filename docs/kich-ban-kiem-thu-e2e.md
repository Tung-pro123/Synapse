# Kịch bản kiểm thử E2E Synapse (Hướng dẫn thao tác chi tiết từng bước)

Tài liệu hướng dẫn từng bước bấm nút, nhập liệu và kiểm tra kết quả trực tiếp trên giao diện web cho toàn bộ hệ thống Synapse trên Windows PowerShell 5.1. Xem tổng quan kiến trúc tại [Bàn giao phân tích bình luận](ban-giao-phan-tich-binh-luan.md), [Hồ sơ sản phẩm Synapse](ban-giao-synapse.md) và [Kế hoạch chức năng](ke-hoach-chuc-nang-con-thieu.md).

---

## Phần A — Khởi động Full Stack & Cách đăng nhập hai vai trò

### 1. Sao lưu DB trước khi test (tùy chọn)
```powershell
Copy-Item tmp/react-dashboard.sqlite3 tmp/react-dashboard.sqlite3.bak -Force
```

### 2. Khởi động 3 dịch vụ (mở 3 terminal PowerShell tại thư mục gốc repo)

1. **Terminal 1 — Collector & AI Engine (cổng `8768`, tự đọc `.env` Gemini + fallback Ollama):**
   ```powershell
   .\.venv\Scripts\python -m apps.dashboard --port 8768 --db tmp/track2-events.sqlite3
   ```
   - **Đạt khi thấy log:** `Synapse dashboard · http://127.0.0.1:8768 · LLM=gemini/gemini-3.5-flash-lite`

2. **Terminal 2 — FastAPI Backend (cổng `8000`, bắt buộc giữ `--env-file .env` để `DB_PATH` trỏ đúng `tmp/react-dashboard.sqlite3`):**
   ```powershell
   $env:SYNAPSE_TRACK_URL="http://127.0.0.1:8768"; $env:SYNAPSE_LLM_URL="http://127.0.0.1:8768"; $env:SYNAPSE_TRACK_DB="tmp/track2-events.sqlite3"
   .\.venv\Scripts\python -m uvicorn services.sync_and_eval.dashboard_api:app --env-file .env --host localhost --port 8000
   ```

3. **Terminal 3 — Giao diện Web React/Vite (cổng `5180` theo [vite.config.ts](../apps/dashboard/vite.config.ts)):**
   ```powershell
   cd apps/dashboard; npm.cmd run dev
   ```

### 3. Mở 2 cửa sổ trình duyệt & đăng nhập đúng giao diện mới

Để test đầy đủ tương tác giữa **Khán giả** và **Nhân viên vận hành**, bạn mở 2 cửa sổ trình duyệt song song:

1. **Trình duyệt A (cửa sổ thường — đóng vai Khán giả `viewer`):**
   - Mở `http://localhost:5180/` (trang giới thiệu **SynapseCinema**).
   - Bấm nút **`Đăng nhập`** ở góc trên bên phải thanh điều hướng *(hoặc vào thẳng `http://localhost:5180/login`)*.
   - Ở thẻ trắng bên phải, giữ tab **`Đăng nhập`** đang sáng:
     - Ô **Email hoặc tên tài khoản**: nhập `viewer_test01@synapse.local` *(hoặc `viewer_test01`)*.
     - Ô **Mật khẩu**: nhập `ViewerTest123!`.
     - Bấm nút **`Đăng nhập để xem phim`**.
   - **Đạt khi:** Tự động chuyển sang trang **`http://localhost:5180/phim`** (Kho phim dành cho khán giả).

2. **Trình duyệt B (cửa sổ Ẩn danh `Ctrl + Shift + N` — đóng vai Nhân viên vận hành `operator`):**
   - Mở `http://localhost:5180/login`.
   - Tab **`Đăng nhập`**:
     - Ô **Email hoặc tên tài khoản**: nhập `operator_test01@synapse.local` *(hoặc `operator_test01`)*.
     - Ô **Mật khẩu**: nhập `OperatorTest123!`.
     - Bấm **`Đăng nhập để xem phim`**.
   - **Đạt khi:** Tự động chuyển sang **Dashboard quản trị** (`http://localhost:5180/`) có thanh menu bên trái gồm: *Giám sát trực tiếp*, *Xu hướng Phim*, *Hội thoại*, *Hàng đợi hỗ trợ*, *Nhật ký luồng*, *Kiểm thử & Đánh giá*.

> Nếu muốn tự tạo thêm một tài khoản khán giả mới: ở trang `http://localhost:5180/login`, bấm tab **`Tạo tài khoản`**, nhập Họ, Tên, Email đúng định dạng có `@`, Mật khẩu (từ 8 ký tự gồm chữ và số), Xác nhận mật khẩu, tích ô **Tôi đồng ý với Điều khoản dịch vụ và Chính sách bảo mật** rồi bấm **`Tạo tài khoản miễn phí`**.

---

## Phần B — Kiểm thử Lõi AI RAG, Gemini & ABSA v2

### [ ] Ca 1: Kiểm tra Collector đã nạp đủ 28 Gemini key & Backend sống
Mở **Terminal 4** tại thư mục gốc repo và chạy:
```powershell
Invoke-RestMethod http://127.0.0.1:8768/api/kb/summary | Select-Object -ExpandProperty llm
Invoke-RestMethod http://localhost:8000/health
```
- **Kết quả đạt:** `provider = "gemini"`, `model = "gemini-3.5-flash-lite"`, `key_count = 28`, `enabled = True`; `/health` trả HTTP 200.

---

### [ ] Ca 2: Hỏi đáp RAG & Lời khen qua `LumaResponseEngine` (thao tác trên Dashboard)
Thực hiện trên **Trình duyệt B** (đang đăng nhập `operator_test01@synapse.local`). Bạn có thể thử theo **Cách 1 (khuyên dùng)** để chọn chính xác mốc thời gian, hoặc **Cách 2** nếu muốn chat nhiều lượt nối tiếp:

#### Cách 1: Thử trên tab **`Kiểm thử & Đánh giá`** (chọn được mốc thời gian lịch sử)
1. Ở thanh menu bên trái của Dashboard, bấm mục **`Kiểm thử & Đánh giá`**.
2. Ngay phía trên cùng là thẻ **`Kiểm thử tra cứu theo thời điểm & 3 kịch bản BTC`**:
   - Nhìn ô **`Thời điểm hỏi (UTC+7)`** (nằm bên phải ô `Mã phim (tùy chọn)`): chỉnh về **`2026-10-01 12:00:00`** *(trình duyệt hiển thị dạng `01/10/2026 12:00:00 CH` hoặc kéo thanh **`Thanh chọn mốc thời gian hỏi`** về ngày `2026-10-01`)*.
   - Nhìn ô **`Mã phim (tùy chọn)`**: xóa hết chữ bên trong để trống.
3. **Thử câu hỏi giá gói:**
   - Bấm vào ô **`Nhập câu hỏi kiểm thử (vd: Gói CINE giá bao nhiêu?)...`**, gõ chính xác:
     `Gói PREMIUM mỗi tháng bao nhiêu tiền?`
   - Bấm nút **`Gửi`** màu đen ngay bên cạnh.
   - Nhìn sang thẻ **`Kết quả đầu ra gần nhất`** ở cột bên phải:
     - *Câu trả lời đề xuất*: hiển thị đúng giá **`179.000đ/tháng`** (xem toàn bộ kho phim, hỗ trợ 4K, 4 thiết bị, không quảng cáo).
     - *Nguồn trích dẫn*: hiển thị **`KB0005`**.
     - *Hành động đề xuất*: **`Tự động trả lời`** (`Độ tin cậy >= 90%`).
4. **Thử lời khen:**
   - Vẫn giữ ô **`Mã phim (tùy chọn)`** trống và mốc thời gian **`2026-10-01 12:00:00`**.
   - Bấm vào ô nhập câu hỏi, gõ chính xác:
     `Đoạn nhạc cuối Bức ảnh Bãi Sậy hay quá`
   - Bấm nút **`Gửi`**.
   - Nhìn sang thẻ **`Kết quả đầu ra gần nhất`**:
     - *Câu trả lời đề xuất*: trả lời cảm ơn khán giả đã yêu thích phim *Bức ảnh Bãi Sậy* (trích nguồn `KB2299`).
     - **Tuyệt đối không** trả lời nhầm hướng dẫn kỹ thuật `"Video tải chậm: Kiểm tra kết nối mạng..."`.

#### Cách 2: Thử trên tab **`Hội thoại`** (tạo luồng chat khán giả mới)
1. Ở thanh menu bên trái của Dashboard, bấm mục **`Hội thoại`**.
2. Ở góc trên bên phải của danh sách cột trái (cạnh tiêu đề `Hội thoại (...)`), bấm nút dấu **`+`** (*Tạo hội thoại mới*).
3. Nhìn xuống **thanh nhập liệu ở đáy khung chat bên phải**:
   - Đảm bảo nút gạt bên trái ô nhập đang chọn **`Giả lập khán giả`** (nền trắng nổi lên).
   - Bấm vào ô **`Nhập câu hỏi nối tiếp (vd: Thế tập đó chiếu kênh nào?)...`**, gõ `Gói PREMIUM mỗi tháng bao nhiêu tiền?` rồi bấm **`Gửi`**.
   - Tiếp tục gõ `Đoạn nhạc cuối Bức ảnh Bãi Sậy hay quá` rồi bấm **`Gửi`** để đối chiếu hai bóng chat trả lời ngay trong luồng.

---

### [ ] Ca 3: Kiểm tra phân luồng Hybrid ABSA (`local_visobert` vs `escalated_selective`)
Chạy trong **Terminal 4** tại thư mục gốc repo:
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
  - `"Nhạc phim cuốn thật, mà app cứ đứng hình. Tập sau ra khi nào?"` -> `praise=True`, `pb=True`, `intents` gồm `opinion` + `schedule_question`.
  - `"Không thể khen được diễn xuất này"` -> `routing=escalated_selective` (gọi Gemini), ra `acting: negative`.
  - `"Phim này có hay không?"` -> `praise=False`, `intents=['question']`.

---

## Phần C — Kiểm thử Trải nghiệm Khán giả `/phim`, Kiểm duyệt & CSKH 2 Chiều

> Dùng **Trình duyệt A** (`viewer_test01@synapse.local` đang ở `/phim`) và **Trình duyệt B** (`operator_test01@synapse.local` đang ở Dashboard).

### [ ] Ca 4: Xem Video Demo, Tập phim, Lịch chiếu, Watchlist & Nhớ tiến độ xem
1. Trên **Trình duyệt A** (`http://localhost:5180/phim`):
   - Ngay đầu trang kho phim, tìm mục **`Sẵn sàng phát ngay`** (gồm các phim có video mẫu `FILM001`–`FILM004`).
   - Bấm nút **`Lưu`** ở góc dưới phải của thẻ phim **`Chuyến Xe Cuối`** (`FILM002`), kiểm tra số đếm **`Đã lưu (1)`** trên thanh header tăng lên.
   - Bấm vào thẻ phim **`Chuyến Xe Cuối`** để mở trang chi tiết `/phim?film=FILM002`.
2. Trên trang chi tiết phim:
   - Bấm nút **`Xem phim ngay`** để cuộn xuống trình phát `<video>`, bấm Play để chạy qua khoảng 3 giây rồi bấm Pause.
   - Cuộn xuống mục **`Tập phim & Lịch phát sóng`** ngay dưới trình phát để kiểm tra danh sách tập và thẻ lịch chiếu.
3. Tải lại trang (`F5`) hoặc bấm **`Kho phim`** rồi bấm **`Đã lưu (1)`** trên header:
   - **Kết quả đạt:** Video phát trơn tru (`0` lỗi *Chưa phát được video*), huy hiệu trên thẻ phim ghi nhớ mốc giây đã xem (`Đã xem 0:03`), mở lại phim thấy nút chuyển thành **`Xem tiếp (0:03)`**, và tab **`Đã lưu`** hiển thị đúng `Chuyến Xe Cuối`.

---

### [ ] Ca 5: Bình luận đa ý, AI tự trả lời chọn lọc & Cập nhật mẫu số Dashboard
1. Trên **Trình duyệt A** (đang ở `/phim?film=FILM002`), cuộn xuống mục **`Thảo luận về phim`**, giữ tab **`Bình luận cộng đồng`** đang chọn.
2. Lần lượt nhập từng bình luận vào ô **`Viết bình luận công khai hoặc hỏi lịch tập tiếp theo…`** rồi bấm **`Đăng bình luận`**:
   - **Bình luận #1 (khen thuần):** `Phim này hay quá!`
   - **Bình luận #2 (đa ý + hỏi lịch):** `Nhạc phim Chuyến Xe Cuối hay quá, mà xem trên app cứ đứng hình. Tập sau mấy giờ chiếu?`
   - **Bình luận #3 (câu hỏi ý kiến):** `Phim này có hay không mọi người?`
   - **Bình luận #4 (hỏi về tiền / hoàn tiền):** `Mình bị trừ tiền hai lần gói PLUS, làm sao hoàn tiền?`
3. Xem kết quả ngay dưới các bình luận trên **Trình duyệt A**, đồng thời sang **Trình duyệt B** -> menu trái bấm **`Xu hướng Phim`** -> xem card **`Phân tích khía cạnh & Trải nghiệm phát (ABSA v2)`**:
- **Kết quả đạt:**
  - **Bình luận #1 (`Phim này hay quá!`):** không có hộp `Synapse AI` trả lời spam bên dưới.
  - **Bình luận #2 & #4:** có hộp **`Synapse AI`** trả lời gọn gàng **không chứa mã tài liệu nội bộ (`[KB...]`)**; riêng bình luận #4 hiển thị thêm nút **`Mở Chat riêng với hỗ trợ`**.
  - **Card ABSA v2 trên Trình duyệt B:** `Mẫu số` tăng tương ứng số bình luận công khai mới; câu hỏi #3 **không** làm tăng `Bình luận khen nội dung phim`; câu #2 làm tăng `Âm nhạc` (`+1`) và `Phản ánh lỗi phát` (`-1`).

---

### [ ] Ca 6: Che Spoiler, Sửa bình luận & Xóa bình luận (không đếm trùng, không tính tin đã xóa)
1. Trên **Trình duyệt A** (`Bình luận cộng đồng`):
   - **Che Spoiler khi đăng:** gõ `Đoạn kết nhân vật chính quay xe ở sân ga cuối`, tích vào checkbox **`Bình luận có tiết lộ tình tiết (Spoiler)`** bên dưới ô nhập -> bấm **`Đăng bình luận`** -> F5 tải lại trang kiểm tra bình luận hiển thị khung che *"Bình luận này có chứa tình tiết phim (Spoiler)"* kèm nút **`Bấm để xem`** (bấm thử sẽ mở chữ).
   - **Sửa bình luận #3:** tìm bình luận `"Phim này có hay không mọi người?"`, bấm nút **`Sửa`** ở đáy bình luận -> đổi nội dung thành `Cốt truyện phim này đỉnh thật sự, xem cuốn từ đầu tới cuối` -> bấm **`Lưu sửa`**.
   - **Xóa bình luận Spoiler vừa đăng:** bấm nút **`Xóa`** ngay trên bình luận spoiler đó -> xác nhận bình luận biến mất khỏi danh sách.
2. Tải lại tab **`Xu hướng Phim`** trên **Trình duyệt B**:
- **Kết quả đạt:** Bình luận #3 đã sửa không làm tăng thêm `Mẫu số`, `Cốt truyện` tăng `+1`; bình luận bị **`Xóa`** không còn nằm trong `Mẫu số` của card ABSA v2.

---

### [ ] Ca 7: Báo cáo bình luận & Kiểm duyệt trên Dashboard (`Hàng đợi hỗ trợ -> Báo cáo cộng đồng`)
1. Trên **Trình duyệt A**, tại một bình luận công khai trên `/phim?film=FILM002`, bấm nút **`Báo cáo`** -> ở ô chọn **`Chọn lý do`** hiện ra ngay bên cạnh, chọn **`Tiết lộ nội dung`** (hoặc **`Spam`**).
2. Sang **Trình duyệt B** (Operator):
   - Menu trái bấm **`Hàng đợi hỗ trợ`**.
   - Ở hàng tab trên cùng (cạnh `Hàng đợi CSKH`), bấm tab **`Báo cáo cộng đồng`**.
   - Tìm bình luận vừa bị báo cáo -> thử bấm **`Che Spoiler`** (hoặc **`Gỡ bình luận`** nếu muốn xóa hẳn).
3. Quay lại **Trình duyệt A** (`F5` hoặc chờ 3 giây làm mới):
- **Kết quả đạt:** Nếu bấm **`Che Spoiler`**, bình luận trên `/phim` tự động chuyển sang khung che spoiler; nếu bấm **`Gỡ bình luận`**, bình luận biến mất khỏi `/phim` và bị loại khỏi `Mẫu số` ABSA.

---

### [ ] Ca 8: Luồng CSKH 2 chiều (`Chat riêng với hỗ trợ` <-> `Hàng đợi CSKH`)
1. Trên **Trình duyệt A** (`/phim?film=FILM002`):
   - Dưới mục `Thảo luận về phim`, bấm tab **`Chat riêng với hỗ trợ`**.
   - Nhập vào ô **`Nhập câu hỏi riêng gửi bộ phận CSKH…`**:
     `App lỗi V502 bực quá, mình muốn hoàn tiền gói tháng này`
   - Bấm nút **`Gửi hỗ trợ riêng`**.
2. Kiểm tra trên **Trình duyệt B** (Operator):
   - Vào **`Xu hướng Phim`**: xác nhận `Mẫu số` ABSA v2 **tuyệt đối không đổi** sau tin nhắn hỗ trợ riêng này.
   - Vào **`Hàng đợi hỗ trợ`** -> giữ tab **`Hàng đợi CSKH`** -> tìm phiếu chứa câu *"App lỗi V502 bực quá, mình muốn hoàn tiền gói tháng này"*.
   - Bấm nút **`Sửa câu trả lời`**, nhập phản hồi chính thức của nhân viên:
     `Bộ phận CSKH đã kiểm tra giao dịch của bạn và sẽ hỗ trợ hoàn tiền trong 24 giờ tới.`
   - Bấm **`Lưu bản chỉnh sửa`**.
3. Quay lại **Trình duyệt A** (đang ở tab **`Chat riêng với hỗ trợ`**, đợi 5 giây cho vòng poll tự động hoặc tải lại):
- **Kết quả đạt:** Bên dưới tin nhắn phản hồi tự động ban đầu của `Synapse AI`, khán giả nhìn thấy hộp màu xanh **`NHÂN VIÊN HỖ TRỢ (operator_test01) · ĐÃ PHẢN HỒI`** hiển thị nguyên văn câu trả lời vừa soạn từ Dashboard. *(Nếu đăng nhập bằng tài khoản khác, tab chat riêng của người kia hoàn toàn trống.)*

---

### [ ] Ca 9: Hồ sơ cá nhân & Quản lý phiên cho Viewer
1. Trên **Trình duyệt A**, nhìn lên góc trên bên phải của thanh header đen -> bấm vào nút tên tài khoản **`viewer_test01`** (có biểu tượng người).
2. Trong hộp thoại **`Tài khoản khán giả (@viewer_test01)`**:
   - Nhập dòng mô tả vào ô **Giới thiệu ngắn / Gu phim** (ví dụ: `Mê phim tâm lý và hình sự cuối tuần`) -> bấm **`Lưu thông tin`**.
   - Kiểm tra phần **Phiên đang đăng nhập (...)** hiển thị đúng thiết bị hiện tại.
- **Kết quả đạt:** Lưu thành công (toast thông báo *Đã cập nhật thông tin tài khoản*), đóng và mở lại vẫn còn thông tin; đồng thời viewer không thấy hay sửa được cấu hình key Gemini của Operator.

---

### [ ] Ca 10: Kiểm thử Crash / Restart Persistence của hàng đợi `absa_jobs`
1. Tại **Terminal 2** (Uvicorn), nhấn `Ctrl + C` để tắt backend.
2. Tại **Terminal 4**, kiểm tra trạng thái job và giả lập 1 job bị treo ở `'processing'` lúc server sập:
   ```powershell
   .\.venv\Scripts\python -c "import sqlite3; db=sqlite3.connect('tmp/react-dashboard.sqlite3'); print(db.execute('SELECT status, COUNT(*) FROM absa_jobs GROUP BY status').fetchall())"
   .\.venv\Scripts\python -c "import sqlite3; db=sqlite3.connect('tmp/react-dashboard.sqlite3'); row=db.execute('SELECT message_id, content_version FROM absa_jobs ORDER BY job_id DESC LIMIT 1').fetchone(); print('Target:', row); db.execute(\"UPDATE absa_jobs SET status='processing' WHERE message_id=? AND content_version=?\", row); db.execute(\"UPDATE comment_sentiment_analyses SET status='pending', routing='queued' WHERE message_id=?\", (row[0],)); db.commit()"
   ```
3. Khởi động lại **Terminal 2** bằng lệnh `uvicorn ... --env-file .env --host localhost --port 8000`, đợi 2 giây rồi kiểm tra lại:
   ```powershell
   .\.venv\Scripts\python -c "import sqlite3; db=sqlite3.connect('tmp/react-dashboard.sqlite3'); print(db.execute('SELECT status, COUNT(*) FROM absa_jobs GROUP BY status').fetchall())"
   ```
- **Kết quả đạt:** `recover_absa_jobs` lúc khởi động tự trả job `'processing'` về `'queued'`, worker xử lý xong về **`'done'`**.

---

## Phần D — Kiểm thử Active Learning & Khóa chống ghi đè trên Dashboard

### [ ] Ca 11: Đưa câu mơ hồ vào hàng đợi & Operator xác nhận/sửa nhãn
1. Trên **Trình duyệt A** (`/phim?film=FILM002`, tab **`Bình luận cộng đồng`**, đảm bảo **không** đang bấm *Trả lời* câu nào):
   - Gõ `Cái đó thì sao nhỉ?` -> bấm **`Đăng bình luận`**.
2. Trên **Trình duyệt B**:
   - Vào menu trái **`Xu hướng Phim`**, cuộn tới cuối card `Phân tích khía cạnh & Trải nghiệm phát (ABSA v2)` đến mục **`Active Learning & Hàng đợi ABSA`** (đợi ~2 giây hoặc F5).
   - Thấy dòng `"Cái đó thì sao nhỉ?"` (`uncertain`) trong danh sách chờ duyệt.
   - Bấm nút **`Xác nhận nhãn`** (hoặc thử bấm **`Lỗi phát (-)`** / **`Khen phim (+)`** với một câu nhận xét thực sự).
- **Kết quả đạt:** Dòng vừa duyệt biến khỏi danh sách chờ (`human_verified = 1`), số liệu card ABSA cập nhật ngay.

### [ ] Ca 12: Kiểm tra khóa bảo vệ `human_verified = 1` trước Reprocess
Mở **Terminal 4** tại thư mục gốc repo, đăng nhập lấy token Operator và gọi `POST /api/analytics/absa/reprocess`:
```powershell
$login = Invoke-RestMethod -Method POST http://localhost:8000/api/auth/login -ContentType "application/json" -Body '{"username":"operator_test01@synapse.local","password":"OperatorTest123!"}'
$h = @{ Authorization = "Bearer $($login.token)" }
Invoke-RestMethod -Method POST http://localhost:8000/api/analytics/absa/reprocess -Headers $h -ContentType "application/json" -Body '{"film_id":"FILM002","only_pending":false,"allow_llm":false}'
Invoke-RestMethod -Method GET "http://localhost:8000/api/analytics/absa/active-learning?film_id=FILM002" -Headers $h
```
- **Kết quả đạt:** Bản ghi vừa duyệt tay ở Ca 11 giữ nguyên `routing = "human_corrected"` và `human_verified = 1`, không bị model tự động ghi đè ở cùng `content_version`.

### [ ] Ca 13: Xuất Active Learning & đối chiếu Hỏi đáp Xu hướng Phim
1. Trên **Trình duyệt B** (tab **`Xu hướng Phim`** -> mục **`Active Learning & Hàng đợi ABSA`**), bấm nút **`Xuất Active Learning (.jsonl)`** -> trình duyệt tải xuống file `active-learning-absa.jsonl`.
2. Trên thanh menu trái, bấm **`Hội thoại`** -> bấm **`+`** (*Tạo hội thoại mới*) -> ở đáy khung chat bật chế độ **`Giả lập khán giả`** -> gõ:
   `Phim Chuyến Xe Cuối được khán giả khen chê gì?` -> bấm **`Gửi`**.
- **Kết quả đạt:** Câu trả lời AI khớp đúng với tổng số bình luận công khai, lượt khen/chê và lỗi phát đang hiển thị trong card ABSA v2 ở tab `Xu hướng Phim`.

---

## Phần E — Kiểm thử Phòng chiếu Live (`/live`) & Đồng bộ sau mất mạng

### [ ] Ca 14: Xem chung & Tự che Spoiler trong Phòng chiếu Live
1. Trên **Trình duyệt A** (`/phim`), bấm nút **`Phòng chiếu Live`** trên thanh header -> chọn phòng **`Công chiếu cộng đồng: Chuyến Xe Cuối`** (`FILM002`).
2. Trên **Trình duyệt B** (Dashboard), bấm link **`Phòng Live`** ngay trên thanh top bar cạnh dòng *Trang phim* -> chọn cùng phòng `Công chiếu cộng đồng: Chuyến Xe Cuối`.
3. Ở Trình duyệt A, gõ vào ô **`Nhắn với tư cách @viewer_test01...`**:
   - Tin 1: `Âm thanh và ánh sáng mở đầu đẹp quá mọi người ơi!` -> bấm nút gửi (biểu tượng máy bay giấy).
   - Tin 2 (kích hoạt lọc spoiler tự động): `Đoạn kết thủ phạm là ông tài xế nha` -> bấm gửi.
- **Kết quả đạt:** Cả hai trình duyệt cùng hiển thị video phòng chiếu và nhận tin #1 tức thời qua WebSocket (`Trực tuyến`); tin #2 tự động bị che dưới khung **`Tin nghi vấn tiết lộ nội dung`** (bấm **`Xem`** mới hiện nội dung).

### [ ] Ca 15: Điều phối Phòng Live (Gửi chậm, Ghim tin, Xóa tin & Tự bù tin sau mất mạng)
1. Trên **Trình duyệt B** (Operator đang ở cùng phòng Live):
   - Ở góc trên khung chat phòng chiếu, chọn dropdown tốc độ thành **`Chậm 5s`**.
   - Di chuột / nhìn bên dưới Tin 1 của `viewer_test01`, bấm **`Ghim`** -> banner tin ghim xuất hiện cố định ở đầu khung chat.
2. Trên **Trình duyệt A**, thử gửi liên tiếp 2 tin nhắn cách nhau 1 giây:
   - **Kết quả đạt:** Tin đầu gửi thành công, nút gửi hiện bộ đếm ngược **`5s`** (nếu gửi qua API trong thời gian chờ sẽ nhận HTTP `429`), hết 5s mới gửi tiếp được.
3. Thử tắt Wi-Fi / chọn **Offline** trong DevTools Network của **Trình duyệt A** khoảng 5 giây, trong lúc đó **Trình duyệt B** gửi thêm 1 tin nhắn mới `Cả rạp chuẩn bị qua đoạn cao trào nhé!`, rồi bật **Online** lại cho **Trình duyệt A**:
   - **Kết quả đạt:** Trạng thái `Đang nối lại…` quay về `Trực tuyến` và trình duyệt tự bù tin nhắn bị lỡ kèm thông báo *Đã tự đồng bộ 1 tin nhắn sau khi nối lại*.

---

## Phần F — Kiểm thử Dữ liệu Thật, Gold Batch 150 câu & Vòng lặp Train

Chạy ở **Terminal 4** (không phụ thuộc trình duyệt):

### [ ] Ca 16: Kéo bình luận App Store VN & kiểm tra guard YouTube API
```powershell
.\.venv\Scripts\python -m services.streaming.real_comments appstore --max-pages 1 --out tmp/sentiment-pilot/test-appstore-1p.jsonl
.\.venv\Scripts\python -m services.streaming.real_comments youtube --video-id dQw4w9WgXcQ --out tmp/sentiment-pilot/test-yt.jsonl
```
- **Kết quả đạt:** `appstore` kéo ~150–200 bình luận thật từ FPT Play / VieON / TV360 / Galaxy Play; `youtube` báo rõ thông báo bật `YouTube Data API v3` nếu `YOUTUBE_API_KEY` chưa cấp quyền.

### [ ] Ca 17: Duyệt thử trên `review-sentiment.html` & chấm điểm `gold-eval`
1. Mở [review-sentiment.html](../scripts/review-sentiment.html) bằng Chrome hoặc Edge.
2. Chọn **Lô bình luận (.json)** -> [gold-batch-150.json](../tmp/sentiment-pilot/gold-batch-150.json), điền Tên người duyệt `Tung`.
3. Mở **Gợi ý AI cho lô huấn luyện** -> nạp [gold-draft-150.json](../tmp/sentiment-pilot/gold-draft-150.json) -> bấm **Xem và sửa gợi ý cho câu này** -> duyệt **5–10 câu** -> bấm **Tải bản duyệt đã lưu** (vd lưu thành `tmp/sentiment-pilot/tung-gold-sample.json`).
4. Chạy chấm thử:
   ```powershell
   .\.venv\Scripts\python -m services.streaming.real_comments gold-eval --gold tmp/sentiment-pilot/tung-gold-sample.json --model-dir tmp/sentiment-models/visobert-absa-v2 --allow-single-reviewer
   ```
- **Kết quả đạt:** Trả về JSON điểm `n_records`, `film6_mean_polarity_macro_f1`, `synapse_any_film_praise`, `intents`, `aspects`.

### [ ] Ca 18: Nạp dữ liệu Active Learning vào `sentiment_corpus.py` (`ViSoBERT v3` loop)
```powershell
.\.venv\Scripts\python -m services.streaming.real_comments active-export --db tmp/react-dashboard.sqlite3 --out tmp/sentiment-pilot/test-active-export.jsonl
$csv = "tmp/sentiment-data/2ceae3b15ece8f9a6c24f7b73465d940b0f8ce18/final_dataset.csv"
.\.venv\Scripts\python -m services.streaming.sentiment_corpus --vimovie $csv --pilot tmp/sentiment-pilot/tung-codex-100.json --extra-pilot tmp/sentiment-pilot/btc-expand-v2.jsonl --authored data/sentiment/synapse_authored_v1.jsonl --extra-authored data/sentiment/synapse_authored_v2.jsonl --extra-active tmp/sentiment-pilot/test-active-export.jsonl --group-btc-by-core --out tmp/sentiment-pilot/test-corpus-v3.jsonl
```
- **Kết quả đạt:** Ghép thành công không lỗi schema hay trùng ID; thống kê in ra có khóa `active_learning`.

---

## Phần G — Bộ Test Tự Động & Vệ sinh Git Cuối cùng

Sau khi kết thúc test tay, khôi phục DB backup nếu muốn (`Move-Item tmp/react-dashboard.sqlite3.bak tmp/react-dashboard.sqlite3 -Force`), và chạy kiểm tra tự động:

```powershell
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = "1"
.\.venv\Scripts\python -m unittest discover -s tests -v
cd apps/dashboard; npm.cmd run lint; npm.cmd run build; cd ../..
git status --short
```
- **Tiêu chí đạt:**
  - `unittest` đạt toàn bộ (`77/77` OK).
  - `npm.cmd run build` thành công không lỗi TypeScript/Vite.
  - `git status --short` không chứa `.env`, API key hay thư mục `tmp/`.
