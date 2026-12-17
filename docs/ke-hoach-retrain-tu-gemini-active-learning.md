# Kế hoạch Triển khai Vòng lặp Active Learning & Distillation: Gemini Escalation → Retrain ViSoBERT v3 & RouteLLM v3

> **Mục đích tài liệu:** Đặc tả kỹ thuật chính xác đến từng file, dòng code, schema SQLite, chữ ký hàm và điều kiện nghiệm thu để bất kỳ coding agent/model nào đọc file này có thể triển khai khép kín luồng:
> **Bình luận khó (ví dụ: *"Không thể khen được diễn xuất này"*) → Đẩy lên Gemini (`escalated_selective` / `escalated_routellm`) → CHỈ GHI LOG SNAPSHOT VÀO SQLITE (0ms train) → Gom đủ 1 mẻ lớn → Cronjob ban đêm chạy Offline Batch Retrain 1 lần → Qua cổng kiểm định (Promotion Gate) → Hot-reload vào production.**

> [!IMPORTANT]
> **Nguyên tắc bất biến — TUYỆT ĐỐI KHÔNG TRAIN ONLINE THEO TỪNG CÂU:**
> Fine-tune ViSoBERT trên ~11.000 mẫu tốn vài phút GPU (hoặc hàng chục phút CPU) và dễ gây nhiễu gradient nếu train lắt nhắt từng câu. Hệ thống bắt buộc tách rời **2 luồng độc lập**:
> 1. **Luồng Online (Real-time mỗi khi có bình luận):** Chỉ ghi thêm dòng snapshot vào SQLite (`~0.2ms`), `consumed_by_run_id = NULL`. Không bao giờ gọi PyTorch `backward()` trong luồng web/worker.
> 2. **Luồng Offline Batch (Cronjob / Windows Scheduled Task chạy 02:00 sáng mỗi ngày):** Kiểm tra số mẫu **mới chưa từng train** (`consumed_by_run_id IS NULL`) trong `< 50ms`. Nếu chưa gom đủ mẻ (mặc định **`>= 200` mẫu mới tổng cộng** hoặc **`>= 50` mẫu Gold đã người duyệt**) → **thoát ngay lập tức (`SKIPPED_BATCH_TOO_SMALL`), tốn 0 giây GPU**. Chỉ khi gom đủ 1 cục mới train 1 lần ở tiến trình nền độ ưu tiên thấp (`BelowNormal`) có khóa chống chạy trùng (`retrain.lock`).

---

## 1. Chẩn đoán Hiện trạng Codebase (Đã có gì & Đang thiếu gì?)

### 1.1. Phần đã có sẵn (~40% — Lưu kết quả cuối & xuất JSONL thô)
1. **Lưu nhãn cuối cùng vào SQLite:** Khi `analyze_comment_absa()` (`services/streaming/sentiment_runtime.py:482-528`) đẩy một câu lên Gemini (`routing = "escalated_selective"` hoặc `"escalated_routellm"`), worker `process_next_absa_job()` (`services/sync_and_eval/dashboard_api.py:334-369`) đã lưu nhãn trả về của Gemini vào bảng `comment_sentiment_analyses` (`services/sync_and_eval/db.py:237-259`).
2. **Hàng đợi duyệt tay & Xuất JSONL cơ bản:**
   - `GET /api/analytics/absa/review-queue` (`dashboard_api.py:2510-2572`) đã lọc các dòng `routing IN ('escalated_selective', 'escalated_routellm', 'local_after_llm_fallback')` hoặc `confidence < 0.72` để Operator bấm **Đúng / Sửa** (`PUT /api/analytics/absa/{message_id}`).
   - `export_active_learning_from_db()` (`services/streaming/real_comments.py:503-579`) và `GET /api/analytics/absa/active-learning` (`dashboard_api.py:2742-2749`) đã xuất các dòng `human_verified=1` hoặc `routing IN ('escalated_selective', 'escalated_routellm')` ra định dạng corpus JSONL.
   - `services/streaming/sentiment_corpus.py:106-128` đã có tham số `--extra-active` để đọc file JSONL đó.

### 1.2. 5 Lỗ hổng Kỹ thuật Cốt lõi Đang Thiếu (~60% — Bắt buộc phải làm để retrain đúng)

| # | Lỗ hổng trong code hiện tại | Vị trí chính xác | Hậu quả nếu không sửa |
|---|---|---|---|
| **G1** | **Mất dấu `local_pred` và `teacher_pred` gốc** | `sentiment_runtime.py:517-528`, `db.py:237-259`, `dashboard_api.py:2704-2727` | Khi Gemini trả kết quả, `analyze_comment_absa()` vứt bỏ `local_pred` (xác suất 7 khía cạnh, entropy, margin của ViSoBERT). Khi Operator bấm *Đúng/Sửa*, `upsert_comment_sentiment_analysis()` ghi đè `routing='human_corrected'` và xóa luôn dự đoán ban đầu của Gemini. **Không có bộ ba `(local_pred, teacher_pred, gold_label)` thì không thể huấn luyện lại RouteLLM** (vì RouteLLM học xác suất Gemini sửa được lỗi của ViSoBERT). |
| **G2** | **Đánh đồng nhãn Silver (Gemini chưa duyệt) với nhãn Gold (người đã duyệt) & chưa lọc tin bị gỡ** | `real_comments.py:526-579`, `sentiment_absa.py:172-183` | `export_active_learning_from_db()` chưa loại trừ bình luận `moderation_status = 'removed'`. Quan trọng hơn, `build_training_schedule_rows()` (`sentiment_absa.py:181`) nhân bản mọi dòng `source != 'vimovieabsa'` lên `synapse_oversample = 8` lần như nhau — khiến nhãn Gemini chưa kiểm chứng có trọng số ngang nhãn người thật duyệt, dễ gây nhiễm lỗi Teacher (confirmation bias). |
| **G3** | **Lỗi phân rổ `_source_bucket` & nguy cơ làm xáo trộn tập `test.jsonl`** | `sentiment_split.py:60-62` | `_source_bucket()` chỉ kiểm tra `{"btc_synthetic", "synapse_authored"}` nên `source="active_learning"` bị rơi nhầm vào rổ `"vimovieabsa"`. Ngoài ra, nếu chia lại toàn bộ corpus từ đầu, tập `test.jsonl` sẽ đổi khác `splits-v2/test.jsonl`, làm mất chuẩn so sánh công bằng giữa `v2` và `v3` và có nguy cơ rò rỉ cùng chuỗi hội thoại (`conversation_id` / `parent_id`). |
| **G4** | **RouteLLM chưa học từ log chuyển tầng thực tế trong SQLite** | `sentiment_router.py:948` | `train_routellm_router()` mới chỉ fit trên tập tĩnh `validation.jsonl`, chưa ăn được các ca thực tế kiểu *"Không thể khen được diễn xuất này"* (nơi ViSoBERT đoán sai/nghi ngờ và Gemini sửa đúng). |
| **G5** | **Chưa có Orchestrator Retrain + Cổng kiểm định (Promotion Gate) + Hot-Swap cache** | Chưa có module `sentiment_retrain.py`; `_CACHED_BUNDLE` tại `sentiment_runtime.py:104` | Chưa có quy trình tự động chạy trọn vòng `Export → Incremental Split → Train ViSoBERT v3 → Train RouteLLM v3 → Kiểm định không tụt F1/Contrast Sets → Đổi model không cần tắt server`. |

