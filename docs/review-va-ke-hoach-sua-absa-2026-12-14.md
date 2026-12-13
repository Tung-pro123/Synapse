# Synapse · Review sau Gemini và kế hoạch sửa ABSA

Ngày 14/12/2026. Mốc đối chiếu là `main` tại `0f3617e` cùng 24 file đã sửa và 4 file mới chưa được Git theo dõi, trước khi thêm tài liệu này. Số dòng dưới đây thuộc bản đó. Tìm theo tên hàm nếu code đã đổi.

**Quyết định đề xuất** — Giữ ViSoBERT v2 làm bản đang dùng. Hoãn chạy lịch tự thay model và tránh dùng nút sửa nhanh để tạo nhãn huấn luyện cho đến khi các mục P0 đạt. Cần hoàn thành cả P1 trước khi cho phép tự động thay model. Chưa có bằng chứng v3 tốt hơn v2.

## Cách giao việc cho model khác

Dùng một phiên cho một mã việc. Nếu chỉ muốn dùng một model, chọn `gpt-6.2-sol` ở mức `medium`, tăng lên `high` cho E, F, G khi cần. Nếu có đủ lựa chọn, dùng bảng bên dưới. Đây là đề xuất phân bổ theo độ khó, chi phí thực còn tùy tài khoản và lượng ngữ cảnh.

| Thứ tự | Việc | Mức | Model và effort đề xuất | Phụ thuộc |
| --- | --- | --- | --- | --- |
| A | Nâng cấp DB cũ | P0 | gpt-6-luna · medium | Làm đầu tiên |
| B | Chặn thay model khi thiếu bằng chứng | P0 | gpt-6.2-sol · medium | A |
| C | Bảo toàn nhãn người duyệt | P0 | gpt-6.2-sol · medium | A |
| D | Theo dõi đúng phiên bản mẫu đã dùng | P0 | gpt-6.2-sol · high | A, C |
| E | Nạp đúng model và phục hồi khi lỗi | P0 | gpt-6.3-astra · high | B, D |
| F | Tách dữ liệu học và kiểm định | P1 | gpt-6.2-sol · high | B, D |
| G | Chọn ngưỡng, đo chi phí và chất lượng | P1 | gpt-6.2-sol · high | F, H |
| H | Cache Gemini, ngân sách, chế độ chạy thử | P1 | gpt-6.2-sol · medium | A, làm trước G |
| I | Độ ổn định giao diện và tác vụ nền | P2 | gpt-6-luna · medium | Chia theo từng tiểu mục |

**Prompt dùng lại** — Thay A bằng mã việc muốn giao. Mở phiên trong đúng workspace có các thay đổi của Gemini. Nếu chuyển máy, kiểm tra cả bốn file mới ở cuối tài liệu.

> Hãy thực hiện duy nhất mục A trong docs/review-va-ke-hoach-sua-absa-2026-12-14.md. Chỉ đọc phần quy ước, mục đang làm và các hàm, test liên quan. Kiểm tra trạng thái Git trước khi sửa, giữ thay đổi sẵn có. Viết test tái hiện trước, sửa tối thiểu, chạy test mục tiêu rồi báo bằng tiếng Việt trong 8 dòng gồm file đã sửa, kết quả, rủi ro còn lại. Chỉ dùng DB, thư mục model và cache tạm trong test. Không chạy huấn luyện thật, gọi API tính phí, thay model đang phục vụ, in bí mật, commit hay push.

Để giảm token, dùng `rg -n '^## '` tìm mục, đọc theo dòng. Không nạp toàn bộ lịch sử chat, diff UI, bộ dữ liệu hay JSON dự đoán vào prompt. Chạy test liên quan sau từng việc và toàn bộ khi kết thúc P0, P1. Nếu model gặp bế tắc, chuyển đúng test thất bại và phần diff liên quan sang mức cao hơn.

## Quy ước và kết quả kiểm tra

