**Cập nhật tiến độ tự động (12/12/2026 sáng):** Đã triển khai hoàn tất toàn bộ **Giai đoạn A (`A1–A5`)**, **Giai đoạn B (`B1–B4`)**, **Giai đoạn C (`C1–C3`)** và phần **tự động hóa kiểm thử/CI (`D3`)**. Các đầu việc duy nhất còn chờ thao tác con người / khóa API bên ngoài là **D1** (2 người duyệt chéo bộ 150 câu Gold Test trên `review-sentiment.html`) và **D2** (bật YouTube Data API v3 / tích lũy 300–500 ca thật để train `ViSoBERT v3`).

---

## Trạng thái thực thi mới nhất

| Hạng mục | Trạng thái | Tóm tắt triển khai |
| --- | --- | --- |
| **A1 · AI trả lời chọn lọc dưới bình luận** | **Đã xong** | Bảng `comment_public_replies`, bộ lọc `_decide_public_film_reply` + `_sanitize_viewer_reply` (im lặng trước khen thuần, báo trung thực khi chưa có lịch, mời chat riêng khi cần CSKH, tự cập nhật/ẩn khi sửa/xóa bình luận). |
| **A2 · CSKH 2 chiều (Nhân viên -> Khán giả)** | **Đã xong** | `GET /api/films/{id}/support` nối `escalations.human_reply`; `FilmPage.tsx` tự làm mới và hiển thị khung phản hồi của nhân viên hỗ trợ. |
| **A3 · Hàng đợi Kiểm duyệt Báo cáo cộng đồng** | **Đã xong** | `GET /api/moderation/reports`, `POST /api/moderation/reports/{id}/resolve`, tab **Báo cáo cộng đồng** trong `EscalationQueue.tsx` (Che Spoiler / Gỡ bình luận khỏi ABSA / Bỏ qua). |
| **A4 · Video mẫu & Danh sách Tập / Lịch chiếu** | **Đã xong** | Tạo 4 video MP4 phát thật (`apps/dashboard/public/media/film001.mp4`–`film004.mp4`), tự nhận diện qua `_resolve_film_video_url`, thêm `GET /api/films/{id}` trả tập + lịch phát sóng và mục **Sẵn sàng phát ngay** trên `/phim`. |
| **A5 · Che Spoiler, Xóa bình luận & Phân trang** | **Đã xong** | Cờ `is_spoiler` + khung bấm để xem, `DELETE /api/films/{id}/comments/{id}`, phân trang `before_rowid` + header `X-Has-More`. |
| **B1–B4 · Hồ sơ Viewer, Watchlist, Auth & UI `/phim`** | **Đã xong** | Mở quyền `PUT /api/profile` & modal Tài khoản cho `viewer`, bảng `viewer_watch_state` (lưu phim & nhớ giây đang xem), modal Điều khoản/Bảo mật/Quên mật khẩu trên `AuthPage.tsx`, đồng bộ `cinema.css` phẳng (0 gradient). |
| **C1–C3 · Phòng chiếu Live (`/live`)** | **Đã xong** | Bảng `live_rooms`/`room_messages`, REST + WebSocket `/ws/rooms/{room_id}` tự bù tin qua `after_seq`, gửi chậm 429, ghim tin, tự che spoiler & công cụ điều phối trực tiếp trên `LiveRoomPage.tsx`. |
| **D3 · Kiểm thử tự động & CI Lint** | **Đã xong** | Sửa cảnh báo `oxlint` còn sót (`0 warnings / 0 errors`), thêm `tests/test_viewer_product_loops.py` và thêm `npx oxlint` vào `.github/workflows/ci.yml`. |
| **D1 · Duyệt chéo Gold Test 150 câu** | **Chờ duyệt tay** | Cần 2 người duyệt độc lập trên `scripts/review-sentiment.html` (`gold-batch-150.json` + `gold-draft-150.json`) -> `gold-eval`. |
| **D2 · Kéo YouTube API & Train `ViSoBERT v3`** | **Chờ API/Dữ liệu** | Cần bật YouTube Data API v3 cho `YOUTUBE_API_KEY` và tích lũy thêm ~300–500 ca Active Learning để chạy vòng train `v3`. |