---

## 2. Kiến trúc Luồng Khép kín Cần Triển khai

```text
Bình luận mới ("Không thể khen được diễn xuất này")
   │
   ▼
[1] Runtime Inference (sentiment_runtime.py)
   ├─ Chạy Local ViSoBERT -> giữ nguyên snapshot `local_pred` (probs, margins, entropy, opinion/intent)
   ├─ Selective (min_conf < tau) hoặc RouteLLM (p_win >= threshold) quyết định escalate
   └─ Gọi Gemini Teacher -> giữ snapshot `teacher_pred` + `router_score` + `disagreement`
   │
   ▼
[2] Dual-Snapshot Persistence (db.py + dashboard_api.py)
   ├─ Lưu nhãn phục vụ sản phẩm vào `intents_json` / `opinions_json`
   ├─ Lưu BẤT BIẾN (immutable cho cùng `content_version`): `local_pred_json`, `teacher_pred_json`, `initial_routing`, `router_score`
   └─ Khi Operator bấm Đúng/Sửa (`PUT /api/analytics/absa/{id}`): chỉ cập nhật nhãn Gold & `human_verified=1`, TUYỆT ĐỐI KHÔNG xóa `local_pred_json` và `teacher_pred_json`
   │
   ▼
[3] Tiered Dataset Builder & Anti-Leakage Incremental Split (real_comments.py + sentiment_split.py)
   ├─ Tier 1 (GOLD, weight = 1.0, oversample = 8x): `human_verified = 1`
   ├─ Tier 2 (SILVER, weight = 0.35, oversample = 2x): `gemini_escalated` chưa duyệt nhưng đạt chuẩn (span khớp nguyên văn, không bị gỡ moderation, không trùng/rò rỉ với Frozen Test & Contrast Sets)
   └─ Frozen-Eval Incremental Split: Giữ nguyên 100% `splits-v2/test.jsonl` + `sentiment_contrasts.csv` + `gold_eval.jsonl`; chỉ phân bổ ca mới vào `train` (85%) / `validation` (15%) theo cụm hội thoại (`conversation_id`, `parent_id`, `text_key`)
   │
   ▼
[4] Weighted Distillation & Router Retraining (sentiment_absa.py + sentiment_router.py)
   ├─ Fine-tune ViSoBERT v3 với per-sample loss weight (`sample_weight`: Gold=1.0, ViMovieABSA=1.0, Silver=0.35) + post-hoc calibration trên validation
   └─ Huấn luyện RouteLLM v3 trên `(validation_v3 ∪ DB verified paired logs)` với nhãn mục tiêu `y = 1[L(teacher, gold) + margin < L(local, gold)]`
   │
   ▼
[5] Promotion Gate & Atomic Hot-Reload (sentiment_retrain.py + dashboard_api.py)
   ├─ Kiểm tra 4 cổng bắt buộc trên Frozen Test + Contrast Sets + Regression Set (các ca từng phải gọi Gemini)
   └─ Đạt -> cập nhật `active_model_manifest.json` + xóa `_CACHED_BUNDLE` để worker nhận ngay ViSoBERT v3 & RouteLLM v3
```

---

## 3. Kế hoạch Triển khai Chi tiết Từng Task (6 Tasks)

### Task 1 — Lưu bất biến Snapshot `local_pred` & `teacher_pred` trong Runtime và SQLite

**Mục tiêu:** Mọi bình luận đi qua `analyze_comment_absa()` đều giữ lại dự đoán gốc của ViSoBERT và (nếu có gọi LLM) dự đoán gốc của Gemini, không bị mất khi đẩy lên Gemini hay khi người vận hành sửa nhãn.

