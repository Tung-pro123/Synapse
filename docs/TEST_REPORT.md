# Báo Cáo Kiểm Thử & Đánh Giá Hệ Thống — Synapse Track 2 (LumaPlay)

Cập nhật: **06/12/2026** · Nhánh: `main`

## 1. Lệnh chạy ứng dụng, kiểm thử & đánh giá

```powershell
# 1. Cài đặt phụ thuộc
python -m pip install -r apps/dashboard/requirements.txt -r services/sync_and_eval/requirements.txt
cd apps/dashboard; npm install; cd ../..

# 2. Chạy toàn bộ bộ kiểm thử tự động (Unit + Integration + Regression)
python -m unittest discover -s tests -v

# 3. Chạy CLI đánh giá độc lập (System M1-M4 vs Baseline BM25 thuần)
python -m services.sync_and_eval.evaluation --testset core_v1 --testset policy_v1 --engine deterministic --report docs/eval_report_latest.md --min-pass-rate 0.8
python -m services.sync_and_eval.evaluation --testset core_v1 --testset policy_v1 --engine ollama --min-pass-rate 0.7

# 4. Kiểm tra build React TypeScript + Vite
cd apps/dashboard; npm run build; cd ../..

# 5. Khởi động hệ thống đầy đủ (Ollama 11434 + Collector/AI 8768 + FastAPI 8000 + React UI 5173)
ollama serve
python -m apps.dashboard --port 8768 --db tmp/track2-events.sqlite3 --llm-provider ollama --llm-model qwen3:8b
$env:SYNAPSE_TRACK_URL="http://127.0.0.1:8768"; $env:SYNAPSE_LLM_URL="http://127.0.0.1:8768"; $env:SYNAPSE_TRACK_DB="tmp/track2-events.sqlite3"
python -m uvicorn services.sync_and_eval.dashboard_api:app --host 127.0.0.1 --port 8000
cd apps/dashboard; npx vite --host 127.0.0.1 --port 5173
```

---

## 2. Kết quả Data Validation (Module 03 — 9 tiêu chí)

Nguồn kiểm định: `Social_Responder_01_Users.xlsm` + `Social_Responder_02_Films.xlsm` (**10.428 bản ghi KB chính + 5.900 Social_Profiles**), endpoint `GET /api/dataset/validate`:

| Tiêu chí kiểm định | Mã check | Trạng thái | Ghi chú |
|---|---|---|---|
| Thiếu trường bắt buộc (`Films` / `Episodes` / `Schedule` / `Knowledge`) | `missing_fields` | **PASS** | 0 lỗi, có mẫu `samples` truy vết |
| Trùng lặp bản ghi `Knowledge` (cùng tiêu đề/phim/ngày) | `duplicate_entries` | **PASS** | 0 nhóm trùng |
| Trùng lặp mã định danh chính (`film_id` / `episode_id` / `schedule_id` / `source_id`) | `duplicate_ids` | **PASS** | 0 mã định danh trùng |
| Định dạng mã phim (`^FILM\d{3}$`) & số tập hợp lệ | `id_format` | **PASS** | 540/540 mã phim & toàn bộ số tập hợp lệ |
| Định dạng ngày giờ hiệu lực & phát sóng (ISO / VN datetime) | `datetime_format` | **PASS** | 0 bản ghi sai định dạng |
| Khoảng hiệu lực `Knowledge` (`valid_from <= valid_to`) | `time_windows` | **PASS** | 0 bản ghi sai khoảng hiệu lực |
| Khoảng hiệu lực `Schedule_History` (`valid_from <= valid_to`) | `schedule_time_windows` | **PASS** | 0 lịch sai khoảng hiệu lực |
| Liên kết toàn vẹn `Films` – `Episodes` – `Schedule_History` | `referential_integrity` | **PASS** | 0 tập/lịch mồ côi |
| Chống trùng lặp luồng sự kiện social (`DUPLICATE_IGNORED`) | `stream_duplicates` | **INFO** | Đếm số bản tin phát lại đã chặn trên luồng WebSocket |

---

## 3. Kết quả Đánh Giá Độc Lập (`data/eval/` · System M1-M4 vs Baseline BM25 thuần)