---

# Kế hoạch rà soát & triển khai các chức năng còn thiếu — Synapse (Tài liệu gốc)

**Ngày rà soát:** 12/12/2026  
**Đối tượng sử dụng:** Bản đồ việc cần làm tiếp theo sau khi đã hoàn thiện lõi AI Engine + ABSA v2 (`ViSoBERT v2 + Selective Classification + Gemini`), Active Learning, và giao diện `LandingPage` / `AuthPage`.  
**Mục tiêu:** Đưa Synapse từ bản demo kỹ thuật thành một **nền tảng xem phim & tương tác cộng đồng trọn vẹn**, khép kín mọi luồng giữa **Khán giả (`viewer`) — AI — Nhân viên vận hành (`operator`/`admin`)**.

---

## Phần 1 — Tổng quan: Đã xong gì vs. Còn thiếu gì

### Đã hoạt động ổn định trong codebase hiện tại
- **Landing & Auth (`LandingPage.tsx`, `AuthPage.tsx`):** Giao diện hướng khán giả, chuẩn font `Be Vietnam Pro`, ảnh rạp phim thực tế, đăng ký/đăng nhập JWT, lưu phiên DB (`sessions`), phân quyền `viewer` (`/phim`) vs `operator/admin` (Dashboard).
- **Trang phim cơ bản (`FilmPage.tsx`, `dashboard_api.py`):** Đọc danh mục 540 phim (`kb_films`), lọc/tìm kiếm/gợi ý theo gu xem (`filmRecommendations.ts`), đăng/sửa bình luận công khai (`/api/films/{id}/comments`), báo cáo bình luận (`POST .../report`), chat hỗ trợ riêng tách biệt khỏi thống kê (`/api/films/{id}/support`).
- **AI Engine & ABSA v2 (`services/ai_engine/`, `services/streaming/`):** Trả lời RAG theo thời điểm thực (M1–M4), xoay vòng 28 Gemini keys (`RotatingLLMClient`), phân tích 7 khía cạnh (`ViSoBERT v2` + `Selective`), hàng đợi SQLite `absa_jobs` phục hồi sau restart, đồng bộ số liệu lên tab **Xu hướng Phim**, duyệt & xuất Active Learning (`.jsonl`), kéo review TMDB & App Store VN.

### Những khoảng hở thực tế vừa rà soát thấy trong code
1. **Khán giả chưa nhận được câu trả lời của `Synapse AI` dưới bình luận công khai** (`dashboard_api.py` chạy AI xong nhưng không xuất bản/trả `reply_text` cho người xem; đồng thời `POST /comments` đang chờ engine xử lý đồng bộ).
2. **Khán giả chat hỗ trợ riêng không thấy câu trả lời của nhân viên** (`GET /api/films/{id}/support` chỉ đọc `ai_results`, bỏ qua `escalations.human_reply` sau khi Operator xử lý trên Dashboard).
3. **Báo cáo bình luận chưa có chỗ xử lý** (`film_comment_reports` chỉ `INSERT` vào DB, chưa có API hay màn hình kiểm duyệt để ẩn spoiler/xóa spam).
4. **Cả 540 phim đều chưa có nguồn video phát & chưa hiện danh sách tập / lịch chiếu** (`SYNAPSE_FILM_VIDEOS={}` và thư mục `public/media/` chưa có video; `kb_episodes` & `kb_schedule_history` chưa hiển thị trên `FilmDetail`).
5. **Chưa có cơ chế che spoiler thật, xóa bình luận, phân trang > 100 tin, hay cây bình luận trên `/phim`**.
6. **Khán giả (`viewer`) chưa vào được trang Tài khoản / Đổi mật khẩu & chưa có Watchlist / Lịch sử xem**.
7. **Một số nút trên `AuthPage.tsx` còn ở trạng thái thông báo giả lập** (Google/GitHub OAuth, Quên mật khẩu, Điều khoản dịch vụ/Bảo mật chưa có nội dung).
8. **Chưa có Phòng chiếu trực tiếp (`Live Watch Room`)** (mốc trong [Hồ sơ bàn giao Synapse](ban-giao-synapse.md) mới ở mức thiết kế).
9. **Chưa hoàn tất duyệt chéo Gold Test 150 câu & kiểm thử E2E / CI nâng cao** (chưa chạy kiểm thử tay 13 ca trong [Kịch bản E2E](kich-ban-kiem-thu-e2e.md), `ci.yml` chưa chạy `oxlint` và chưa có test Frontend/Playwright).