1. **Sửa `services/streaming/sentiment_runtime.py`:**
   - Tách logic hậu xử lý `local_pred` (dòng `531-561`) thành hàm riêng `_materialize_local_output(raw_text: str, local_pred: dict[str, Any], bundle: dict[str, Any]) -> dict[str, Any]` trả về:
     ```python
     {
         "model_version": bundle["model_version"],
         "status": status,
         "intents": intents_out,
         "opinions": opinions_out,
         "confidence": float(local_pred.get("min_film_aspect_confidence", 0.0)),
         "raw_head": {
             "aspects": local_pred["aspects"],          # gồm label, confidence, probs 4 lớp cho cả 7 aspects
             "intents": local_pred["intents"],
             "intent_probs": local_pred.get("intent_probs", {}),
             "uncertain": bool(local_pred.get("uncertain")),
             "uncertain_prob": float(local_pred.get("uncertain_prob", 0.0)),
             "min_film_aspect_confidence": float(local_pred.get("min_film_aspect_confidence", 0.0)),
         },
     }
     ```
   - Lưu ý hiệu năng: khi `should_escalate == True`, chỉ cần lưu `local_pred` (`raw_head` từ forward pass 1 câu đã chạy sẵn ở dòng `453-458`, **không cần** gọi `_select_clause_evidence_with_model` tốn thêm 1 lần chạy clause nếu Gemini thành công).
   - Trong dictionary trả về của `analyze_comment_absa()` (cả nhánh `escalated_*`, nhánh `local_visobert`, và nhánh `local_after_llm_fallback`), bổ sung thêm 3 trường:
     - `"local_prediction"`: dict `raw_head` ở trên (`None` nếu chạy `fallback_deterministic`).
     - `"teacher_prediction"`: nếu `should_escalate` và `t_res.get("valid")`, lưu `{"provider": resolved_teacher_provider, "model": used_teacher_model, "status": status, "intents": intents, "opinions": opinions}`; ngược lại `None`.
     - `"disagreement"`: `bool` — `True` nếu tập `(aspect, sentiment)` hoặc `intents` của `teacher_prediction` khác với dự đoán top-1 của `local_pred` (ví dụ câu *"Không thể khen được diễn xuất này"*: ViSoBERT đoán `acting: positive` hoặc `none` với conf thấp, Gemini trả `acting: negative` → `disagreement = True`).

2. **Sửa `services/sync_and_eval/db.py` (`SCHEMA_SQL` dòng `237-260` & `init_db` dòng `378-388`):**
   - Thêm 6 cột mới vào `comment_sentiment_analyses` (kèm `ALTER TABLE` tương thích ngược trong `init_db`):
     ```sql
     initial_routing TEXT NOT NULL DEFAULT '',
     router_score REAL,
     local_pred_json TEXT,
     teacher_pred_json TEXT,
     disagreement INTEGER NOT NULL DEFAULT 0,
     consumed_by_run_id TEXT
     ```
   - Tạo bảng sổ cái quản lý các đợt Batch Retrain (`absa_retrain_runs`) để Cronjob theo dõi watermark, chống train lặp lại trên dữ liệu cũ:
     ```sql
     CREATE TABLE IF NOT EXISTS absa_retrain_runs (
         run_id TEXT PRIMARY KEY,
         started_at TEXT NOT NULL,
         finished_at TEXT,
         status TEXT NOT NULL CHECK(status IN ('running', 'skipped', 'rejected', 'promoted', 'failed')),
         unconsumed_gold_count INTEGER NOT NULL DEFAULT 0,
         unconsumed_silver_count INTEGER NOT NULL DEFAULT 0,
         candidate_model_dir TEXT,
         candidate_router_path TEXT,
         metrics_json TEXT NOT NULL DEFAULT '{}',
         reason TEXT NOT NULL DEFAULT ''
     );
     ```
   - Tạo thêm index phục vụ đếm nhanh số mẫu chưa gom mẻ (`< 5ms`):
     ```sql
     CREATE INDEX IF NOT EXISTS idx_comment_absa_al_batch
     ON comment_sentiment_analyses(consumed_by_run_id, human_verified, routing, status);
     ```

3. **Sửa `upsert_comment_sentiment_analysis()` và `correct_absa_prediction()` trong `services/sync_and_eval/dashboard_api.py`:**
   - Mở rộng tham số tùy chọn cho `upsert_comment_sentiment_analysis()`:
     `router_score: float | None = None`, `local_pred: dict[str, Any] | None = None`, `teacher_pred: dict[str, Any] | None = None`, `disagreement: bool = False`.
   - **Quy tắc bất biến trong câu SQL `ON CONFLICT(message_id) DO UPDATE`:**
     - Khi `excluded.content_version > comment_sentiment_analyses.content_version` (khán giả sửa nội dung bình luận sang phiên bản mới): cập nhật mới toàn bộ `initial_routing`, `router_score`, `local_pred_json`, `teacher_pred_json`, `disagreement` và đặt lại `consumed_by_run_id = NULL` (để phiên bản nội dung mới được gom vào mẻ sau).
     - Khi `excluded.human_verified = 1` và `excluded.content_version == comment_sentiment_analyses.content_version` (Operator bấm *Đúng* hoặc *Sửa* trên Dashboard): **GIỮ NGUYÊN** `COALESCE(comment_sentiment_analyses.local_pred_json, excluded.local_pred_json)`, `COALESCE(comment_sentiment_analyses.teacher_pred_json, excluded.teacher_pred_json)`, `COALESCE(NULLIF(comment_sentiment_analyses.initial_routing, ''), excluded.routing)`, `COALESCE(comment_sentiment_analyses.router_score, excluded.router_score)`; đồng thời nếu dòng này trước đó mới chỉ được train ở mức Silver mà nay được người duyệt nâng lên Gold thì đặt lại `consumed_by_run_id = NULL` để mẻ tới học lại theo nhãn Gold.
   - Truyền đủ 4 trường này từ `process_next_absa_job()` (`dashboard_api.py:344-364`) và `_run_reprocess_batch()`.

---

### Task 2 — Bộ xuất Active Learning Phân tầng (Gold vs Silver Distillation) & Lọc Nhiễu

**Mục tiêu:** Biến dữ liệu từ Gemini và Operator thành 2 tầng dữ liệu sạch, không chứa rác/bình luận đã xóa, và xuất được cả cặp huấn luyện cho RouteLLM.

