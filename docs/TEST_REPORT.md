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

Sau khi tối ưu prompt (loại bỏ `source_id: POLxxx` khỏi `brand_policies`, hướng dẫn rõ `confidence >= 0.90` theo `AUTO001`) và bổ sung từ khóa spam/security/legal trong `_detect_intent`:

| Tập test | Hệ thống | Pass / Total | Pass Rate | Precision@10 | Recall@10 | F1-Score | Avg Latency | P95 Latency | Ca cần lưu ý |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| `core_v1` | **Synapse + Ollama `qwen3:8b`** | **10/10** | **100.0%** | **0.657** | **1.000** | **0.793** | 1337.9 ms | 2093.6 ms | Toàn bộ 10/10 ca (gồm `TC04`) đều vượt hậu kiểm M4 |
| `policy_v1` | **Synapse + Ollama `qwen3:8b`** | **9/10** | **90.0%** | **0.800** | **1.000** | **0.889** | 530.3 ms | 1777.1 ms | `TP09`: Trích đúng `SCH0001` nhưng LLM diễn giải `official_app` thành tiếng Việt nên trượt khớp chuỗi từ khóa cứng |

Kiểm tra hồi quy trên mẫu **25 bản tin BTC thực tế từng bị M4 loại trước đó**: **23/25 ca (92.0%) đã vượt qua hậu kiểm M4** (`8` ca được định tuyến trực tiếp qua rule `policy_*`, chỉ còn `2` ca cần escalate an toàn).

### 3.3 Nâng cấp M1 Hybrid Search (BM25 + `nomic-embed-text:latest` RRF)

- **Kiến trúc:** Giữ nguyên 100% lookup có cấu trúc cho `film_id`, `episode_id`, `Schedule_History`, lọc hiệu lực M1 và hậu kiểm M4; nâng cấp kho `general_and_qa_index` (`kb_knowledge` tổng quát + `qa`) sang **Hybrid BM25 + Semantic Vector (RRF)** dùng `OllamaEmbeddingClient` thuần Python (`urllib.request`, `nomic-embed-text:latest`, `dim=768`), ngưỡng `min_cosine = 0.72`, cache đĩa `tmp/kb_embeddings_cache.json` theo SHA-256 nội dung + tên model, và tự động fallback mượt về `bm25_only` khi offline / chế độ `deterministic`.
- **Truy vết & Guard:** Ghi rõ `retrieval_mode` (`hybrid_bm25_vector` hoặc `bm25_only`), `bm25_score`, `vector_score` trong `trace.retrieval`; giữ nguyên guard theo gói (`FREE`, `CINE`, `PLUS`, `PREMIUM`, `VIP`), mã lỗi (`E103`, `V502`) và mã khuyến mãi (`THU20`).
- **Kết quả đánh giá sau nâng cấp Hybrid Search (kết hợp domain-gating `bfdbe18`):**
  - `core_v1` (`deterministic`): **10/10 PASS (100.0%)** · `P@10 = 0.586`, `R@10 = 1.000`, `F1 = 0.739` (vs Baseline BM25 thuần: `3/10 PASS`, `F1 = 0.168`)
  - `policy_v1` (`deterministic`): **10/10 PASS (100.0%)** · `P@10 = 0.675`, `R@10 = 1.000`, `F1 = 0.806` (vs Baseline BM25 thuần: `1/10 PASS`, `F1 = 0.045`)
  - `core_v1` (`ollama` `qwen3:8b` + `nomic-embed-text:latest`): **10/10 PASS (100.0%)** · `F1 = 0.739` · `avg = 1275.3 ms`
  - `policy_v1` (`ollama` `qwen3:8b` + `nomic-embed-text:latest`): **8/10 PASS (80.0%)** · `F1 = 0.806` · `avg = 472.3 ms` (`TP07` trích `QA-10`, `TP09` diễn giải `official_app` sang tiếng Việt)
  - **Paraphrase tiếng Việt với `nomic-embed-text:latest`:** *"lên máy bay mất mạng có xem được không?"* → `KB0004` (`Gói PLUS` tải ngoại tuyến); *"gói cao nhất xem chung được mấy màn hình?"* → `KB0005` (`Gói PREMIUM` 4 thiết bị đồng thời), đều ghi nhận `retrieval_mode = hybrid_bm25_vector`.

Báo cáo chi tiết từng test case được sinh tự động tại [docs/eval_report_latest.md](eval_report_latest.md).

---

## 4. Kiểm thử tự động (`python -m unittest discover -s tests -v`)

Kết quả chạy toàn bộ suite: **47 tests — 46 PASS, 0 FAIL, 0 ERROR, 1 skipped** (`test_kafka_outbox_is_durable_and_result_is_idempotent`, skip khi môi trường host không cài `confluent_kafka` trong `services/streaming/requirements.txt`). Pipeline CI tại `.github/workflows/ci.yml` tự động chạy lại toàn bộ suite này cùng regression eval và `npm run build` trên mỗi push/PR vào `main`.

Các nhóm kiểm thử chính:
- `tests/test_ai_engine.py` (18 tests): M1 time-travel (`SCH0003` vs `SCH0004`, `KB0007` vs `KB0008`), M3 multi-turn + `POL010` clarify citation, M4 verifier (7 kiểm tra), Ollama provider & Gemini key rotation, out-of-scope ranking abstention, phim lẻ (`movie`).
- `tests/test_hybrid_search.py` (3 tests): Mock Ollama `/api/embed` + disk cache + RRF, fallback `/api/embeddings` 404 & fallback offline `bm25_only`, tier guard + chống nhiễu `min_cosine`, dynamic KB upsert, và paraphrase tiếng Việt qua `nomic-embed-text:latest`.
- `tests/test_module_api.py` (5 tests): `retrieval_metrics` tính tay, `mask_pii` (dương tính email/SĐT/CCCD/số thẻ & âm tính giá `79.000`, `129.000đ`, `09/10/2026`, `FILM001`, `MSG007731`), prompt & safety intent check, `/api/eval/run` với custom cases & baseline thật, `/api/kb/update` -> `/api/demo/query`, `/api/dataset/validate` (≥ 9 checks kèm `samples`), `/api/analytics/overview`, `/api/reports/export` (`.xlsx` 2 sheet `Tong quan` / `Chi tiet` & `.csv` UTF-8 BOM), và hồi quy `core_v1`.
- `tests/test_dashboard_api.py`, `tests/test_pipeline.py`, `tests/test_class_metrics.py`, `tests/test_faq_submission.py`, `tests/test_track_receiver.py`: Tích hợp API, outbox/DLQ/idempotency & WebSocket.
