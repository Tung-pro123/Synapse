# LumaPlay AI Response Engine (`services/ai_engine`)

Time-Aware & Context-Aware Grounded RAG cho Bảng 2 (LumaPlay):

- `kb.py`: Nạp 6 bảng (`films`, `episodes`, `schedule_history`, `knowledge`, `qa`, `brand_policy`) từ `.xlsx`/`.csv`/`.json`/`.jsonl` trong `data/knowledge_base/` (tự fallback sang `data/samples/lumaplay_mock_kb.json`), đồng thời hỗ trợ **upsert trực tiếp dữ liệu KB nhận qua WebSocket**.
- `context.py` (**M3**): Lưu lịch sử hội thoại theo `conversation_id` (hỗ trợ cả `conversation_history` inline), viết lại câu hỏi nối tiếp (*"tập đó"*, *"tập sau"*) và trích xuất mốc thời gian hỏi.
- `retriever.py` (**M1**): Lọc cứng theo `effective_query_time <= event_time` trên `Schedule_History`, `Knowledge`, `QA`, `Brand_Policy` (chặn `FUTURE_LEAK` và `EXPIRED`) kết hợp BM25 tiếng Việt có/không dấu.
- `generator.py` (**M2 & M3**): Sinh câu trả lời ngắn gọn, chỉ xuất `citations` thực sự dùng, tuân thủ `Brand_Policy`, tự động `clarify` khi mơ hồ hoặc `handoff` khi hết/thiếu nguồn.
- `verifier.py` (**M4**): Kiểm chứng chéo ID tồn tại, hiệu lực tại thời điểm hỏi, khớp số liệu giá/giờ phát; tự động hạ `confidence` và chuyển `handoff` nếu phát hiện sai lệch.
- `llm_client.py`: Hỗ trợ xoay pool API key (`LLM_API_KEYS` / `GEMINI_API_KEYS` hoặc từ bảng `ai_configs` của Dashboard) cho Gemini / OpenAI-compatible / Ollama; tự động fallback sang chế độ Deterministic Grounded khi chưa gắn key.

## Chạy nhanh Dashboard + API Demo 3 ca BTC

```powershell
python -m pip install -r apps/dashboard/requirements.txt
python -m apps.dashboard
```

Mở `http://127.0.0.1:8765` để:
1. Kết nối trực tiếp WebSocket production BTC (lưu `track_events` + chạy nền AI Engine vào `ai_results`).
2. Demo 3 ca BTC chọn trực tiếp trên giao diện X-Ray hoặc gọi `POST http://127.0.0.1:8765/api/respond`.

Engine ưu tiên dữ liệu đã nhập ở `data/knowledge_base/`. Khi cần đọc workbook mặc định, engine tìm trong `data/official/`, sau đó mới tìm trong `docs/` để hỗ trợ checkout cũ. Dashboard cũng nhận `--kb` trỏ tới workbook. Workbook Users dùng để tra hồ sơ theo loại ID phù hợp. Timestamp gốc của BTC dùng UTC+7.

## Chạy với Streaming Batch & Kiểm thử

```powershell
python -m unittest discover -s tests -v
python -m services.streaming batch tmp/demo-input.jsonl --handler services.ai_engine:respond --run-id luma-batch --output tmp/luma-out.jsonl
```