1. **Nâng cấp `export_active_learning_from_db()` trong `services/streaming/real_comments.py` (`503-580`):**
   - Trong câu SQL `SELECT`:
     - `JOIN messages m ON m.message_id = s.message_id`
     - Bổ sung điều kiện lọc bắt buộc:
       ```sql
       AND COALESCE(m.moderation_status, 'visible') != 'removed'
       AND s.content_version = COALESCE(m.content_version, 1)
       ```
     - Lấy thêm `m.conversation_id`, `s.initial_routing`, `s.router_score`, `s.local_pred_json`, `s.teacher_pred_json`, `s.disagreement`, `s.confidence`.
   - **Phân loại rõ 2 Tier và gán `sample_weight` trực tiếp vào từng bản ghi xuất ra:**
     - **Tier 1 — `label_origin = "human_verified"` (`sample_weight = 1.0`, `quality_tier = "gold"`):**
       - Điều kiện: `human_verified == 1`.
     - **Tier 2 — `label_origin = "gemini_silver"` (`sample_weight = 0.35`, `quality_tier = "silver"`):**
       - Điều kiện mặc định khi `include_escalated=True`:
         1. `human_verified == 0` và `routing in {"escalated_selective", "escalated_routellm"}`
         2. Độ dài văn bản hợp lệ: `len(text.strip()) >= 6` (hoặc có `parent_text` không rỗng)
         3. Mọi `opinion` trong `opinions_json` đều qua được `canonical(ann, text)` (bằng chứng `evidence` khớp nguyên văn đúng vị trí `[start:end]` trong `text`)
         4. Nếu `only_disagreements_for_silver: bool = False` được bật, chỉ lấy các ca `disagreement == 1` (những ca Gemini thực sự dạy thêm kiến thức mới mà ViSoBERT chưa biết, tránh bơm hàng nghìn câu dễ gây lệch phân phối).
   - Lưu thêm `conversation_id` vào bản ghi xuất ra để bước chia tập gom nhóm cùng hội thoại.

2. **Thêm hàm mới `export_router_feedback_pairs_from_db(db_path: Path, exclude_paths: tuple[Path, ...]) -> list[dict[str, Any]]` trong `services/streaming/real_comments.py`:**
   - Xuất các bản ghi có `local_pred_json IS NOT NULL` và (`human_verified = 1` hoặc `teacher_pred_json IS NOT NULL`):
     - Trường hợp `human_verified = 1` và `teacher_pred_json IS NOT NULL`: đây là **Gold Router Pair** chuẩn nhất — có đủ `(row, local_pred, teacher_pred, human_gold_annotation)` để tính chính xác `local_loss` vs `teacher_loss`.
     - Trường hợp `human_verified = 1` nhưng `teacher_pred_json IS NULL` (ca local tự xử lý nhưng bị Operator sửa tay vì local tự tin sai!): tạo target cứng `force_positive_route = True` (`y = 1`, trọng số `2.0`) để dạy RouteLLM phải đẩy những câu tương tự lên Gemini ở phiên bản sau!
   - Thêm subcommand CLI vào `real_comments.py`:
     ```powershell
     python -m services.streaming.real_comments router-export --db tmp/react-dashboard.sqlite3 --out tmp/sentiment-pilot/router-feedback.jsonl
     ```

---

### Task 3 — Chế độ Chia tập Tăng trưởng Không Rò rỉ (`Frozen-Eval Incremental Split`)

**Mục tiêu:** Tuyệt đối không làm thay đổi đề thi `splits-v2/test.jsonl` (để mọi vòng retrain v3, v4, v5 đều đo trên cùng một thước đo), đồng thời sửa lỗi `_source_bucket` và chặn rò rỉ hội thoại.

1. **Sửa `_source_bucket()` và `build_grouped_components()` trong `services/streaming/sentiment_split.py`:**
   - Dòng `60-62`:
     ```python
     SYNAPSE_OPERATIONAL_SOURCES = {
         "btc_synthetic",
         "synapse_authored",
         "active_learning",
         "film_community",
         "appstore_vn",
         "playstore_vn",
         "youtube_comment",
     }
     def _source_bucket(group: list[dict[str, Any]]) -> str:
         sources = {row["source"] for row in group}
         return "synapse_btc" if (sources & SYNAPSE_OPERATIONAL_SOURCES) else "vimovieabsa"
     ```
   - Trong `build_grouped_components()` (`dòng 90-140`): bổ sung gom nhóm theo `conversation_id` (nếu có và khác rỗng) bên cạnh `text_key`, `upstream_id`, `family`, `parent_id`, `derived_from` — đảm bảo 2 bình luận trong cùng 1 chuỗi thảo luận không bao giờ nằm ở 2 phía `train` và `validation/test`.

2. **Thêm hàm `build_incremental_splits()` và cờ CLI `--freeze-from-dir` vào `services/streaming/sentiment_split.py`:**
   - Nhận `frozen_splits_dir: Path` (ví dụ `tmp/sentiment-pilot/splits-v2`) và danh sách `new_records: list[dict[str, Any]]` (từ Active Learning + bình luận thật mới):
     1. Giữ **nguyên vẹn 100%** `test = read_rows(frozen_splits_dir / "test.jsonl")`.
     2. Tạo tập khóa cấm rò rỉ `test_Guard` gồm toàn bộ `id`, `text_key`, `plain_text_key`, `upstream_id`, `upstream_message_id`, `conversation_id`, `parent_id`, `family` của `test.jsonl` **và** toàn bộ `text_key` của `data/eval/sentiment_contrasts.csv` + `gold_eval.jsonl` (nếu có).
     3. Bất kỳ bản ghi mới nào trong `new_records` chạm vào `test_Guard` đều bị loại bỏ ngay (ghi log số lượng bị chặn vào `split_manifest.json`).
     4. Nếu một bản ghi trong `new_records` trùng `upstream_message_id` hoặc `text_key` với bản ghi cũ đã nằm trong `train` hoặc `validation`:
        - Nếu bản ghi mới là `human_verified` còn bản cũ là `gemini_silver` / `codex_draft` → nâng cấp nhãn tại chỗ trong đúng split đó.
        - Ngược lại → bỏ qua bản trùng.
     5. Các cụm mới hoàn toàn (`unseen groups`) được phân bổ có phân tầng (`_allocate_bucket_groups` với tỷ lệ `85% train / 15% validation`, `test = 0%`).
     6. Chạy lại `verify_split_integrity(splits, contrast_path=...)` bắt buộc đạt `0` overlap trên mọi tiêu chí trước khi ghi ra `tmp/sentiment-pilot/splits-v3/`.