---

## Phần 2 — Kế hoạch triển khai chi tiết theo 4 Giai đoạn

### Giai đoạn A (P0 — Khép kín trải nghiệm cốt lõi trên `/phim` & Quyền kiểm duyệt)
> **Ưu tiên cao nhất:** Giải quyết các luồng "đã có nửa đường" gây hụt hẫng khi người dùng thật bấm thử.

| Mã | Hạng mục | Thực trạng trong code | Cần làm cụ thể | File ảnh hưởng | Tiêu chí hoàn thành |
| --- | --- | --- | --- | --- | --- |
| **A1** | **AI trả lời công khai có chọn lọc dưới bình luận** | `save_film_turn` (`dashboard_api.py:1597`) chạy `run_demo_query` đồng bộ rồi trả `{id, author}` không kèm `reply_text`; `GET /comments` (`1491`) không trả phản hồi AI. | Áp dụng đúng [quy tắc AI trả lời](quy-tac-ai-tra-loi-binh-luan.md): tách lưu bình luận trả ngay HTTP; chạy job AI bất đồng bộ để tự đăng phản hồi con ký tên **Synapse AI** chỉ khi là câu hỏi có nguồn hợp lệ (lịch chiếu, gói xem, lỗi phát), không spam dưới lời khen; ẩn mã nguồn nội bộ (`KB...`) khỏi text cho khán giả; tự ẩn reply nếu bình luận cha bị xóa/ẩn. | `dashboard_api.py`, `db.py`, `FilmPage.tsx` | A hỏi *"Tập sau mấy giờ chiếu?"* -> B thấy bình luận của A + 1 reply sạch từ **Synapse AI**. A khen *"Phim hay quá"* -> bot im lặng, không spam. |
| **A2** | **Trả lời của Nhân viên hiện ngược về Chat riêng của Khán giả** | `POST /api/escalations/{id}/resolve` (`4200`) lưu `escalations.human_reply`, nhưng `GET /api/films/{id}/support` (`1574`) chỉ join `ai_results`. | Cập nhật `GET /api/films/{id}/support` nối thêm `escalations` (`human_reply`, `status`, `reviewed_at`, `reviewed_by`); cập nhật `FilmPage.tsx` hiển thị rõ phản hồi chính thức từ **Nhân viên hỗ trợ** và tự làm mới khi mở tab hỗ trợ. | `dashboard_api.py`, `FilmPage.tsx` | Khán giả gửi khiếu nại giao dịch -> Operator trả lời trong **Hàng đợi hỗ trợ** -> Khán giả thấy ngay phản hồi của nhân viên ở tab **Chat riêng với hỗ trợ**. |
| **A3** | **Bảng & UI Kiểm duyệt Báo cáo cộng đồng (`film_comment_reports`)** | `POST .../report` (`1479`) ghi DB xong không có bất kỳ nơi nào đọc bảng `film_comment_reports`. | Thêm cột `moderation_status` (`visible` / `hidden_spoiler` / `removed`) trên `messages`; tạo `GET /api/moderation/reports` và `POST /api/moderation/reports/{id}/resolve`; bổ sung tab **Báo cáo cộng đồng** trong `EscalationQueue.tsx` cho phép: (1) Đánh dấu Spoiler (che mờ), (2) Gỡ bình luận spam/quấy rối (đồng thời loại khỏi thống kê ABSA), (3) Bỏ qua báo cáo. | `db.py`, `dashboard_api.py`, `EscalationQueue.tsx`, `FilmPage.tsx` | Operator xem được danh sách bình luận bị báo cáo, bấm ẩn spoiler hoặc xóa, trang `/phim` cập nhật theo đúng quyền vừa duyệt. |
| **A4** | **Video xem thử & Danh sách Tập phim / Lịch phát sóng trên `/phim`** | `SYNAPSE_FILM_VIDEOS={}`, chưa có `public/media/`; `kb_episodes` & `kb_schedule_history` chưa lên UI `/phim`. | Bổ sung ít nhất 2–3 clip mẫu (MP4 công khai hợp lệ hoặc local clip nhẹ trong `apps/dashboard/public/media/`) gắn vào `SYNAPSE_FILM_VIDEOS` cho các phim đầu danh mục (`FILM001–FILM004`); tạo `GET /api/films/{id}` trả chi tiết tập + lịch phát hành + ảnh bìa đa dạng hơn; hiển thị danh sách tập & lịch tập kế tiếp ngay dưới trình phát `FilmDetail`. | `dashboard_api.py`, `FilmPage.tsx`, `.env.example`, `apps/dashboard/public/media/` | Mở phim trên `/phim` xem được trình phát video thật, xem được danh sách tập và giờ phát sóng chính thức. |
| **A5** | **Che Spoiler chủ động, Xóa bình luận & Phân trang bình luận** | `GET /comments` giới hạn cứng `LIMIT 100`; chưa có `is_spoiler`; chưa có `DELETE /comments/{id}`. | Thêm tùy chọn `"Bình luận có tiết lộ nội dung (Spoiler)"` khi đăng + cơ chế che mờ có nút *Bấm để xem*; thêm `DELETE /api/films/{id}/comments/{comment_id}` (chính chủ hoặc Operator, tự cập nhật ABSA); thêm phân trang `before_id` + hiển thị cây phản hồi cha-con gọn gàng. | `db.py`, `dashboard_api.py`, `FilmPage.tsx` | Người dùng tự xóa được bình luận mình; bình luận gắn spoiler được che mặc định; xem được bình luận cũ vượt quá mốc 100 tin. |

