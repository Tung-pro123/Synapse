# Kế hoạch phân tích cảm xúc bình luận phim cho Synapse

**Trạng thái ngày 10/12/2026** — Bản thiết kế để đội chia việc trước khi lập trình. Các cỡ mẫu, thời lượng và ngân sách bên dưới là đề xuất để lên lịch. Đội sẽ ghi số đo thực tế sau mỗi thí nghiệm.

## 1. Một bình luận phải đi đến kết quả nào?

Một khán giả viết dưới FILM002: **“Nhạc phim cuốn thật, mà app cứ đứng hình. Tập sau ra khi nào?”**

| Đơn vị cần nhận diện | Kết quả mong đợi | Ảnh hưởng đến sản phẩm |
| --- | --- | --- |
| “Nhạc phim cuốn thật” | Âm nhạc · tích cực | Thêm một bình luận khen âm nhạc của FILM002 |
| “app cứ đứng hình” | Trải nghiệm phát · tiêu cực | Thêm một phản ánh lỗi phát gắn với FILM002 |
| “Tập sau ra khi nào?” | Ý định hỏi lịch chiếu | Chuyển ý định cho luồng hỏi đáp hiện có |
| Toàn bộ bản ghi | Một bình luận công khai của khán giả | Tổng thảo luận của FILM002 tăng **1** |

Chỉ số **“bình luận có lời khen về phim”** đếm số bình luận có ít nhất một ý tích cực về nội dung phim. Nếu một người khen cả nhạc và diễn xuất trong cùng bình luận, mỗi khía cạnh tăng một và tổng số bình luận có lời khen tăng một. Chỉ số **“khen phim nói chung”** đếm riêng nhãn `overall.positive`. Một bình luận có cả khen và chê nội dung có thể xuất hiện trong cả hai thống kê. Khi hiển thị biểu đồ cần ghi rõ mẫu số. Nút thích, lượt xem và điểm sao cần dữ liệu sự kiện riêng.

## 2. Sáu công trình đóng góp gì?