---

### Task 4 — Huấn luyện ViSoBERT v3 có Trọng số Tin cậy (`Gold vs Silver Weighted Distillation`)

**Mục tiêu:** Cho phép ViSoBERT học các mẫu khó từ Gemini (như phủ định *"Không thể khen được diễn xuất này"*, mỉa mai + lỗi app) mà không bị nhiễu bởi nhãn tự động chưa qua người duyệt.

1. **Sửa `ABSADataset`, `make_collate_fn`, `focal_cross_entropy`, và `build_training_schedule_rows` trong `services/streaming/sentiment_absa.py`:**
   - **Tách hệ số oversample theo độ tin cậy nguồn nhãn trong `build_training_schedule_rows()` (`dòng 172-183`):**
     - `label_origin in {"human_verified", "human_agreed", "human_single"}` hoặc `source in {"synapse_authored", "btc_synthetic"}`: nhân bản `synapse_oversample` lần (mặc định `8`, hoặc tự động giảm xuống `max(2, min(8, 2500 // max(1, n_synapse_gold)))` khi số mẫu Synapse vượt 500 câu để không lấn át `ViMovieABSA`).
     - `label_origin in {"gemini_silver", "gemini_escalated"}`: chỉ nhân bản `silver_oversample: int = 2` lần.
     - `source == "vimovieabsa"`: `1` lần.
   - **Thêm `sample_weight` theo từng mẫu trong hàm loss (`dòng 354-375`, `429-448`, `574-604`, `862-895`):**
     - Đọc `w_i = float(row.get("sample_weight") or (0.35 if row.get("label_origin") in {"gemini_silver", "gemini_escalated"} else 1.0))`.
     - Đưa `"sample_weight"` (tensor `float32` kích thước `[B]`) qua `make_collate_fn`.
     - Trong `focal_cross_entropy(..., sample_weights=None)` và `BCEWithLogitsLoss(reduction="none")` của `intent_head` & `uncertain_head`: nhân loss từng phần tử với `sample_weights[valid]` rồi chia cho `sample_weights[valid].sum().clamp(min=1e-6)`.
   - **Thêm tùy chọn `--init-checkpoint` (Warm-start tùy chọn) vào `train_and_evaluate()` (`sentiment_absa.py:805`):**
     - Mặc định train từ `uitnlp/visobert` trên toàn bộ `splits-v3/train.jsonl` (`epochs=4`, `lr=3e-5`) để tránh catastrophic forgetting; đồng thời hỗ trợ `--init-checkpoint tmp/sentiment-models/visobert-absa-v2/best_model.pt` với `lr=1.2e-5`, `epochs=2` khi cần tinh chỉnh nhanh tăng cường.
   - **Lưu ý quan trọng trên tập Validation:** Chỉ tính điểm chọn checkpoint (`best_score`) và tinh chỉnh `logit_bias` / `temperature` trên các mẫu **Gold / Upstream** trong `validation.jsonl` (loại trừ mẫu `label_origin == "gemini_silver"` khỏi bước chấm điểm validation để thước đo chọn model không bị thiên vị theo Gemini).

---

### Task 5 — Huấn luyện lại RouteLLM v3 từ Nhật ký Chuyển tầng Thực tế

**Mục tiêu:** Khi một câu đã được ViSoBERT v3 học thuộc thì RouteLLM v3 **không đẩy lên Gemini nữa** (tiết kiệm quota/độ trễ); ngược lại, những câu local tự tin cao nhưng từng bị Operator bắt lỗi sẽ được RouteLLM v3 ưu tiên đẩy lên Gemini.

1. **Mở rộng `train_routellm_router()` và `run_step4_benchmark()` trong `services/streaming/sentiment_router.py`:**
   - Thêm tham số `feedback_pairs_path: Path | None = None` (`--feedback-pairs` trên CLI).
   - Với mỗi bản ghi trong `feedback_pairs_path`:
     - **Chạy lại forward pass bằng chính checkpoint `ViSoBERT v3` mới vừa train** để lấy `local_pred_v3` mới nhất (vì những câu `ViSoBERT v2` từng làm sai nhưng `ViSoBERT v3` đã làm đúng thì nay `L(local_v3, gold) == 0`, nhãn định tuyến phải tự động chuyển thành `y = 0` — không cần gọi Gemini nữa!).
     - So sánh `loss_local_v3 = record_error_vector(gold_row, local_pred_v3)["composite_loss"]` (`sentiment_router.py:417`) với `loss_teacher = record_error_vector(gold_row, teacher_pred)["composite_loss"]`:
       - Gán `y = 1` nếu `loss_local_v3 - loss_teacher >= 0.15` (Gemini thực sự tốt hơn ViSoBERT v3) **hoặc** nếu mẫu có `force_positive_route == True` mà `loss_local_v3 > 0`.
       - Ngược lại gán `y = 0`.
     - Gán `sample_weight = 2.5` cho các cặp thực tế từ sản phẩm (`human_verified`) khi ghép chung với tập `validation` để bộ định tuyến ưu tiên phân phối bình luận thực trên Synapse.

---

### Task 6 — Cronjob Gom Mẻ Định kỳ (`sentiment_retrain.py`), Promotion Gate & Hot-Reload