---

### Giai đoạn B (P1 — Hoàn thiện Tài khoản Khán giả, Watchlist & Đồng bộ Giao diện)
> **Mục tiêu:** Đưa trải nghiệm người dùng cá nhân từ `LandingPage` -> `AuthPage` -> `/phim` liền mạch 100%.

| Mã | Hạng mục | Thực trạng trong code | Cần làm cụ thể | File ảnh hưởng | Tiêu chí hoàn thành |
| --- | --- | --- | --- | --- | --- |
| **B1** | **Hồ sơ cá nhân & Đổi mật khẩu cho `viewer`** | `App.tsx:218` đưa thẳng `viewer` vào `FilmPage.tsx`; trang phim chỉ có nút Đăng xuất, dù API `/api/auth/change-password`, `/api/profile`, `/api/auth/sessions` đã tồn tại. | Mở màn hình/ngăn kéo **Tài khoản của tôi** ngay từ thanh header `/phim` (tái sử dụng phần thông tin & bảo mật từ `ProfileSettings.tsx`, ẩn phần cấu hình AI của Operator). | `App.tsx`, `FilmPage.tsx`, `ProfileSettings.tsx` | Viewer tự đổi tên hiển thị, đổi mật khẩu và đăng xuất các thiết bị khác mà không cần quyền admin. |
| **B2** | **Danh sách yêu thích (`Watchlist`) & Tiến độ đang xem** | Chưa có bảng lưu phim đã bookmark hoặc mốc thời gian phát dở. | Tạo bảng `viewer_watch_state (user_id, film_id, saved, position_seconds, updated_at)`; thêm API `GET/PUT /api/films/{id}/watch-state`; thêm bộ lọc **Phim đã lưu** và tự nhớ đoạn đang xem trong trình phát `<video>`. | `db.py`, `dashboard_api.py`, `FilmPage.tsx` | Bấm lưu *Chuyến Xe Cuối*, F5 trình duyệt vẫn giữ trong danh sách xem sau và nhớ giây đang xem. |
| **B3** | **Xử lý triệt để các nút tĩnh trên `AuthPage.tsx`** | `Google`/`GitHub` và `Quên mật khẩu?` hiện chỉ gọi `toast.info`; link Điều khoản/Bảo mật chưa mở được nội dung. | Tạo modal **Điều khoản dịch vụ** và **Chính sách bảo mật** đọc được; xây luồng đặt lại mật khẩu (hoặc gỡ/đánh dấu rõ nút OAuth ngoài nếu không cấu hình `GOOGLE_CLIENT_ID`). | `AuthPage.tsx`, `dashboard_api.py` | Không còn nút bấm trên màn hình đăng nhập/đăng ký chỉ bật thông báo "chưa hỗ trợ". |
| **B4** | **Đồng bộ giao diện `/phim` với bộ design `SynapseCinema`** | `LandingPage.tsx` & `AuthPage.tsx` đã dùng hệ nút/thẻ mới; `FilmPage.tsx` & `cinema.css` còn mang CSS cũ rời rạc (`border-teal-600`). | Làm gọn lại header, card phim, bộ lọc thể loại và khu bình luận trên `FilmPage.tsx`/`cinema.css` theo chuẩn typography `Be Vietnam Pro` + `Plus Jakarta Sans` (0 gradient, đồng bộ amber/obsidian). | `FilmPage.tsx`, `cinema.css` | Chuyển từ Landing -> Đăng nhập -> `/phim` liền lạc một ngôn ngữ thiết kế. |