- `stream/` bên dưới chỉ `services/streaming/`, `api/` chỉ `services/sync_and_eval/`, `ui/` chỉ `apps/dashboard/src/components/`. File test chính là `tests/test_active_learning_retrain.py`.
- ABSA tách ý kiến theo khía cạnh. Một bình luận có thể vừa khen phim vừa chê chất lượng phát. Gold là nhãn đã được người duyệt xác nhận. Silver là nhãn máy chưa duyệt. Router quyết định có gọi thêm Gemini. Manifest là file trỏ đến phiên bản model và router đang dùng.
- Phần nên giữ gồm hàng đợi SQLite, xử lý ngoài luồng HTTP, lưu cả dự đoán local và Gemini, huấn luyện offline theo lô, giảm trọng số Silver và nạp thử trước khi đổi đối tượng model trong bộ nhớ.
- Đã chạy 84 test Python trong 112 giây. 83 đạt, 1 bỏ qua do Ollama không phục vụ `nomic-embed-text:latest`. Frontend build và lint trả mã 0, còn cảnh báo. Chưa chạy trình duyệt, train v3 hay kiểm tra tải cao. Test hiện tại dùng hàm giả cho một số bước quan trọng.
- DB cấu hình `tmp/react-dashboard.sqlite3` lúc đọc chưa có hàng phân tích ABSA, còn schema cũ. Chưa có `tmp/sentiment-models/active_manifest.json`. Đây là trạng thái file local lúc kiểm tra, chưa xác nhận tiến trình web đang phục vụ DB nào.

### Đo lại bằng dữ liệu đã lưu

Ghép theo ID 205 dòng test có đủ dự đoán v2 và Gemini, đối chiếu cả nội dung và câu cha. Dùng logic selective của runtime khi cho phép gọi LLM, tức độ tin cậy nhỏ hơn ngưỡng hoặc model báo chưa chắc. Tính bằng `_fuse_hybrid_predictions`. Không phát sinh cuộc gọi Gemini mới trong phép đo này.

| Chiến lược | Số câu chuyển Gemini | F1 macro 6 khía cạnh phim ↑ | F1 macro phát video ↑ | Lỗi tổng hợp ↓ | Cải thiện / tệ đi | Token ước tính / 1.000 câu |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Local v2 | 0 | 0,5762 | 0,7451 | 0,1412 | 0 / 0 | 0 |
| Selective 0,5488 từ file router | 39 (19,02%) | 0,6405 | 0,7709 | 0,1117 | 18 / 7 | 164.937 |
| Selective 0,65 theo cấu hình | 61 (29,76%) | 0,6297 | 0,8375 | 0,1135 | 22 / 13 | 251.995 |

Ở 0,5488, mức token ước tính giảm khoảng 34,5% so với 0,65, đồng thời F1 phát video giảm 0,0666. Không tự đổi ngưỡng theo phép đo này. Mẫu gồm 120 dòng ViMovieABSA và 85 dòng có nguồn nhãn `codex_*`. Báo cáo cũ dùng chính tập test để chọn ngưỡng, lấy đúng 41 câu có điểm thấp nhất. Các số trên chỉ giúp chọn hướng thử nghiệm. Cải thiện hoặc tệ đi được tính khi chênh lệch lỗi tổng hợp vượt 0,05.

Có thể tái lập trong PowerShell tại gốc repo nếu còn các file local dưới `tmp`.

```powershell
@'
from pathlib import Path
from services.streaming.data_io import read_rows
from services.streaming.sentiment_router import _fuse_hybrid_predictions
p = Path("tmp/sentiment-pilot")
local = {r["id"]:r for r in read_rows(Path("tmp/sentiment-models/visobert-absa-v2/test_predictions.jsonl"))}
teacher = {r["id"]:r for r in read_rows(p/"teacher-gemini-35-flash-lite.jsonl")}
rows = [r for r in read_rows(p/"splits-v2/test.jsonl") if r["id"] in teacher and r["id"] in local]
assert len(rows) == 205
lp = [local[r["id"]] for r in rows]
tp = [teacher[r["id"]] for r in rows]
assert all(r["text"] == t["text"] and (r.get("parent_text") or "") == (t.get("parent_text") or "") for r,t in zip(rows,tp))
for tau in (0, 0.5488, 0.65):
    mask = [tau > 0 and (v["min_film_aspect_confidence"] < tau or v["uncertain"]) for v in lp]
    print(tau, _fuse_hybrid_predictions(rows, lp, tp, mask)[1])
'@ | .\.venv\Scripts\python.exe -
```