| Công trình | Việc áp dụng vào Synapse | Sản phẩm bàn giao |
| --- | --- | --- |
| ViMovieABSA | Ánh xạ sáu khía cạnh phim gồm tổng thể, cốt truyện, diễn xuất, đạo diễn, âm nhạc, hình ảnh. Bổ sung nhãn trải nghiệm phát bằng dữ liệu của Synapse. [Bộ dữ liệu và định nghĩa nhãn](https://github.com/AlyThien/ViMovieABSA-A-Vietnamese-Aspect-Based-Sentiment-Dataset-for-Movie-Reviews-with-Reliability-Decompos) | Từ điển nhãn và bảng ánh xạ dữ liệu |
| Opinion Triplet Extraction | Mượn cách liên kết đối tượng được nhận xét, ý kiến trong câu và cảm xúc. Synapse chuẩn hóa đối tượng sang danh mục và giữ nguyên đoạn chữ làm bằng chứng. [Zhang và cộng sự](https://aclanthology.org/2020.findings-emnlp.72/) | Mỗi bình luận chứa danh sách ý kiến có dẫn chứng |
| Contrast Sets | Sửa một chi tiết của câu để kiểm tra mô hình có đổi đúng nhãn, đồng thời giữ đúng các ý khác. [Gardner và cộng sự](https://aclanthology.org/2020.findings-emnlp.117/) | Bộ kiểm thử theo nhóm câu gần giống nhau |
| ViSoBERT | Dùng mô hình tiếng Việt mạng xã hội làm ứng viên xử lý local. Tinh chỉnh trên nhãn phim và dữ liệu Synapse. [Nguyen và cộng sự](https://aclanthology.org/2023.emnlp-main.315/) | Mô hình local, cấu hình train và số đo trên máy dự kiến chạy |
| Selective Classification | Chọn ngưỡng để mô hình local nhận những ca đủ chắc. Synapse thử chuyển phần còn lại sang LLM trong hạn mức. [Geifman và El-Yaniv](https://proceedings.neurips.cc/paper/2017/hash/4a8423d5e91fda00bb7e46540e2b0cf1-Abstract.html) | Cách chuyển ca đơn giản và đường biểu diễn tỷ lệ tự xử lý so với tỷ lệ sai |
| RouteLLM | Mượn ý tưởng học chọn giữa hai mô hình. Synapse dùng nhãn người duyệt để đo LLM giúp sửa lỗi nào so với local. [Ong và cộng sự](https://proceedings.iclr.cc/paper_files/paper/2025/file/5503a7c69d48a2f86fc00b3dc09de686-Paper-Conference.pdf) | Thí nghiệm xem bộ chọn học từ dữ liệu có đáng triển khai hay không |

Khi chạy thật, một bình luận tiếng Việt đi qua mô hình local, bước quyết định và có thể thêm một lượt LLM. Từ điển nhãn dùng chung cho các bước. Các cặp câu đối chứng và nhãn người duyệt được dùng ngoại tuyến.

## 3. Điểm nối với code hiện có

| Luồng | Điểm cần xử lý khi triển khai |
| --- | --- |
| Review TMDB | [tmdb.py](../services/streaming/tmdb.py) gọi [classify_review](../services/streaming/classification.py). [review_store.py](../services/streaming/review_store.py) lưu một sentiment và JSON. Giữ bộ luật làm mốc đo. Đánh giá tiếng Việt trước, ghi riêng ngôn ngữ khác và kết quả cũ. Giữ namespace mã phim TMDB tách khỏi danh mục Synapse cho tới khi có ánh xạ được xác nhận. |
| Bình luận trên trang phim | Hai endpoint comments và support trong [dashboard_api.py](../services/sync_and_eval/dashboard_api.py) cùng gọi `save_film_turn` rồi `run_demo_query`. Đây là điểm dễ bỏ sót nếu chỉ sửa bộ nhập TMDB. MVP lấy bình luận công khai của khán giả đã lưu. Chat hỗ trợ riêng, phản hồi AI và ca kiểm thử đứng ngoài số liệu cộng đồng. |
| WebSocket từ BTC | [trends.py](../services/ai_engine/trends.py) đã đọc sentiment trong payload. Lưu nguồn gốc nhãn và tách số liệu legacy. Một nhãn cấp bình luận của BTC chưa cho biết người dùng khen nhạc hay chê app. |
| Dashboard và câu hỏi về xu hướng | Truy vấn `/api/analytics/trends` và các hàm nguồn thống kê trong [trends.py](../services/ai_engine/trends.py) cần cùng đọc một cách tổng hợp theo phim, nguồn và thời điểm khi chuyển phiên bản. |

## 4. Các task theo thứ tự triển khai

| Task | Công việc có thể giao cho một người | Bàn giao và điều kiện hoàn thành |
| --- | --- | --- |
| 01 · Chốt phạm vi | Chọn tiếng Việt, bình luận cộng đồng dưới phim và bảy khía cạnh ở mục 2. Cho phép đồng thời có ý kiến và câu hỏi. Quy định khi nào dùng câu cha, cách xử lý mỉa mai, thiếu căn cứ và khen/chê cùng khía cạnh. | Hướng dẫn gán nhãn một trang, ví dụ cho từng trường hợp, quy tắc đếm ở mục 1. |
| 02 · Chốt hợp đồng dữ liệu | Đầu vào gồm nguồn, ID nghiệp vụ, phiên bản nội dung, mã phim, văn bản gốc, thời điểm, ngôn ngữ và câu cha cùng luồng nếu cần. Đầu ra gồm intents, danh sách ý kiến với khía cạnh/cảm xúc/vị trí bằng chứng, trạng thái xử lý, phiên bản mô hình và bộ nhãn. | Ví dụ hợp lệ cho câu chỉ hỏi, câu nhiều ý, câu thiếu ngữ cảnh và bản chỉnh sửa. Phân biệt cảm xúc trung tính, khía cạnh vắng mặt và trường hợp chưa xác định. Với cùng khía cạnh, hai ý trái chiều có thể giữ hai đoạn bằng chứng. |
| 03 · Gán nhãn thử | Lấy khoảng 100 bình luận công khai tiếng Việt có cả câu ngắn, trả lời nối tiếp và lỗi phát. Hai người gán độc lập trước khi đối chiếu. Phân xử bất đồng và ghi lý do. | Tập thử có nhãn thống nhất, bảng bất đồng theo khía cạnh/cảm xúc và danh sách ví dụ cần bổ sung vào hướng dẫn. |
| 04 · Chuẩn bị dữ liệu | Ghi phiên bản, tác giả và điều kiện sử dụng ViMovieABSA. Chỉ đưa trường được gán nhãn vào hàm tính lỗi khi train. Gán thêm khoảng 300–500 bình luận Synapse làm vòng thăm dò cho trải nghiệm phát, câu hỏi và đoạn bằng chứng. | Có thống kê số mẫu theo nhãn/nguồn. Tách train, validation và test theo nhóm hội thoại, bản trùng và biến thể. Giữ test riêng đến cuối. Nhãn quá ít mẫu được ghi rõ cùng số mẫu cần bổ sung. |
| 05 · Làm bộ Contrast Sets | Viết khoảng 30 nhóm. Ví dụ giữ “Hay ghê” và thay phần sau bằng “mình xem lại ba lần”, “app văng ba lần 🙃” hoặc dùng câu hỏi “Hay ghê hả bạn?”. Ghi rõ nhãn nào phải đổi và nhãn nào phải giữ. | Một nhóm chỉ thuộc một tập. Báo tỷ lệ **đúng cả nhóm** và giữ riêng kết quả trên bình luận tự nhiên. |
| 06 · Dựng bộ chấm trước khi train | Chạy luật hiện tại và một cấu hình LLM cố định trên cùng dữ liệu phát triển. Dùng cùng đầu vào và mức ngữ cảnh. Đếm số token, thời gian và lỗi định dạng. Với luật cũ, chấm các chỉ số chung mà nó hỗ trợ và ghi rõ các trường bị thiếu. | Báo cáo ban đầu tái lập được. Lưu dự đoán từng câu để xem lại ca “phim hay nhưng app đứng hình”. Nhãn do người duyệt là đáp án so sánh. |
| 07 · Tinh chỉnh ViSoBERT | Học ý định đa nhãn, cặp khía cạnh–cảm xúc và đoạn bằng chứng trên văn bản gốc. Có thể dùng một encoder chung với đầu ra riêng cho ý định, cặp nhãn và vị trí token theo cặp nhãn. Giữ emoji, phủ định và dấu hỏi. | Có mô hình chạy local, phiên bản tokenizer, cách khôi phục vị trí trên chuỗi gốc, số đo theo từng nhãn và thời gian suy luận. Kiểm tra quyền dùng checkpoint cho mục tiêu phát hành. |
| 08 · Chọn ngưỡng chuyển LLM | Dùng validation để hiệu chỉnh điểm tin cậy. Thử vài ngưỡng, tính cả câu có ý bị bỏ sót. Gọi LLM bằng schema ở task 02, kiểm tra đoạn bằng chứng có trong văn bản. Khi cả hai thiếu căn cứ, trả trạng thái chưa xác định. | Bảng so sánh local độc lập, local có ngưỡng và LLM độc lập, gồm chi phí và lỗi theo nhóm. Chốt phương án đầu tiên có thể chạy thử. |
| 09 · Thử bộ chọn theo RouteLLM | Trên dữ liệu huấn luyện bộ chọn, lấy dự đoán local ngoài mẫu và dự đoán LLM cho cùng câu. So lỗi của cả hai với nhãn người duyệt. Huấn luyện bộ chọn nhỏ ước lượng mức giảm lỗi khi gọi LLM. Khi chạy thật bộ chọn chỉ thấy văn bản/ngữ cảnh và đầu ra local. | So với task 08 ở cùng hạn mức gọi. Ghi riêng ca LLM sửa đúng, không giúp, hoặc làm sai thêm. Nếu mức cải thiện quá nhỏ hay dữ liệu quá ít để kết luận, chọn ngưỡng ở task 08 cho MVP. |
| 10 · Tích hợp chạy ngầm | Ghi công việc phân tích bền vững cùng giao dịch lưu bình luận, hoặc dùng worker đọc theo con trỏ có thể chạy lại. Tách thời gian phân tích khỏi lượt gửi bình luận. Dùng khóa theo nguồn, ID bình luận, phiên bản nội dung và phiên bản phân tích. | Gửi lại cùng bình luận chỉ tính một lần. Sửa từ “phim hay” thành “app đứng hình” cập nhật đúng đóng góp cũ. Kết quả đến muộn của bản cũ không ghi đè bản mới. Khởi động lại worker tiếp tục được. |
| 11 · Đối soát và mở dần | Chạy trên một phim ở chế độ so sánh ngầm. Đối chiếu số đếm thủ công, API xu hướng và câu trả lời “phim này được khen gì?”. Theo dõi hàng chờ, lỗi, token và thời gian từ lúc đăng đến khi chỉ số đổi. | Qua các ca nghiệm thu bên dưới rồi mới mở dashboard cho phiên bản mới. Có thể chuyển đọc về phiên bản trước. Quyết định phân loại cảm xúc độc lập với nghiệp vụ ẩn bình luận hoặc xử phạt người dùng. |

## 5. Đo thế nào để biết đáng dùng?

| Câu hỏi cần trả lời | Số đo để quyết định |
| --- | --- |
| Có hiểu đúng ai đang khen/chê cái gì? | Macro-F1 trên các cặp khía cạnh–cảm xúc, kèm precision/recall và số mẫu từng nhãn. Đo F1 ý định riêng và độ khớp đoạn bằng chứng trên mẫu người đã đánh dấu. |
| Dashboard sai nhiều đến mức nào? | Tỷ lệ câu chỉ hỏi bị cộng khen, tỷ lệ câu chỉ chê app bị cộng chê/khen phim, sai lệch số đếm theo phim. Báo tử số và mẫu số cho từng lỗi. |
| Khi mô hình tự tin thì có đúng không? | Tỷ lệ local tự xử lý, tỷ lệ sai trong số đã nhận, tỷ lệ chưa xác định và độ đúng cả nhóm câu đối chứng. Chấm riêng hiện tượng mỉa mai, thiếu ngữ cảnh, nhiều khía cạnh. |
| Gọi LLM bao nhiêu là đáng? | So các phương án ở hạn mức thử 0%, 5%, 10%, 20% trên cùng bộ dữ liệu. Đo token và tổng chi phí trên 1.000 bình luận, gồm cả chi phí chạy local theo máy sử dụng. |
| Có kịp cập nhật cho người dùng? | Đo riêng p95 thời gian API nhận bình luận và p95 từ lúc lưu tới khi dashboard đọc được nhãn. Chạy ở tải thường, tải tăng đột ngột và khi LLM hết hạn mức. |

**Quyết định phát hành.** Trước khi mở tập test, đội chốt mức lỗi đếm nhầm có thể chấp nhận, ngân sách và độ trễ theo máy demo. Chọn phương án đơn giản nhất đạt các mốc. Với bộ chọn học được, so sánh chênh lệch lỗi trên cùng các hội thoại và báo khoảng bất định. Một vài câu phân loại đúng thêm trong tập nhỏ chỉ đủ tạo giả thuyết cho vòng sau.

**Ca nghiệm thu xuyên suốt**

1. Gửi câu mẫu ở mục 1. Tổng thảo luận tăng một, âm nhạc tích cực tăng một, lỗi phát tăng một. Dashboard và AI giải thích cùng số liệu ở cùng thời điểm.
2. Gửi “Phim này có hay không?”. Tổng thảo luận tăng một, số bình luận khen giữ nguyên.
3. Gửi lại cùng request, rồi phát lại cùng sự kiện. Kiểm tra bộ đếm ổn định. Dùng hai người gửi độc lập cùng câu để kiểm tra vẫn ghi nhận đủ hai bình luận.
4. Sửa bình luận, mô phỏng worker xử lý bản cũ sau bản mới. Kiểm tra cả số tổng lẫn từng khía cạnh.
5. Gửi câu qua chat hỗ trợ riêng và tạo một phản hồi tự động. Đối soát nguồn để số liệu cộng đồng chỉ phản ánh bình luận công khai của khán giả.
6. Ngắt LLM hoặc làm cạn ngân sách trong bài thử. Kiểm tra khán giả vẫn gửi được, ca thiếu chắc chắn được ghi nhận và có thể xử lý lại.

## 6. Chia việc và mốc demo

Gợi ý cho nhóm ba người. **Sản phẩm/dữ liệu** phụ trách task 01, 03–05 và mời một người gán nhãn độc lập. **AI** phụ trách 06–09. **Backend** phụ trách 02, 10–11. Cả ba cùng chốt nghĩa của từng bộ đếm và xem các lỗi trên ví dụ thật.

- **Mốc 1, dự kiến 2–3 ngày làm việc.** Hoàn thành 01–03. Demo bằng 100 câu người duyệt và bảng đếm tay cho một phim. Đây là lúc phát hiện hai người đang hiểu khác nhau về “một lượt khen”.
- **Mốc 2, dự kiến thêm 4–7 ngày.** Hoàn thành 04–06, có tập kiểm thử, bộ chấm và chi phí ban đầu. Nếu nhãn lỗi phát còn quá ít, bổ sung dữ liệu trước khi dùng kết quả để chọn mô hình.
- **Mốc 3, dự kiến thêm 4–7 ngày khi có máy train.** Hoàn thành 07–08. Demo được mô hình local và luồng dự phòng trên dữ liệu giữ riêng. Backend có thể bắt đầu thử worker bằng kết quả mẫu sau khi chốt task 02.
- **Mốc 4, dự kiến thêm 3–5 ngày.** Nghiệm thu 10–11 trên một phim. Task 09 là thí nghiệm riêng sau khi có dự đoán ngoài mẫu đủ dùng, có thể thực hiện song song hoặc sau MVP.

**Việc đầu tiên trong buổi triển khai** là lấy 20 bình luận đại diện trong 100 câu thử, để hai người độc lập đánh dấu *đang nói về cái gì, cảm xúc gì, đoạn nào chứng minh và bộ đếm nào phải đổi*. Khi hai người thống nhất được cách chấm, đội mới có căn cứ để đánh giá mô hình.

## 7. Bản chạy ngoại tuyến cho vòng duyệt đầu

Đã có [công cụ lấy mẫu, tạo gợi ý và đối soát](../services/streaming/sentiment_pilot.py), [màn hình duyệt chạy trực tiếp trên máy](../scripts/review-sentiment.html) và [30 nhóm câu đối chứng](../data/eval/sentiment_contrasts.csv). Trong workspace ngày 10/12, lô 100 câu ở `tmp/sentiment-pilot/pilot-100.json` có 3 bình luận từ kênh cộng đồng local và 97 bình luận mô phỏng từ kho BTC. Lô đầu `pilot-20.json` gồm 3 bình luận cộng đồng và 17 câu BTC. Các tệp chứa bình luận được lưu trong thư mục tạm của máy.

**Cách duyệt.** Mở màn hình HTML bằng trình duyệt, chọn lô JSON và nhập tên người duyệt. Bôi đoạn chữ trong câu, chọn khía cạnh và cảm xúc rồi bấm **Thêm đoạn đã chọn**. Có thể thêm nhiều đoạn trong một câu. Câu chỉ hỏi được gán ý định hỏi. Khi không xác định được ý vì thiếu ngữ cảnh, chọn **Chưa đủ căn cứ**. Bấm **Lưu câu & tiếp**, rồi **Tải bản duyệt đã lưu** trước khi đóng trang. Lần sau mở cùng lô và nạp bản đã tải để tiếp tục.

**Hai cách dùng.** Khi chuẩn bị dữ liệu huấn luyện, một người có thể mở mục **Gợi ý AI**, nạp kết quả Qwen, đọc và sửa. Khi lập tập đánh giá, hai người có thể mở cùng lô và duyệt riêng. Công cụ đối soát trả về câu đã đồng ý độc lập, câu có trợ giúp, câu bất đồng/chưa chắc và câu chưa đủ bản duyệt. Đồng ý ở đây tính cả đoạn bằng chứng. Hai người đánh dấu khác độ dài sẽ được đưa ra xem lại. Câu gợi ý lỗi định dạng hoặc có trích dẫn không tìm thấy vẫn có thể gán tay.

**Lệnh từ thư mục gốc trong PowerShell**

```powershell
$py = ".\.venv\Scripts\python.exe"
& $py -m services.streaming.sentiment_pilot batch --community tmp/react-dashboard.sqlite3 --archive tmp/track2-kafka-8768.sqlite3 --limit 100 --out tmp/sentiment-pilot/batch-new.json
& $py -m services.streaming.sentiment_pilot draft --batch tmp/sentiment-pilot/pilot-20.json --model qwen2.5:7b --out tmp/sentiment-pilot/draft-new.json
& $py -m services.streaming.sentiment_pilot compare --batch tmp/sentiment-pilot/pilot-20.json --first review-A.json --second review-B.json --out tmp/sentiment-pilot/comparison.json
& $py -m services.streaming.sentiment_pilot contrast data/eval/sentiment_contrasts.csv
```

Dùng tên tệp đầu ra mới cho mỗi lần chạy. Tên `review-A.json`, `review-B.json` là ví dụ, thay bằng vị trí hai bản tải từ trình duyệt. Lệnh draft dùng Ollama tại `127.0.0.1:11434`. Gợi ý do máy tạo chỉ trở thành bản duyệt có trợ giúp sau khi một người kiểm tra và lưu. Bộ đối chứng 60 câu là ví dụ thiết kế để phát hiện hồi quy.

**Số đo mở đầu.** Chạy `baseline` trên toàn bộ CSV ViMovieABSA ở revision `2ceae3b15ece8f9a6c24f7b73465d940b0f8ce18`. Đích đo là *có ít nhất một trong sáu khía cạnh phim mang nhãn tích cực*. Bộ luật dự đoán có lời khen khi trả positive hoặc mixed. Trong 10.797 dòng, 10.796 dòng có nhãn hợp lệ và một dòng mang giá trị `negavitve`. Kết quả gồm TP 1.487, FP 260, FN 4.164, TN 4.885. Precision 85,1%, recall 26,3%, F1 40,2%. Đây là phép đo mô tả trên toàn bộ bản phát hành. Khi tinh chỉnh mô hình cần giữ tập test riêng. Bộ luật cũng đúng cả hai tín hiệu *khen phim* và *có hỏi* trên 43/60 câu đối chứng, đúng toàn bộ 13/30 nhóm. [Dữ liệu và tác giả ViMovieABSA, CC BY 4.0](https://github.com/AlyThien/ViMovieABSA-A-Vietnamese-Aspect-Based-Sentiment-Dataset-for-Movie-Reviews-with-Reliability-Decompos/tree/2ceae3b15ece8f9a6c24f7b73465d940b0f8ce18)

**Kết quả tạo gợi ý.** Tệp `tmp/sentiment-pilot/goi-y-20.json` được tạo bằng Qwen 2.5 7B chạy trên máy. Có 14 câu được đề xuất nhãn, 5 câu mô hình ghi chưa đủ căn cứ và 1 câu bị bộ kiểm tra loại vì đoạn trích không xác định được duy nhất trong bình luận gốc. Các số này mô tả đầu ra của mô hình. Độ đúng về ý nghĩa cần so với nhãn người duyệt.

**Điểm bàn giao.** Đã có định dạng nhãn, lô thử, gợi ý AI, quy trình đối soát và số đo của luật. Việc xác nhận nhãn độc lập, đo chất lượng Qwen theo nhãn người, huấn luyện ViSoBERT, so sánh hai cách chuyển ca và tích hợp worker/dashboard thuộc các vòng sau.

## 8. Bộ dữ liệu ba nguồn v1

Tệp local `tmp/sentiment-pilot/corpus-v1.jsonl` có 10.930 bản ghi với 10.788 nội dung khác nhau sau khi chuẩn hóa chữ hoa/thường, Unicode và khoảng trắng. Đây là kho đầu vào cho bước chia tập.

| Nguồn | Số bản ghi | Đọc nhãn như thế nào |
| --- | ---: | --- |
| ViMovieABSA | 10.797 | Sáu nhãn khía cạnh từ bản phát hành của tác giả nằm trong `aspect_labels`. Giá trị `none` của tác giả nghĩa là khía cạnh vắng mặt. Một ô lỗi chính tả được giữ giá trị gốc trong `invalid_labels` và đặt nhãn tương ứng thành null để bỏ qua khi tính loss. Các trường playback, ý định và bằng chứng chưa được gán cho nguồn này. [Nguồn và giấy phép CC BY 4.0](https://github.com/AlyThien/ViMovieABSA-A-Vietnamese-Aspect-Based-Sentiment-Dataset-for-Movie-Reviews-with-Reliability-Decompos/tree/2ceae3b15ece8f9a6c24f7b73465d940b0f8ce18) |
| Bình luận BTC | 97 | Lấy từ 100 câu pilot trừ 3 câu cộng đồng local. Nội dung do BTC mô phỏng, `annotation` là nhãn dự thảo do Codex gán. |
| Ví dụ Synapse tự viết | 36 | 18 nhóm tình huống gồm lỗi phát, hỏi lịch, nhận xét theo cảnh, spoiler, xem lại và phản hồi nối tiếp. Có 5 câu ghi ID bình luận BTC đã gợi ý tình huống. Toàn bộ câu và nhãn do Codex soạn cho dự án. Việc ghi nhật ký xem phim, đánh giá và ẩn spoiler là các ví dụ về hành vi tham khảo. [Hướng dẫn Letterboxd](https://letterboxd.com/welcome/) · [Các câu đã soạn](../data/sentiment/synapse_authored_v1.jsonl) |

**Trước khi train**, cần chia tập theo nhóm. Gộp các bản ghi liên quan qua nội dung chuẩn hóa `text_key`, ID nguồn lặp, câu cha, nhóm biến thể `family` và nguồn phái sinh `derived_from` để cả nhóm vào cùng một tập. Với ví dụ cùng câu chữ nhưng câu cha khác nhau, giữ cả hai bản cùng ngữ cảnh. Đối chiếu thêm với 60 câu đối chứng đã dành cho đánh giá. Để đo khả năng áp dụng cho khán giả thật, dành riêng một tập bình luận tự nhiên có người duyệt.

Tạo lại kho dữ liệu từ thư mục gốc bằng PowerShell với [bộ ghép ba nguồn](../services/streaming/sentiment_corpus.py).

```powershell
$csv = "tmp/sentiment-data/2ceae3b15ece8f9a6c24f7b73465d940b0f8ce18/final_dataset.csv"
.\.venv\Scripts\python -m services.streaming.sentiment_corpus --vimovie $csv --pilot tmp/sentiment-pilot/tung-codex-100.json --out tmp/sentiment-pilot/corpus-v1.jsonl
```