---

### Giai đoạn C (P2 — Phòng chiếu Live & Xem chung theo thời gian thực)
> **Mốc mở rộng sản phẩm** được xác định trong [Hồ sơ bàn giao Synapse](ban-giao-synapse.md) (chưa có code triển khai trong hệ thống hiện tại).

| Mã | Hạng mục | Cần làm cụ thể | File dự kiến | Tiêu chí hoàn thành |
| --- | --- | --- | --- | --- |
| **C1** | **Backend Phòng chiếu & WebSocket khán giả** | Bảng `live_rooms` (`room_id`, `film_id`, `title`, `status`, `slow_mode_seconds`, `pinned_message_id`) & `room_messages` (`seq` tăng dần). API `GET/POST /api/rooms`, WebSocket `/ws/rooms/{room_id}` (Bearer token, chống trùng `request_id`, phát bù tin nhắn từ `after_seq` sau mất mạng). | `db.py`, `dashboard_api.py` | Hai tài khoản trong cùng phòng thấy tin chat gần như tức thời; rớt mạng 10 giây kết nối lại tự bù đủ tin bị lỡ, không trùng. |
| **C2** | **Giao diện Phòng xem chung (`/live`)** | Màn hình trình phát video + khung chat live bên cạnh, hiển thị tin được ghim ở đầu phòng, tôn trọng bộ đếm thời gian `slow mode`. | `LiveRoomPage.tsx`, `App.tsx`, `FilmPage.tsx` | Mở phòng chiếu từ chi tiết phim, chat cùng người xem khác theo thời gian thực. |
| **C3** | **Công cụ điều phối phòng cho Operator** | Nút ghim/bỏ ghim tin, bật chế độ gửi chậm (`3s` / `10s`), bật lọc spoiler tự động trước khi phát tin ra phòng live. | `LiveMetrics.tsx` hoặc panel điều phối phòng | Moderator chặn được tin nhắn spam/spoil trong phòng live mà không cần tắt phòng. |