## A · Nâng cấp SQLite

**Đã tái hiện** — Tạo DB tạm bằng `SCHEMA_SQL` từ commit `0f3617e`, sau đó gọi `init_db` hiện tại. SQLite báo `no such column: consumed_by_run_id`. Trong `api/db.py:267,363,410–416`, index dùng cột mới trước khi chạy ALTER.

1. Bỏ lệnh tạo `idx_comment_absa_al_batch` quá sớm. Tạo index sau khi đã bảo đảm mọi cột phụ thuộc tồn tại. Đồng bộ logic với `_ensure_retrain_tables_sync` trong `stream/sentiment_retrain.py`.
2. Thêm fixture tối giản schema cũ có một dòng nhãn thật giả lập. Không dùng Git, DB local hay mạng khi chạy test.
3. Nghiệm thu trên DB mới, DB cũ, DB đã nâng cấp dở. Gọi init hai lần, xác nhận dòng cũ còn nguyên, cột và index đúng, worker ghi được bản mới. Không xóa DB để chữa lỗi.

## B · Chặn thay model khi thiếu bằng chứng

**Đã tái hiện** — `evaluate_promotion_gate(None, {})` và `evaluate_promotion_gate({}, {})` đều trả `passed=True`. Xem `stream/sentiment_retrain.py:286–298,353–385,611–638`.

1. Phân biệt điểm thật bằng 0 với trường bị thiếu. Kiểm tra kiểu, số hữu hạn, phạm vi, số mẫu, số nhóm và mã băm tập đánh giá. Chặn khi thiếu báo cáo chuẩn hoặc ứng viên, khác tập hay khác cách tính. Với v2 cũ, bổ sung bước tái đánh giá trên cùng tập nếu thiếu metadata.
2. Nếu chưa có tập hồi quy độc lập, ghi rõ chưa đánh giá được và chỉ lưu ứng viên để xem xét. Cần có đường khởi tạo thủ công riêng nếu triển khai lần đầu.
3. Thử thiếu từng trường, NaN, vô cực, thiếu checkpoint, kết quả bằng ngưỡng và dưới ngưỡng. Mọi ca không đủ căn cứ phải giữ nguyên manifest, model trong RAM và dấu đã dùng. Cập nhật các test cũ đang giả lập báo cáo sơ sài.

## C · Bảo toàn nhãn khi duyệt

**Đã tái hiện qua API** — Gửi câu có hai nhãn, sau đó gửi payload như nút “Sửa lỗi phát”. Cặp cờ khen phim và lỗi phát đổi từ (1,1) thành (0,1). Nút tạo danh sách mới chỉ chứa một nhãn. Nút “Đúng” còn có thể biến dòng đang xử lý thành Gold với intent `other`.

1. Đọc `ui/TrendsAnalytics.tsx:255–277,1016–1125` và `api/dashboard_api.py:1850,2573–2638,2708–2794`. Dùng chung một trình sửa cho cả hai khu. Sửa đúng khía cạnh đã chọn, giữ các ý định và khía cạnh còn lại, cho chọn đoạn bằng chứng và xem trước khi lưu. Xử lý emoji khi chuyển vị trí ký tự JS sang Python.
2. Tách job đang chờ khỏi danh sách có thể xác nhận. Lọc tin đã gỡ, phiên bản cũ và hỗ trợ riêng. Gửi phiên bản nội dung và phiên bản nhãn khi sửa, kiểm tra trong giao dịch. Trả 409 nếu có thay đổi đồng thời. Hiển thị lỗi và giữ bản nháp.
3. Trả tổng số cần duyệt trước LIMIT. UI đang lấy 6, hiển thị 4 và báo tổng bằng độ dài trang. Kiểm tra với 12 dòng, phân trang và bộ lọc thời gian.
4. Nghiệm thu với “Phim hay nhưng app cứ đứng hình, tập sau ra khi nào?”. Sau sửa còn khen phim, lỗi phát và ý định hỏi lịch. Không ghi đè snapshot máy. Kiểm tra hai người duyệt cùng lúc, comment đã sửa hoặc bị gỡ trong lúc mở form.