Phương pháp tính:
- **Baseline thật:** Truy vấn BM25 thuần (`bm25_rank_cached`) trên bảng tri thức/QA không lọc thời điểm, không M3 lịch sử, không M4 verifier.
- **Precision@10:** Tính theo số nguồn thực sự truy xuất trong top-10 (`|top_k ∩ relevant| / len(top_k)`).
- **Recall@10 & F1:** Macro-average trên các ca có nguồn tham chiếu kỳ vọng.

### 3.1 Cấu hình `deterministic` (Rule + Time-Filtered RAG + M4 Verifier)

| Tập test | Hệ thống | Pass / Total | Pass Rate | Precision@10 | Recall@10 | F1-Score | Avg Latency | P95 Latency |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `core_v1` | **Synapse M1-M4** | **10/10** | **100.0%** | **0.657** | **1.000** | **0.793** | 1.6 ms | 2.8 ms |
| `core_v1` | Baseline (BM25 thuần) | 4/10 | 40.0% | 0.057 | 0.571 | 0.104 | 0.8 ms | 1.4 ms |
| `policy_v1` | **Synapse M1-M4** | **10/10** | **100.0%** | **0.800** | **1.000** | **0.889** | 1.6 ms | 2.1 ms |
| `policy_v1` | Baseline (BM25 thuần) | 2/10 | 20.0% | 0.050 | 0.500 | 0.091 | 0.8 ms | 1.1 ms |

### 3.2 Cấu hình `ollama` (`qwen3:8b` qua `ollama serve` local)

| Tập test | Hệ thống | Pass / Total | Pass Rate | Precision@10 | Recall@10 | F1-Score | Avg Latency | P95 Latency | Ca cần lưu ý |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| `core_v1` | **Synapse + Ollama `qwen3:8b`** | **9/10** | **90.0%** | **0.657** | **1.000** | **0.793** | 1362.5 ms | 2183.7 ms | `TC04`: Verifier M4 chặn nháp Ollama sai quy tắc & fallback an toàn sang `escalate` |
| `policy_v1` | **Synapse + Ollama `qwen3:8b`** | **9/10** | **90.0%** | **0.800** | **1.000** | **0.889** | 531.5 ms | 1788.3 ms | `TP09`: Trích đúng `SCH0001` nhưng LLM diễn giải `official_app` thành tiếng Việt nên trượt khớp chuỗi từ khóa cứng |

Báo cáo chi tiết từng test case được sinh tự động tại [docs/eval_report_latest.md](eval_report_latest.md).

---

## 4. Kiểm thử tự động (`python -m unittest discover -s tests -v`)

Kết quả chạy toàn bộ suite: **33 tests — 32 PASS, 0 FAIL, 0 ERROR, 1 skipped** (`test_kafka_outbox_is_durable_and_result_is_idempotent`, skip khi môi trường host không cài `confluent_kafka` trong `services/streaming/requirements.txt`).

Các nhóm kiểm thử chính:
- `tests/test_ai_engine.py` (17 tests): M1 time-travel (`SCH0003` vs `SCH0004`, `KB0007` vs `KB0008`), M3 multi-turn + `POL010` clarify citation, M4 verifier (7 kiểm tra), Ollama provider & Gemini key rotation, out-of-scope ranking abstention.
- `tests/test_module_api.py` (4 tests): `retrieval_metrics` tính tay, `mask_pii` (dương tính email/SĐT/CCCD/số thẻ & âm tính giá `79.000`, `129.000đ`, `09/10/2026`, `FILM001`, `MSG007731`), `/api/eval/run` với custom cases & baseline thật, `/api/kb/update` -> `/api/demo/query`, `/api/dataset/validate` (≥ 9 checks kèm `samples`), `/api/analytics/overview`, `/api/reports/export` (`.xlsx` 2 sheet `Tong quan` / `Chi tiet` & `.csv` UTF-8 BOM), và hồi quy `core_v1`.
- `tests/test_dashboard_api.py`, `tests/test_pipeline.py`, `tests/test_class_metrics.py`, `tests/test_faq_submission.py`, `tests/test_track_receiver.py`: Tích hợp API, outbox/DLQ/idempotency & WebSocket.