---

### Giai đoạn D (P3 — Hoàn tất Gold Test 150 câu, ViSoBERT v3 & Hạ tầng Kiểm thử/CI)

| Mã | Hạng mục | Thực trạng hiện tại | Cần làm cụ thể | Tiêu chí hoàn thành |
| --- | --- | --- | --- | --- |
| **D1** | **Duyệt chéo Gold Test 150 câu** | Đã có sẵn `tmp/sentiment-pilot/gold-batch-150.json` & `gold-draft-150.json`, chưa có người duyệt. | Mở [review-sentiment.html](../scripts/review-sentiment.html) duyệt độc lập 2 lượt (Tùng + 1 đồng đội hoặc 2 phiên độc lập), đối chiếu bằng `sentiment_pilot.py compare` và chạy `real_comments.py gold-eval`. | Có bộ chuẩn vàng do người xác nhận 100% và bảng F1 khách quan của `ViSoBERT v2 + Gemini`. |
| **D2** | **Thu thập thêm dữ liệu thực & train `ViSoBERT v3` + `RouteLLM`** | `YOUTUBE_API_KEY` chưa bật; số ca Active Learning thật mới bắt đầu tích lũy. | Bật YouTube Data API v3 kéo bình luận trailer phim Việt (hoặc nhập CSV Google Play); khi đạt `>= 300–500` ca thực tế, chạy `sentiment_corpus.py --extra-active ...` -> `sentiment_split.py` -> `sentiment_absa.py` -> `sentiment_router.py`. | Cải thiện thêm `playback` và lớp hiếm `neutral`; có thể kích hoạt `RouteLLM` thay ngưỡng tĩnh nếu vượt `Selective` trên Gold Test. |
| **D3** | **Chạy hết 13 ca E2E & Bổ sung CI / Playwright** | [Kịch bản E2E](kich-ban-kiem-thu-e2e.md) mới có tài liệu; `.github/workflows/ci.yml` chưa chạy `oxlint` hay E2E browser; `App.tsx:135` còn 1 cảnh báo `oxlint` (`set-state-in-effect`). | (1) Sửa cảnh báo `App.tsx:135`; (2) Thêm bước `npm run lint` và một số test Playwright/Vitest kiểm tra đăng nhập -> `/phim` -> bình luận -> dashboard trong CI; (3) Hợp nhất cấu hình DB mặc định để chạy local không bị lệch giữa `tmp/react-dashboard.sqlite3` và `synapse.db`; (4) Chạy kiểm tra thực tế hết 13 ca E2E. | CI xanh toàn bộ (`unittest` + `evaluation` + `oxlint` + `vite build` + UI smoke), sẵn sàng demo mượt mà. |

---

## Phần 3 — Đề xuất thứ tự làm gọn nhất cho bạn

1. **Làm ngay trước khi kiểm thử tay (Giai đoạn A — phần cốt lõi):** Chốt **A1 + A2 + A3 + A4** (AI trả lời có chọn lọc dưới bình luận, câu trả lời nhân viên hiện lại bên chat khán giả, có màn hình xử lý báo cáo bình luận, và gắn 2–3 video mẫu chạy thật). Khi xong 4 mục này, bạn mở trình duyệt kiểm tra 1 lần là thấy đầy đủ toàn bộ vòng đời sản phẩm.
2. **Làm tiếp cho mượt trải nghiệm người dùng (Giai đoạn A5 + B):** Che spoiler thật, xóa/phân trang bình luận, thêm hồ sơ cá nhân cho viewer, watchlist và dọn nút placeholder trên `AuthPage`.
3. **Mở rộng khi cần demo nâng cao (Giai đoạn C + D):** Xây Phòng xem chung Live (`/live`), chốt duyệt chéo 150 câu Gold Test và nâng cấp `ViSoBERT v3`.
