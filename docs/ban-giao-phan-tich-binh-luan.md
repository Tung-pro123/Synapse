# Bàn giao module phân tích bình luận Synapse

Cập nhật ngày 11/12/2026. Chủ dự án là Tùng. Mục tiêu là hiểu một bình luận có thể vừa khen nội dung phim, vừa báo lỗi phát, vừa hỏi lịch. Ví dụ “Nhạc phim hay mà app đứng hình, tập sau ra khi nào?” phải được tính là một bình luận, một lời khen âm nhạc, một phản ánh lỗi phát và một câu hỏi lịch chiếu.

## Hiện trạng

- Kho local [corpus-v1.jsonl](../tmp/sentiment-pilot/corpus-v1.jsonl) có **10.930 bản ghi**, gồm **10.797 ViMovieABSA**, **97 câu BTC mô phỏng** và **36 ví dụ Synapse tự viết**. Có 10.788 nội dung khác nhau sau chuẩn hóa. Ba bình luận cộng đồng local chỉ nằm trong lô thử 100 câu.
- ViMovieABSA có sáu khía cạnh phim. `none` biểu thị khía cạnh vắng mặt. Một ô lỗi chính tả được lưu lại và biểu diễn bằng null ở trường nhãn. Playback, ý định và đoạn bằng chứng của nguồn này chưa được gán. Phiên bản nguồn là commit `2ceae3b15ece8f9a6c24f7b73465d940b0f8ce18`. [ViMovieABSA và giấy phép CC BY 4.0](https://github.com/AlyThien/ViMovieABSA-A-Vietnamese-Aspect-Based-Sentiment-Dataset-for-Movie-Reviews-with-Reliability-Decompos/tree/2ceae3b15ece8f9a6c24f7b73465d940b0f8ce18)
- Codex đã gán nháp 100 câu. Trong 20 câu đối chiếu với Qwen, 8 trùng ý định và cặp khía cạnh–cảm xúc, 11 khác và 1 có đầu ra Qwen không hợp lệ. Nhãn của cả hai vẫn cần người xác nhận để dùng làm chuẩn đánh giá. [Kết quả CSV](../tmp/sentiment-pilot/ket-qua-tung-100.csv) · [Màn hình duyệt](../scripts/review-sentiment.html)
- Luật hiện tại có F1 **40,2%** cho tín hiệu có lời khen trên toàn bản ViMovieABSA hợp lệ. Bộ luật đúng trọn vẹn **13/30 nhóm đối chứng**. Bộ đối chứng gồm **60 câu**, dùng để kiểm tra hồi quy. [Bộ đối chứng](../data/eval/sentiment_contrasts.csv) · [Kế hoạch và phép đo](ke-hoach-phan-tich-cam-xuc-binh-luan.md)
- Bước chia tập tái lập và đo baseline trên split chuẩn đã hoàn thành qua [sentiment_split.py](../services/streaming/sentiment_split.py) và [test_sentiment_split.py](../tests/test_sentiment_split.py):
  - Đã kiểm tra repo gốc ViMovieABSA tại commit `2ceae3b15ece8f9a6c24f7b73465d940b0f8ce18`: chỉ có 4 file (`Promting.docx`, `README.md`, `final_dataset.csv`, `statistics.ipynb`), **không có danh sách ID chia tập gốc**, vì vậy dùng split nhóm tái lập tự tạo của Synapse (`synapse_grouped_split_v1`, `seed=42`).
  - Gom `10.930` bản ghi thành `9.091` nhóm liên kết không giao nhau qua `text_key`, `upstream_id`, `parent_id`, `family` và `derived_from` (giữ đủ cả `synapse:031`/`synapse:032` đồng văn bản khác ngữ cảnh). Đã kiểm tra rò rỉ 7 chiều và đối chiếu `0/60` trùng lặp với [sentiment_contrasts.csv](../data/eval/sentiment_contrasts.csv).
  - Xuất tại `tmp/sentiment-pilot/splits/`: `train.jsonl` (**8.648**), `validation.jsonl` (**1.140**), `test.jsonl` (**1.142**), `manifest.json` và `baseline-splits.json`.
  - Baseline `review_rules_v1` trên split chuẩn (ViMovieABSA any-film-praise F1: train **0,4096**, validation **0,3464**, test **0,3974**; Synapse `question` intent F1: train **0,9589**, validation **1,0000**, test **0,9565**).
- Tinh chỉnh ViSoBERT, đánh giá bộ định tuyến và tích hợp dashboard vẫn đang chờ triển khai (máy local có `NVIDIA GeForce RTX 4060 Laptop GPU` 8.188 MiB VRAM; `.venv` cần cài `torch` CUDA + `transformers` + `scikit-learn` cho Bước 2).

## Tiếp tục theo thứ tự này

1. **Chuẩn bị môi trường ML & Train ViSoBERT cho sáu khía cạnh phim (+ nhãn `playback` / ý định).** Cài `torch` CUDA + `transformers` + `scikit-learn`, chuẩn hóa dấu gạch dưới tách từ (`_`) giữa ViMovieABSA và bình luận Synapse trước tokenizer, mask các nhãn khuyết khi tính loss. Ghi cấu hình, điểm theo từng khía cạnh, macro-F1 và thời gian suy luận trên RTX 4060. Dùng validation để chọn cấu hình và giữ test cho phép đo sau cùng.
2. **Mở rộng phần riêng của Synapse.** Lấy thêm từ kho BTC và viết ví dụ mới theo các tình huống xem phim, ưu tiên lỗi phát, câu nhiều ý, tiếng Việt không dấu, mỉa mai và câu cần ngữ cảnh. Giữ nguồn và nhóm biến thể. Mốc thử là 300–500 câu có chủ đích. AI có thể gán nháp, còn tập đánh giá riêng cần người xác nhận.
3. **So sánh hai cách gọi LLM.** Đo local, ngưỡng tin cậy theo Selective Classification và bộ chọn học theo RouteLLM. Dùng cùng hạn mức gọi, báo lỗi nhầm app thành phim, tỷ lệ chưa xác định, chi phí và độ trễ. Chọn theo kết quả validation rồi kiểm chứng trên test.
4. **Tích hợp từ bình luận công khai đến xu hướng.** Trang phim đi qua `save_film_turn`, còn TMDB gọi `classify_review`. Xử lý nền sau khi lưu, dùng khóa chống đếm trùng theo bản ghi và phiên bản, rồi cho dashboard và AI hỏi đáp dùng chung số liệu. Nghiệm thu gửi lại, sửa bình luận, bản xử lý đến muộn và việc giữ chat hỗ trợ riêng ngoài thống kê công khai. [API trang phim](../services/sync_and_eval/dashboard_api.py:1091) · [Luồng TMDB](../services/streaming/tmdb.py)

## Tạo lại dữ liệu local

Chạy từ thư mục gốc repo trong PowerShell.

```powershell
$csv = "tmp/sentiment-data/2ceae3b15ece8f9a6c24f7b73465d940b0f8ce18/final_dataset.csv"
.\.venv\Scripts\python -m services.streaming.sentiment_corpus --vimovie $csv --pilot tmp/sentiment-pilot/tung-codex-100.json --out tmp/sentiment-pilot/corpus-v1.jsonl
.\.venv\Scripts\python -m services.streaming.sentiment_split --corpus tmp/sentiment-pilot/corpus-v1.jsonl --contrasts data/eval/sentiment_contrasts.csv --out-dir tmp/sentiment-pilot/splits --seed 42
.\.venv\Scripts\python -m unittest discover -s tests -p "test_sentiment*.py" -v
```

`tmp/` nằm ngoài Git. Nếu chuyển máy, cần mang theo tệp nhãn pilot `tung-codex-100.json` để tái tạo đúng bản ghép và lấy CSV từ revision đã ghi. Kho BTC local từng dùng là `tmp/track2-kafka-8768.sqlite3`. Các ví dụ tự viết nằm trong repo. [Mã ghép dữ liệu](../services/streaming/sentiment_corpus.py) · [Ví dụ Synapse](../data/sentiment/synapse_authored_v1.jsonl)

**Khi mở chat mới**, bắt đầu ở task chia tập, kiểm tra `git status` để giữ các thay đổi local đang dở, rồi tiếp tục từ corpus v1. Các bước chuẩn bị dữ liệu và baseline dùng được ngay trong khi chờ nhãn người cho tập Synapse.