## D · Chỉ đánh dấu đúng mẫu và phiên bản đã dùng

**Đã tái hiện** — Sửa lại Gold sau khi gắn `consumed_by_run_id` vẫn giữ dấu cũ. Ngoài ra, bộ đếm lấy dòng thô, bộ xuất loại trùng theo text và bộ chia còn loại thêm dòng. Hiện mọi ID xuất đều có thể bị đánh dấu kể cả dòng bị loại sau đó.

1. Đọc `stream/sentiment_retrain.py:142–187,239–263,480–539,674–675`, `stream/real_comments.py:503–625`, `stream/sentiment_split.py:524–576,675–689`, `api/dashboard_api.py:196–208`.
2. Tách tập dùng lại để train tích lũy khỏi tập mới để kích hoạt lô. Đếm mẫu mới hợp lệ sau lọc, chuẩn hóa và tách tập. Ghi lý do loại trùng, cấm rò rỉ, thiếu nhãn. Xử lý câu giống chữ nhưng khác câu cha, giữ ưu tiên Gold trong cùng ngữ cảnh.
3. Lưu danh sách mẫu được chấp nhận cùng `message_id`, `content_version`, phiên bản hoặc hash nhãn. Chỉ cập nhật khi phiên bản còn khớp, chưa dùng và còn đủ điều kiện. Sửa Gold có thay đổi phải cho vào lô mới. Gửi lại nội dung y hệt giữ nguyên trạng thái.
4. Thử lô toàn trùng, ca bị loại sau split, sửa trong lúc train, Gold sửa lần hai, chạy lại sau gián đoạn và hai kỳ nối tiếp. Không kích hoạt vô hạn, không bỏ sót bản sửa và không ghi đè lịch sử lô cũ.

## E · Nạp model an toàn và phục hồi

**Đã tái hiện bằng fixture tạm** — Giả lập reload trả `ok=False` với lỗi HTTP 422. Hàm vẫn báo `promoted`, ghi manifest và đánh dấu 205/205 dòng giả lập. Với cấu hình hiện tại, hàm phân giải đường dẫn ghép model v3 giả lập với router Gemini v2. Khi kiểm tra không thấy token reload trong cấu hình local.

1. Đọc `stream/sentiment_retrain.py:422–434,660–728`, `stream/sentiment_runtime.py:278–308,340–363,412–449`, `api/dashboard_api.py:2817–2840`, `.env.example` và script nightly. Giữ kiểm tra quyền hiện có.
2. Mặc định chỉ tạo ứng viên. Tách trạng thái chuẩn bị, chờ xác nhận, thành công và thất bại. Tạo run ID duy nhất, chống ghi đè thư mục cũ. Ghi nhật ký để khôi phục sau khi tiến trình dừng.
3. Dùng một bộ model, tokenizer, router, ngưỡng và mã phiên bản nhất quán. Khi cấu hình ghim v2 xung đột, dừng rõ lý do. Kiểm tra đường dẫn trong thư mục ứng viên, file và hash trước khi warmup. Không nhận đường dẫn tùy ý từ client.
4. Đề xuất API nhận run ID, nạp thử từ manifest ứng viên, giữ bộ cũ để quay lại. Kiểm tra phản hồi gồm `reloaded`, run ID, model và router đúng. Chỉ xác nhận thành công và cập nhật dấu đã dùng sau khi kiểm chứng. Nếu mất phản hồi, đối chiếu trạng thái runtime trước khi thử lại. Khi lỗi phải phục hồi cả RAM, manifest và trạng thái DB, kể cả khi khởi động lại. Nếu có nhiều worker cần xác nhận từng worker hoặc giới hạn chế độ tự động cho một worker.
5. Test thiếu token, 401/422, timeout sau khi server đã đổi, trả 200 sai run ID, router v2 với model v3, file hỏng, lỗi DB giữa hai lô ghi, mất điện giả lập và nạp thành công. Tách lỗi reload khỏi test B bằng hai báo cáo hợp lệ. Chạy đồng thời nhiều lượt đọc để phát hiện trộn phiên bản. Không đưa token vào log.