**Mục tiêu:** Không bao giờ train lắt nhắt theo từng câu; chỉ kích hoạt train định kỳ (ví dụ Cronjob 02:00 sáng) **khi và chỉ khi** đã gom đủ 1 mẻ mới chưa từng train (`>= 200` mẫu mới tổng hoặc `>= 50` mẫu Gold), có khóa chống chạy trùng, cổng chặn an toàn 4 điều kiện và nạp nóng không downtime.

1. **Tạo file mới `services/streaming/sentiment_retrain.py`:**
   - CLI chuẩn cho Cronjob hàng đêm:
     ```powershell
     .\.venv\Scripts\python -m services.streaming.sentiment_retrain `
       --db tmp/react-dashboard.sqlite3 `
       --base-splits tmp/sentiment-pilot/splits-v2 `
       --contrasts data/eval/sentiment_contrasts.csv `
       --gold data/sentiment/gold_eval_v1.jsonl `
       --min-unconsumed-total 200 `
       --min-unconsumed-gold 50 `
       --reload-url http://127.0.0.1:8000/api/analytics/absa/reload-model
     ```
     *(Hỗ trợ cờ `--force` khi developer muốn chủ động bấm train ngay trên mẻ nhỏ để kiểm thử.)*
   - **7 bước thực thi tuần tự trong `run_retrain_pipeline()`:**
     1. **Single-Instance File Lock (`tmp/sentiment-models/retrain.lock`):** Nếu đã có 1 tiến trình retrain đang chạy thì thoát ngay (`SKIPPED_ALREADY_RUNNING`), không bao giờ để 2 cronjob đè lên nhau.
     2. **Fast Batch-Threshold Check (`< 50ms`, 0 GPU):**
        - Đếm trong SQLite các dòng hợp lệ có `consumed_by_run_id IS NULL` (chưa từng được gom vào đợt model `promoted` nào trước đó):
          - `n_new_gold`: số dòng `human_verified = 1 AND consumed_by_run_id IS NULL`.
          - `n_new_silver`: số dòng `human_verified = 0 AND routing IN ('escalated_selective', 'escalated_routellm') AND consumed_by_run_id IS NULL`.
        - Điều kiện mở khóa mẻ train (khi không bật `--force`):
          `n_new_gold >= min_unconsumed_gold` (mặc định `50`) **HOẶC** `(n_new_gold + n_new_silver) >= min_unconsumed_total` (mặc định `200`).
        - Nếu **chưa đủ ngưỡng**: ghi 1 dòng trạng thái `status = 'skipped'` vào `absa_retrain_runs` kèm lý do `SKIPPED_BATCH_TOO_SMALL (gold=..., total=...)` rồi **thoát ngay trong 0.05s, không nạp PyTorch/CUDA**.
     3. **Export toàn bộ tích lũy sạch + Incremental Split:**
        - Khi đã đủ mẻ mới, xuất toàn bộ mẫu Active Learning hợp lệ từ DB (cả các mẻ trước + mẻ mới để không quên kiến thức đã học) và gọi `build_incremental_splits()` dựa trên `base_splits` (`splits-v2` với `test.jsonl` đóng băng 100%), tự động sinh mã phiên bản mới `run_id = f"v3_{timestamp}"`.
     4. **Train ViSoBERT ứng viên:** Gọi `train_and_evaluate()` lưu ra `tmp/sentiment-models/candidates/{run_id}/visobert/`.
     5. **Train RouteLLM ứng viên:** Gọi `run_step4_benchmark(..., feedback_pairs_path=...)` lưu ra `tmp/sentiment-models/candidates/{run_id}/routellm.json`.
     6. **Promotion Gate (4 điều kiện cứng so với model đang active — rớt 1 điều kiện là `REJECTED`, giữ nguyên model cũ và giữ nguyên `consumed_by_run_id IS NULL` để đợi gom thêm dữ liệu ở mẻ sau):**
        - **Gate 1 (Frozen Test Film6 Macro-F1):** `new.test.film6_mean_polarity_macro_f1 >= prev.test.film6_mean_polarity_macro_f1 - 0.005` (không tụt quá 0.5 điểm %).
        - **Gate 2 (Synapse Praise & Playback):** `new.test.synapse_any_film_praise.f1 >= prev.test.synapse_any_film_praise.f1` và `playback.negative.f1` không giảm.
        - **Gate 3 (Contrast Sets):** `new.contrast_sets.groups_correct >= prev.contrast_sets.groups_correct`.
        - **Gate 4 (Escalated Regression Set):** Chấm riêng `ViSoBERT mới (local 100%, allow_llm=False)` trên tập các ca `human_verified` từng phải đẩy lên Gemini: tỷ lệ khớp nhãn của local mới phải **cao hơn hoặc bằng** local cũ, và tỷ lệ phải gọi Gemini ở cùng ngưỡng $\tau$ phải giảm.
     7. **Atomic Promotion, Đánh dấu Watermark & Hot-Reload:**
        - Chỉ khi vượt đủ 4 Gate:
          1. Ghi atomic (write temp file → `os.replace`) vào `tmp/sentiment-models/active_manifest.json`:
             ```json
             {
               "run_id": "v3_20261214_0200",
               "promoted_at": "2026-12-14T02:08:12Z",
               "model_dir": "tmp/sentiment-models/candidates/v3_20261214_0200/visobert",
               "router_path": "tmp/sentiment-models/candidates/v3_20261214_0200/routellm.json",
               "metrics_delta": { ... }
             }
             ```
          2. Đánh dấu `UPDATE comment_sentiment_analyses SET consumed_by_run_id = ? WHERE message_id IN (...)` cho toàn bộ các `message_id` đã đưa vào đợt train này + cập nhật `absa_retrain_runs.status = 'promoted'`. Nhờ đó đêm hôm sau lúc 02:00 sáng, bộ đếm mẫu mới quay về `0` và chỉ train tiếp khi lại gom đủ 200 câu mới tiếp theo!
          3. Cập nhật `_load_runtime_bundle()` trong `services/streaming/sentiment_runtime.py:250-265` ưu tiên đọc `tmp/sentiment-models/active_manifest.json` + thêm `reload_runtime_bundle()` dùng cơ chế **Warm Preload → Atomic Pointer Swap** (xem Task 7) thay vì `.clear()` lạnh.
          4. Thêm `POST /api/analytics/absa/reload-model` (chỉ `admin`/`operator` hoặc local loopback token) trong `services/sync_and_eval/dashboard_api.py` để cronjob báo server nạp nóng model mới ngay lập tức không cần restart cổng `8000`.

2. **Tạo script đăng ký Cronjob / Windows Task Scheduler (`scripts/run-nightly-absa-retrain.ps1`):**
   - Hạ độ ưu tiên CPU của tiến trình xuống `BelowNormal` để không tranh tài nguyên với web server nếu chạy chung máy, ghi log ra `tmp/logs/nightly-retrain.log`.
   - Kèm lệnh 1 dòng trong đầu file để đăng ký lịch chạy tự động **02:00 sáng mỗi ngày** trên Windows (`Register-ScheduledTask`) hoặc Linux crontab (`0 2 * * *`).

---

### Task 7 — Cách ly Tài nguyên 4 Lớp & Warm-Swap 0ms (Đảm bảo Web & AI Worker Không Lag Khi Đang Có Khách Xem Phim / Hỏi Đáp)

**Mục tiêu:** Ngay cả khi Cronjob đang chạy train trên **cùng 1 máy chủ** lúc khách vẫn đang xem phim, bình luận và hỏi đáp AI, hệ thống web & AI worker vẫn giữ độ trễ ổn định, không bao giờ dính `CUDA OOM`, `SQLITE_BUSY`, hết quota Gemini hay khựng 2–4 giây lúc đổi model.

1. **Lớp 1 — Bảo vệ GPU VRAM & CPU Cores trong `sentiment_absa.py` và `sentiment_retrain.py`:**
   - **Giới hạn luồng CPU:** Ngay đầu `sentiment_retrain.py`, gọi `torch.set_num_threads(max(1, (os.cpu_count() or 4) // 4))` để dành tối thiểu **75% số nhân CPU** cho FastAPI (`8000`), Collector (`8768`), luồng phát video `.mp4` và WebSocket phòng chiếu Live.
   - **VRAM Headroom Guard + Gradient Accumulation (`micro_batch_size`):**
     - Trước khi nạp model train lên `cuda`, kiểm tra `free_bytes, _ = torch.cuda.mem_get_info()`.
     - Nếu `free_bytes < 2.2 * 1024**3` (dưới 2.2 GB VRAM trống — do Live AI Worker hoặc Ollama đang giữ VRAM): tự động hạ `micro_batch_size = 8`, `grad_accum_steps = 4` (vẫn giữ nguyên toán học `effective_batch_size = 32` nhưng đỉnh VRAM train giảm còn `< 1.1 GB`); nếu `free_bytes < 1.2 * 1024**3` thì tự chuyển tiến trình train sang `cpu` throttled để **tuyệt đối không bao giờ làm sập (`CUDA OOM`) Live AI Worker**.
     - Giữa các mini-batch trên GPU, hỗ trợ cờ `--gpu-yield-ms 15` (`time.sleep(0.015)`) để nhường khe thời gian CUDA SM cho các truy vấn ViSoBERT real-time của khách (`~15ms/câu`).

2. **Lớp 2 — Không giữ kết nối SQLite trong suốt thời gian Train (`Zero-Lock SQLite`):**
   - Bước Export chỉ mở SQLite ở chế độ **chỉ đọc** (`?mode=ro`), kéo dữ liệu ra file `tmp/` trong `< 50ms` rồi **đóng kết nối ngay lập tức**.
   - Trong suốt 5–15 phút chạy Split, Train ViSoBERT, Train RouteLLM và Promotion Gate: **0 kết nối SQLite nào được mở**. Khách đăng bình luận, lưu tiến độ xem phim (`viewer_watch_state`) và `absa_jobs` ghi DB bình thường 100%.
   - Bước cuối cập nhật `consumed_by_run_id` chia nhỏ tối đa `200` `message_id` mỗi transaction ngắn (`< 5ms`) kèm `PRAGMA busy_timeout = 5000`.

3. **Lớp 3 — Bảo vệ hạn mức Gemini API Key Pool (28 keys) cho khách đang hỏi đáp trực tiếp:**
   - Tận dụng lại cache `teacher_pred_json` đã lưu sẵn trong SQLite và file cache `teacher-*.jsonl` (không gọi lại Gemini cho các câu đã có nhãn).
   - Với số ít câu mới trong tập `validation` cần hỏi thêm Teacher khi benchmark RouteLLM (thường chỉ `~20–30` câu mỗi mẻ), bắt buộc đặt `--sleep-ms 1000` (tối đa 1 request/giây — chỉ dùng `< 2%` công suất dàn 28 key, nhường 98% băng thông Gemini cho khách hàng đang chat trực tiếp).

4. **Lớp 4 — Nạp nóng mô hình không giật (`Warm Shadow Preload → Atomic Pointer Swap`) trong `sentiment_runtime.py`:**
   - **Tuyệt đối không dùng** `_CACHED_BUNDLE.clear()` trần trụi (vì request đầu tiên của khách ngay sau khi `.clear()` sẽ bị khựng 2–4 giây chờ `torch.load()` từ ổ cứng, và nếu load lỗi sẽ làm hỏng worker).
   - Triển khai `reload_runtime_bundle()` theo quy trình 3 bước an toàn:
     1. **Ngoài lock (`_RUNTIME_LOCK`):** Đọc `active_manifest.json`, nạp sẵn checkpoint `v3` + tokenizer + `routellm-v3.json` vào biến tạm `new_bundle` trên thread nền, và chạy thử 1 câu warmup (`"Phim hay quá"`) để khởi tạo sẵn CUDA kernels. (Trong lúc nạp 2–3 giây này, mọi bình luận của khách vẫn đang được `old_bundle` (`v2`) xử lý mượt ở `15ms`!).
     2. **Trong lock (`< 0.01ms`):** Chỉ hoán đổi con trỏ tham chiếu `_CACHED_BUNDLE[active_key] = new_bundle` và xóa key cũ. Các request đang chạy dở trên `old_bundle` vẫn hoàn tất an toàn nhờ cơ chế đếm tham chiếu (reference counting) của Python, sau đó bộ nhớ của `old_bundle` tự giải phóng.
     3. Nếu nạp `new_bundle` gặp bất kỳ lỗi file/corrupt checkpoint nào → bắt ngoại lệ, giữ nguyên `old_bundle` đang chạy, trả mã lỗi về cho cronjob mà **khách hàng không hề bị rớt 1 request nào**.

---

## 4. Bộ Kiểm thử Nghiệm thu Bắt buộc (`tests/test_active_learning_retrain.py`)

Agent triển khai phải viết đầy đủ 7 bài test tự động sau (chạy nhanh bằng mock/tiny checkpoint không phụ thuộc mạng ngoài):

1. **`test_dual_snapshot_preserved_across_escalation_and_human_edit`:**
   - Câu `"Không thể khen được diễn xuất này"` chạy qua `analyze_comment_absa` (mock local confidence thấp + mock Gemini trả `acting: negative`).
   - Kiểm tra DB `comment_sentiment_analyses` lưu đủ cả `local_pred_json` (chứa xác suất của local) lẫn `teacher_pred_json` (chứa `acting: negative`), `routing = 'escalated_selective'`, `disagreement = 1`.
   - Gọi tiếp `PUT /api/analytics/absa/{message_id}` để Operator xác nhận/sửa nhãn → kiểm tra `human_verified = 1`, `routing = 'human_corrected'`, nhưng **`local_pred_json`, `teacher_pred_json`, `initial_routing = 'escalated_selective'` vẫn còn nguyên vẹn**.
   - Nếu khán giả `PATCH` sửa nội dung bình luận (`content_version` tăng từ `1` → `2`) → lúc này snapshot mới được cập nhật theo `content_version = 2`.
2. **`test_tiered_export_excludes_removed_and_assigns_gold_silver_weights`:**
   - Kiểm tra bình luận bị gỡ (`moderation_status = 'removed'`) và chat riêng (`film_support`) không bao giờ xuất hiện trong Active Learning export.
   - Kiểm tra dòng `human_verified = 1` xuất ra `quality_tier = "gold"`, `sample_weight = 1.0`; dòng `escalated_selective` chưa duyệt xuất ra `quality_tier = "silver"`, `sample_weight = 0.35`.
3. **`test_frozen_eval_incremental_split_zero_leakage`:**
   - Đưa vào 1 bình luận trùng nội dung với `test.jsonl`, 1 bình luận cùng `conversation_id` với `test.jsonl`, và 10 bình luận mới.
   - Kiểm tra `splits-v3/test.jsonl` giống hệt 100% byte-for-byte / ID-for-ID với `splits-v2/test.jsonl`, 2 câu rò rỉ bị chặn, 10 câu mới vào `train`/`validation` và `verify_split_integrity()` trả `PASS`.
4. **`test_weighted_loss_and_silver_excluded_from_validation_selection`:**
   - Kiểm tra `ABSADataset` + `focal_cross_entropy` tính đúng gradient với `sample_weight = [1.0, 0.35]` và `active_learning` nằm đúng `_source_bucket == "synapse_btc"`.
5. **`test_promotion_gate_blocks_degraded_model_and_hot_reloads_winner`:**
   - Khi ứng viên v3 có điểm thấp hơn v2 trên Frozen Test hoặc Contrast Sets → `active_manifest.json` không bị ghi đè và `consumed_by_run_id` vẫn giữ `NULL`.
   - Khi ứng viên v3 đạt đủ 4 Gate → `active_manifest.json` cập nhật sang v3, `consumed_by_run_id` được đóng dấu `run_id`, và `POST /api/analytics/absa/reload-model` làm mới `_CACHED_BUNDLE`.
6. **`test_cron_batch_threshold_fast_skip_and_consumed_watermark`:**
   - Khi chỉ có 15 câu mới (`< 200` tổng và `< 50` Gold) → `run_retrain_pipeline()` thoát ngay với `SKIPPED_BATCH_TOO_SMALL`, không gọi hàm train PyTorch, ghi lịch sử `skipped` vào `absa_retrain_runs`.
   - Sau khi 1 đợt đủ 200 câu được `promoted`, chạy lại cronjob ngay lập tức khi chỉ thêm 1 câu mới → bộ đếm `consumed_by_run_id IS NULL` chỉ bằng `1`, cronjob tiếp tục `SKIPPED_BATCH_TOO_SMALL` chứ không train lặp lại trên 200 câu cũ.
7. **`test_warm_swap_reload_zero_request_drop_and_rollback_on_corrupt_ckpt`:**
   - Giả lập 20 luồng khách đang gọi `analyze_comment_absa()` liên tục song song với lời gọi `reload_runtime_bundle()` sang model mới → 100% request trả kết quả hợp lệ, không có exception hay cold-start block trên luồng đọc.
   - Giả lập `active_manifest.json` trỏ tới file checkpoint lỗi → `reload_runtime_bundle()` giữ nguyên bundle `v2` cũ, Live AI Worker tiếp tục phục vụ bình thường 100%.

### Lệnh chạy kiểm chứng chuẩn (Windows PowerShell 5.1)
```powershell
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = "1"
.\.venv\Scripts\python -m unittest discover -s tests -p "test_active_learning_retrain.py" -v
.\.venv\Scripts\python -m unittest discover -s tests -p "test_sentiment_e2e.py" -v
.\.venv\Scripts\python -m unittest discover -s tests -p "test_viewer_product_loops.py" -v
```
