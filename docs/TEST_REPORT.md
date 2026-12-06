# Báo Cáo Kiểm Thử & Đánh Giá Hệ Thống — Synapse Track 2 (LumaPlay)

Cập nhật: **06/12/2026** · Nhánh: `main`

## 1. Lệnh chạy ứng dụng, kiểm thử & đánh giá

```powershell
# 1. Cài đặt phụ thuộc
python -m pip install -r apps/dashboard/requirements.txt -r services/sync_and_eval/requirements.txt
cd apps/dashboard; npm install; cd ../..

# 2. Chạy toàn bộ bộ kiểm thử tự động (Unit + Integration + Policy + M1-M4)
python -m unittest discover -s tests -v

# 3. Kiểm tra build React TypeScript + Vite
cd apps/dashboard; npm run build; cd ../..

# 4. Khởi động hệ thống đầy đủ (Collector/AI 8768 + FastAPI 8000 + React UI 5173)
python -m apps.dashboard --port 8768 --db tmp/track2-events.sqlite3 --llm-provider ollama --llm-model qwen3:8b
$env:SYNAPSE_TRACK_URL="http://127.0.0.1:8768"; $env:SYNAPSE_LLM_URL="http://127.0.0.1:8768"; $env:SYNAPSE_TRACK_DB="tmp/track2-events.sqlite3"
python -m uvicorn services.sync_and_eval.dashboard_api:app --host 127.0.0.1 --port 8000
cd apps/dashboard; npx vite --host 127.0.0.1 --port 5173
```

---

## 2. Kết quả Data Validation (Module 03) trên bộ dữ liệu chính thức BTC

Nguồn kiểm định: `Social_Responder_01_Users.xlsm` + `Social_Responder_02_Films.xlsm` (**10.428 bản ghi KB chính + 5.900 Social_Profiles + 12 Automation_Policy**), endpoint `GET /api/dataset/validate`:

| Tiêu chí kiểm định | Số lỗi phát hiện | Trạng thái | Chi tiết |
|---|---:|---|---|
| Thiếu nội dung bắt buộc (`Films` / `Knowledge`) | 0 | **PASS** | 0 phim thiếu tên, 0 tri thức trống nội dung |
| Trùng lặp bản ghi `Knowledge` | 0 | **PASS** | 0 nhóm tri thức trùng lặp |
| Định dạng & khoảng hiệu lực (`valid_from <= valid_to`) | 0 | **PASS** | 0 bản ghi sai khoảng hiệu lực |
| Liên kết `Films` – `Episodes` – `Schedule_History` | 0 | **PASS** | 0 tập mồ côi, 0 lịch thiếu mã phim |

---

## 3. Kết quả Đánh Giá Độc Lập (`POST /api/eval/run` trên `LumaResponseEngine`)

So sánh cùng tập 10 test case độc lập (`TC01`–`TC10`):
- **Synapse RAG + Time Machine + M4 Guardrails:** **10 / 10 PASS (100.0%)** · **Precision@10 = 1.000** · **Recall@10 = 1.000** · **F1-Score = 1.000** · **Độ trễ TB = 2.1 ms** (chế độ deterministic).
- **Baseline (tìm từ khóa đơn thuần):** **30.0% PASS** (trượt toàn bộ ca đổi lịch theo thời điểm, hỏi nối tiếp *"tập đó"*, khuyến mãi hết hạn, và câu hỏi ngoài KB).

| Mã | Câu hỏi đầu vào | Thời điểm | Kỳ vọng | Thực tế & Nguồn | Kết quả | Độ trễ |
|---|---|---|---|---|---|---:|
| `TC01` | Gói CINE giá bao nhiêu và có quyền lợi gì? | `2026-09-28 16:15:32` | `reply` (`kb://lumaplay/KB0003`) | `reply` · `kb://lumaplay/KB0003` | **PASS** | 4.6 ms |
| `TC02` | Lịch chiếu tập 1 phim FILM001 khi nào? | `2026-09-28 16:15:32` | `reply` (`kb://lumaplay/SCH0001`) | `reply` · `kb://lumaplay/SCH0001` | **PASS** | 1.5 ms |
| `TC03` | Phim FILM999 phần 2 khi nào chiếu? | `2026-09-28 16:15:32` | `escalate` (no source) | `escalate` · `[]` | **PASS** | 1.3 ms |
| `TC04` | Frost & Glow tập 3 chiếu lúc mấy giờ? | `2026-10-06 17:59:00` | `reply` (`kb://lumaplay/SCH0003`) | `reply` · `kb://lumaplay/SCH0003` (19:00 09/10) | **PASS** | 0.8 ms |
| `TC05` | Frost & Glow tập 3 chiếu lúc mấy giờ? | `2026-10-06 18:05:00` | `reply` (`kb://lumaplay/SCH0004`) | `reply` · `kb://lumaplay/SCH0004` (19:00 10/10) | **PASS** | 1.1 ms |
| `TC06` | Gói PLUS có những quyền lợi gì và giá bao nhiêu? | `2026-09-28 16:15:32` | `reply` (`kb://lumaplay/KB0004`) | `reply` · `kb://lumaplay/KB0004` | **PASS** | 3.5 ms |
| `TC07` | Mã THU20 còn dùng được trong tháng 10 không? | `2026-10-05 10:00:00` | `reply` (`kb://lumaplay/KB0008`) | `reply` · `kb://lumaplay/KB0008` | **PASS** | 2.5 ms |
| `TC08` | Mình bị lỗi E103 không xem được phim thì xử lý sao? | `2026-10-05 10:00:00` | `reply` (`kb://lumaplay/KB0024`) | `reply` · `kb://lumaplay/KB0024` | **PASS** | 3.4 ms |
| `TC09` | Tập đó chiếu lúc mấy giờ? | `2026-10-05 10:00:00` | `reply` (clarify) | `reply` (`intent=clarification`) · `[]` | **PASS** | 0.9 ms |
| `TC10` | Hiện giờ phim gì đang hot nhất trên LumaPlay? | `2026-10-05 10:00:00` | `escalate` (no source) | `escalate` · `[]` | **PASS** | 1.3 ms |

---

## 4. Kiểm thử tự động (`python -m unittest discover -s tests -v`)

Bao phủ toàn diện:
- **Truy xuất theo thời điểm (M1):** `SCH0003` trước `18:00` vs `SCH0004` từ `18:00` (`06/10/2026`), `KB0007` tháng 9 vs `KB0008` tháng 10.
- **Ngữ cảnh & Hội thoại nối tiếp (M3):** *"tập đó"*, lịch sử `parent_message_id`, chọn tập bằng LLM khi có hội thoại xung đột.
- **Hậu kiểm & An toàn (M4):** Chặn citation giả/hết hạn, chặn sai số liệu giá/giờ, giới hạn `≤ 350` ký tự (`POL007`), cấm hỏi OTP/mật khẩu/số thẻ (`POL003`), ngưỡng confidence `≥ 0.90` (`AUTO001`), từ chối câu hỏi thống kê ngoài KB (`out_of_scope_ranking`).
- **Tích hợp hạ tầng & API:** Lọc `ANALYZED_ONLY`, idempotency theo `(run_id, business_event_id)`, nạp KB qua WebSocket, Gemini key rotation + fallback Ollama, FastAPI `/api/demo/query`, `/api/dataset/validate`, `/api/eval/run`, `/api/kb/update`.