Mặc định lệnh retrain chỉ chuẩn bị ứng viên. Khi có chủ đích kích hoạt trên dashboard một worker, dùng `--promote --reload-url` với URL reload của dashboard và token loopback đã cấu hình. Nếu yêu cầu bị gián đoạn, dùng `--resume-run RUN_ID --reload-url` để xác nhận lại và ghi nhận mẫu. Lệnh resume dùng lại checkpoint và báo cáo, không chạy train. Máy huấn luyện và dashboard cần dùng chung thư mục ứng viên dưới thư mục manifest.

## F · Tách dữ liệu huấn luyện và kiểm định

**Đã tái hiện** — Trong 10 Gold từng chuyển Gemini của fixture, 8 nằm trong train và 2 trong validation, cả 10 lại dùng chấm cổng hồi quy. Router còn dùng test để chọn chiến lược và ngưỡng. Một số nhãn do Gemini tạo cũng được dùng làm đáp án để chấm chính Gemini.

1. Đọc `stream/sentiment_retrain.py:506–539,617–635`, `stream/sentiment_router.py:707–743,974–1056`, `stream/real_comments.py:630–725`, `stream/sentiment_absa.py:174–186,923`.
2. Chọn trước một tập Gold độc lập theo nhóm hội thoại, quan hệ cha con, ID gốc và văn bản chuẩn hóa. Loại cả nhóm khỏi train, calibration và feedback router. Cố định danh sách và hash cho các lần so sánh. Giữ bộ test v2 làm mốc lịch sử. Tạo tập cuối mới vì mốc cũ đã được dùng chọn ngưỡng.
3. Tách dữ liệu fit router, chọn ngưỡng và đánh giá cuối. Dùng dự đoán ngoài mẫu cho dữ liệu fit router. Chỉ kết luận Gemini thắng khi có dự đoán của cả hai và nhãn độc lập. Thiếu teacher hoặc chỉ có Silver thì ghi chưa xác định. Không gán thắng mặc định.
4. Thống nhất phân loại nguồn `codex_draft`, `codex_authored*`, `codex_curated*`, Silver, Gold và upstream. Báo riêng từng nguồn. Bỏ fallback tự dùng toàn bộ validation khi hết mẫu đủ chuẩn. Tái đánh giá hai phiên bản trên cùng tập và cùng chính sách.
5. Test giao giữa các nhóm bằng 0, thay nhãn test không làm đổi chiến lược, feedback chưa duyệt không thành đáp án chuẩn, một nhóm có nhiều bản sửa không xuất hiện hai phía. Không dùng tập cuối để ra quyết định hằng đêm.

## G · Tối ưu chất lượng và chi phí theo đúng luồng thật

1. Dùng chung hàm quyết định cho `stream/sentiment_runtime.py:705–732`, `stream/sentiment_router.py:853–888` và `stream/sentiment_retrain.py:301–349`. Hiện ba nơi lần lượt dùng ngưỡng runtime, chọn top k và mặc định 0,72. Kiểm tra bằng điểm bằng ngưỡng, đồng điểm, uncertain, teacher lỗi và khi tắt LLM.
2. Thử local, selective hiện có, selective xét thêm playback và ý định, RouteLLM. Điểm local tại `stream/sentiment_absa.py:486–528` chỉ xét sáu khía cạnh phim. Đo riêng lỗi phát, mỉa mai, câu hỏi và câu đa ý. Đừng hiển thị hằng số 0,9 của teacher như xác suất đã hiệu chỉnh.
3. Chọn trên calibration với các mức ngân sách đề xuất 10%, 20%, 30%. So sánh tỷ lệ gọi thật, token/1.000 câu gồm retry, độ trễ p50/p95, F1 phim, F1 lỗi phát, khen nhầm, ý định, số ca sửa đúng và làm tệ đi. Chốt trước giới hạn suy giảm, báo số mẫu mỗi nhóm. Chưa đủ mẫu thì giữ v2.
4. Nghiệm thu khi cùng đầu vào và cấu hình cho cùng quyết định ở runtime và đánh giá. So sánh cả hệ thống local + router + teacher dự phòng, kiểm định trên tập độc lập sau khi khóa cấu hình. Không suy từ F1 sang phần trăm chính xác.

