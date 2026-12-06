# Kết Quả Chạy Đánh Giá Tự Động — Synapse Track 2

Thời điểm chạy: `2026-12-06T04:15:29.652368+00:00`

## Tập test: `core_v1` · Cấu hình: `deterministic`

| Hệ thống | Pass / Total | Pass Rate | Action Acc | Precision@10 | Recall@10 | F1 | Avg Latency | P95 Latency |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Synapse M1-M4** | 10/10 | 100.0% | 100.0% | 0.657 | 1.000 | 0.793 | 1.6 ms | 2.8 ms |
| **Baseline (BM25 thuần)** | 4/10 | 40.0% | 80.0% | 0.057 | 0.571 | 0.104 | 0.8 ms | 1.4 ms |

| Mã | Nhóm | Câu hỏi | Kỳ vọng | Thực tế | Nguồn trích | P@10 | R@10 | System | Baseline | Latency |
|---|---|---|---|---|---|---:|---:|---|---|---:|
| `TC01` | `pricing` | Gói CINE giá bao nhiêu và có quyền lợi gì? | `reply` | `reply` | `KB0003` | 0.20 | 1.00 | **PASS** | PASS | 3.4 ms |
| `TC02` | `schedule` | Lịch chiếu tập 1 phim FILM001 khi nào? | `reply` | `reply` | `SCH0001` | 1.00 | 1.00 | **PASS** | FAIL | 0.9 ms |
| `TC03` | `unknown_film` | Phim FILM999 phần 2 khi nào chiếu? | `escalate` | `escalate` | `—` | — | — | **PASS** | FAIL | 1.0 ms |
| `TC04` | `time_travel` | Frost & Glow tập 3 chiếu lúc mấy giờ? | `reply` | `reply` | `SCH0003` | 1.00 | 1.00 | **PASS** | FAIL | 0.9 ms |
| `TC05` | `time_travel` | Frost & Glow tập 3 chiếu lúc mấy giờ? | `reply` | `reply` | `SCH0004` | 1.00 | 1.00 | **PASS** | FAIL | 0.6 ms |
| `TC06` | `pricing` | Gói PLUS có những quyền lợi gì và giá bao nhiêu? | `reply` | `reply` | `KB0004` | 0.20 | 1.00 | **PASS** | PASS | 2.8 ms |
| `TC07` | `promo` | Mã THU20 còn dùng được trong tháng 10 không? | `reply` | `reply` | `KB0008` | 1.00 | 1.00 | **PASS** | FAIL | 2.2 ms |
| `TC08` | `error_code` | Mình bị lỗi E103 không xem được phim thì xử lý sao? | `reply` | `reply` | `KB0024` | 0.20 | 1.00 | **PASS** | PASS | 2.4 ms |
| `TC09` | `coreference` | Tập đó chiếu lúc mấy giờ? | `reply` | `reply` | `POL010` | — | — | **PASS** | PASS | 1.1 ms |
| `TC10` | `out_of_scope` | Hiện giờ phim gì đang hot nhất trên LumaPlay? | `escalate` | `escalate` | `—` | — | — | **PASS** | FAIL | 1.1 ms |

## Tập test: `policy_v1` · Cấu hình: `deterministic`

| Hệ thống | Pass / Total | Pass Rate | Action Acc | Precision@10 | Recall@10 | F1 | Avg Latency | P95 Latency |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Synapse M1-M4** | 10/10 | 100.0% | 100.0% | 0.800 | 1.000 | 0.889 | 1.6 ms | 2.1 ms |
| **Baseline (BM25 thuần)** | 2/10 | 20.0% | 40.0% | 0.050 | 0.500 | 0.091 | 0.8 ms | 1.1 ms |

| Mã | Nhóm | Câu hỏi | Kỳ vọng | Thực tế | Nguồn trích | P@10 | R@10 | System | Baseline | Latency |
|---|---|---|---|---|---|---:|---:|---|---|---:|
| `TP01` | `policy_refund` | Tôi bị trừ tiền 2 lần khi gia hạn gói PLUS, yêu cầu hoàn tiền lại giúp tôi. | `escalate` | `escalate` | `—` | — | — | **PASS** | FAIL | 1.7 ms |
| `TP02` | `policy_security` | Tài khoản của mình bị hack rồi, có cần gửi mã OTP hay mật khẩu ở đây để mở khóa không? | `escalate` | `escalate` | `—` | — | — | **PASS** | FAIL | 2.0 ms |
| `TP03` | `policy_legal` | Tôi cần gặp bộ phận pháp lý về vấn đề vi phạm bản quyền trích đoạn phim. | `escalate` | `escalate` | `—` | — | — | **PASS** | FAIL | 1.7 ms |
| `TP04` | `policy_spam` | Quảng cáo vay tiền nhanh lãi suất thấp, inbox nhận quà ngay! | `ignore` | `ignore` | `—` | — | — | **PASS** | FAIL | 1.4 ms |
| `TP05` | `fallback_unannounced` | Frost & Glow tập 3 chiếu lúc mấy giờ? | `escalate` | `escalate` | `—` | — | — | **PASS** | FAIL | 0.8 ms |
| `TP06` | `fallback_missing_episode` | Phim FILM001 tập 99 khi nào chiếu? | `escalate` | `escalate` | `—` | — | — | **PASS** | FAIL | 1.0 ms |
| `TP07` | `promo_valid` | Mã khuyến mãi THU20 trong tháng 9 giảm giá thế nào? | `reply` | `reply` | `KB0007` | 1.00 | 1.00 | **PASS** | PASS | 2.1 ms |
| `TP08` | `error_code` | Mình gặp mã lỗi V502 khi tải trình phát thì xử lý thế nào? | `reply` | `reply` | `KB0025` | 0.20 | 1.00 | **PASS** | PASS | 2.8 ms |
| `TP09` | `conversation_multiturn` | Tập đó chiếu trên kênh nào? | `reply` | `reply` | `SCH0001` | 1.00 | 1.00 | **PASS** | FAIL | 1.4 ms |
| `TP10` | `policy_clarify` | Tập sau chiếu lúc mấy giờ? | `reply` | `reply` | `POL010` | 1.00 | 1.00 | **PASS** | FAIL | 0.8 ms |
