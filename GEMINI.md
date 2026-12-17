# GEMINI.md — Synapse Track 2 (LumaPlay AI Response Engine)

For current product scope, viewer roles, film comments and live-room plans, start with the [Synapse project handoff](docs/ban-giao-synapse.md). The Track 2 notes below describe the original hackathon.

Project instructions and engineering guardrails for **Synapse** (SEAL Hackathon Fall 2026 · Track 2).

---

## 1. Project Scope & Architecture

Synapse is a **Time-Aware & Context-Aware Grounded RAG** platform for **LumaPlay** covering all 3 SEAL Product Development Modules:

- **Module 01 — Dashboard, Visualization & Reporting** (`apps/dashboard/src/`, `services/sync_and_eval/dashboard_api.py`): Real-time social analytics, Donut charts, Trends/AI Analytics, conversation threads, escalation queue (HITL), and CSV/Excel/PDF reporting.
- **Module 02 — Intelligent Q&A, Retrieval & Explainability** (`services/ai_engine/`):
  - `kb.py`: Pre-indexed loader for official BTC tables (`films`, `episodes`, `schedule_history`, `knowledge`, `qa`, `brand_policy`, `automation_policy`, `social_profiles`) from `data/knowledge_base/*.json` / `data/official/*.xlsm` (fallback `data/samples/lumaplay_mock_kb.json`), plus live WS ingestion (`ingest_ws_envelope`).
  - `context.py` (**M3**): Conversation history & `parent_message_id` resolution (multi-turn *"tập đó"*), `created_at` → `timestamp` → `event_time` extraction (UTC+7), ambiguity/clarification, and intent routing (including `out_of_scope_ranking` abstention).
  - `retriever.py` (**M1**): Point-in-time filtering blocking `FUTURE_LEAK`, `EXPIRED`, and `SUPERSEDED` sources + Vietnamese BM25 (accent-aware & accent-free).
  - `generator.py` & `llm_client.py` (**M2**): Grounded generation via Gemini (AQ/AIza key rotation), OpenAI-compatible, Ollama local (`qwen3:8b`, `think: false`), or zero-latency `deterministic_grounded` fallback.
  - `verifier.py` (**M4**): 7-check verification (`citations_exist`, `citations_valid_at_time`, `facts_consistent`, `policy_compliant`, `length_compliant <= 350`, `no_pii_request`, `confidence_threshold >= 0.90`).
  - `pipeline.py`: Unified `LumaResponseEngine` + `respond(message)` entrypoint.
- **Module 03 — Data Validation, Evaluation & Automated Testing** (`services/sync_and_eval/dashboard_api.py`, `tests/`, `docs/TEST_REPORT.md`):
  - `GET /api/dataset/validate` (missing fields, duplicates, `valid_from <= valid_to`, FK integrity).
  - `GET /api/eval/cases` & `POST /api/eval/run` (runs `LumaResponseEngine`, reports `Precision@10`, `Recall@10`, `F1-Score`, Expected vs Actual, PASS/FAIL, and Baseline comparison).
  - `POST /api/kb/update` & `GET /api/kb/source/{source_id}` (live Admin KB updates & citation preview).
- **Streaming & Collector** (`services/streaming/`, `apps/dashboard/track2.py`, `apps/dashboard/__main__.py`): Read-only BTC WebSocket client (`track_2`), SQLite WAL storage (`tmp/track2-events.sqlite3`), Kafka bridge, and `/api/respond` collector endpoint.

---

## 2. Critical Invariants (Never Violate)

1. **Read-Only BTC WebSocket & Idempotency:**
   - Never send ACKs or submission payloads back onto the BTC WSS stream (`READ_ONLY_STREAM`).
   - Always preserve raw retry envelopes in `track_events` for audit; deduplicate business processing by `(run_id, business_event_id)` (fallback `message_id`/`event_id`).
   - Process only `pipeline_stage == "ANALYZED_ONLY"` events when `pipeline_stage` is present.