## H · Giảm chi phí Gemini

1. `stream/sentiment_router.py:316–386` tra cache chỉ bằng ID. Dùng khóa gồm nội dung, câu cha, provider, model, phiên bản prompt và schema. Xác thực output trước khi tái dùng. Hai ID giống nhau nhưng nội dung khác phải trượt cache. Không tự nhận cache cũ khi thiếu metadata.
2. `stream/sentiment_retrain.py:41` trỏ tới `teacher-gemini-cache.jsonl`, trong máy có `teacher-gemini-35-flash-lite.jsonl`. Với split v2, mặc định benchmark chọn 681 lượt đầu vào trước khi trừ cache. Thêm chế độ chỉ thống kê cache trúng, thiếu và dự kiến token, không gọi mạng hay train. Không tự đổi tên file để coi như hợp lệ.
3. Giới hạn lượt, token và retry theo lô, tôn trọng thời gian chờ của provider. Khi hết ngân sách, dừng có thể tiếp tục và chặn tự thay model nếu chưa đánh giá đủ. Có test client giả đếm cả lần gọi lại và ca chạy lại cùng đầu vào phát sinh 0 cuộc gọi mới khi cache hợp lệ đầy đủ.

## I · Các việc độc lập sau P0

- **I1** — `ui/FilmPage.tsx:1336–1395` có nguy cơ phản hồi GET cũ ghi đè tin vừa gửi. Mô phỏng mạng chậm, GET về sau POST, chuyển phim lúc đang gửi và retry khi mất phản hồi. Hợp nhất theo ID, tái sử dụng request ID cho lần gửi lại cùng tin, giữ bản nháp mới. Đây là rủi ro đọc từ code, chưa tái hiện bằng trình duyệt.
- **I2** — `stream/sentiment_retrain.py:82–113` có khoảng thời gian file khóa đã tạo nhưng chưa ghi PID. Thử hai tiến trình khởi động đồng thời, dùng khóa hệ điều hành hoặc kiểm tra chủ sở hữu trước khi thu hồi. Đo thời gian đếm mẫu và chi phí đọc manifest trên mỗi bình luận trước khi tối ưu.
- **I3** — Build có gói JS chính khoảng 1.072 kB trước gzip. Đo tải trang khán giả, cân nhắc tải dashboard và biểu đồ khi cần. Kiểm tra cảnh báo hook trong LiveMetrics, cảnh báo Vite về `__dirname` và khoảng trắng cuối dòng 3 trong `docs/kich-ban-kiem-thu-e2e.md`. Tách riêng thay đổi giao diện khỏi pipeline ML.

## Kiểm tra bàn giao

Tại mốc review, bốn file mới chưa được theo dõi là `services/streaming/sentiment_retrain.py`, `tests/test_active_learning_retrain.py`, `scripts/run-nightly-absa-retrain.ps1` và `docs/ke-hoach-retrain-tu-gemini-active-learning.md`. Chỉ clone commit gốc sẽ thiếu chúng. Không đưa `.env`, DB, token hay checkpoint vào Git.

```powershell
git status --short
$py = '.\.venv\Scripts\python.exe'
$env:HF_HUB_OFFLINE = '1'
$env:SYNAPSE_ABSA_TEACHER_ENABLED = '0'
& $py -m unittest discover -s tests -p 'test_active_learning_retrain.py' -v
& $py -m unittest discover -s tests -p 'test_sentiment*.py'
& $py -m unittest discover -s tests
npm.cmd --prefix apps/dashboard run build
npm.cmd --prefix apps/dashboard run lint
git diff --check
```

Sau P0, thử một vòng đầy đủ với DB tạm, teacher giả và cả hai kết quả nạp thành công hoặc thất bại. Sau P1 mới cân nhắc chạy một ứng viên thật có giới hạn chi phí trong môi trường riêng, đối chiếu v2, thử quay lại v2 rồi quyết định có bật lịch hay không.