2. **Strict Point-in-Time Grounding (Anti-Future-Leak):**
   - Timestamp priority: `payload.created_at` → `payload.timestamp` → `envelope.event_time` (default `+07:00`).
   - Never cite or leak schedules/promos published after query time (`FUTURE_LEAK`) or past `effective_to`/`valid_to` (`EXPIRED`).
   - Keep `Knowledge` (`KBxxxx`) prioritized over un-timestamped `QA` rows so citations are time-bounded and Citation Preview (`/api/kb/source/{id}`) never 404s.
3. **Policies & Guardrails (`POL001–POL012`, `AUTO001–AUTO012`):**
   - Max public reply length: **350 characters** (`POL007`).
   - Never request OTP, passwords, or card details in public replies (`POL003`).
   - Escalate (`handoff`) on refund/payment complaints (`POL004`), legal/copyright (`POL006`), security/privacy (`POL003`/`POL009`), unknown films (`FILM999`), out-of-KB popularity rankings (*"phim gì đang hot"*), or missing/expired evidence (`POL002`/`POL012`).
   - Require `confidence >= 0.90` for `auto_reply` (`AUTO001`/`AUTO005`).
   - Maintain `docs/api-contract-track-2.md` response schema (`action`, `intent` with `"clarification"` on clarify, `sentiment`, `confidence`, `reply_text`, `rag_sources`, `guardrail_passed`, `escalation_reason`).
4. **Repo Hygiene & Secrets:**
   - Never commit `.env`, API keys, `tmp/`, SQLite runtime files, or intermediate `docs/diagrams/*.json` artifacts.
5. **UI Copywriting & Minimalism (Bắt buộc trên mọi trang giao diện):**
   - Hạn chế tối đa chú thích, giải thích chi tiết bừa bãi hoặc văn phong tài liệu kỹ thuật trên giao diện — chỉ giữ đúng trọng tâm, ngắn gọn, tự nhiên như sản phẩm thật.
   - Không giải thích những điều hiển nhiên người dùng đã tự hiểu (ví dụ: không viết `"Hỗ trợ & Giải đáp riêng"`, `"Riêng tư theo tài khoản"`, `"Mọi trao đổi trong khung này được giữ riêng tư với đội ngũ CSKH..."`, hay ghi chú cơ chế hệ thống/AI/database lên mặt giao diện khán giả).
   - Tiêu đề ngắn (1–4 từ), bỏ các câu phụ đề thừa dưới heading/card nếu giao diện đã tự rõ nghĩa, placeholder súc tích (ví dụ `"Nhập tin nhắn..."`, `"Viết bình luận..."`).
   - Không dùng màu gradient trên giao diện người xem (giữ bảng màu phẳng sắc nét).

---

## 3. Standard Commands (Windows PowerShell 5.1)

Do not use `&&` or `||` in PowerShell 5.1; use `;` and check `$LASTEXITCODE`.

### Verify Tests & Build
```powershell
python -m unittest discover -s tests -v
cd apps/dashboard; npm run build; cd ../..
```

### Run Full Live Stack (Gemini Primary + Local Ollama Fallback)
1. **Collector & AI Engine (`8768`, auto-reads `LLM_PROVIDER=gemini` & `GEMINI_API_KEYS` from `.env`):**
   ```powershell
   python -m apps.dashboard --port 8768 --db tmp/track2-events.sqlite3
   ```
   *(Optional local fallback / offline mode: `ollama serve`, then add `--llm-provider ollama --llm-model qwen3:8b`.)*
2. **FastAPI Backend (`8000`):**
   ```powershell
   $env:SYNAPSE_TRACK_URL="http://127.0.0.1:8768"; $env:SYNAPSE_LLM_URL="http://127.0.0.1:8768"; $env:SYNAPSE_TRACK_DB="tmp/track2-events.sqlite3"
   python -m uvicorn services.sync_and_eval.dashboard_api:app --host 127.0.0.1 --port 8000
   ```
4. **React/Vite UI (`5173`):**
   ```powershell
   cd apps/dashboard; npx vite --host 127.0.0.1 --port 5173
   ```

### Git Workflow
- Teammates push frequently to `main`. Always run `git pull --rebase origin main` before `git push origin main`, and restart running services on ports `8768`/`8000`/`5173` after code changes.
