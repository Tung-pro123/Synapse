# Synapse | Kịch bản demo bảng D trong 5 phút

Ngày 14/12/2026 · [Kế hoạch sửa S0–S6 và prompt bàn giao](ke-hoach-sua-synapse-bang-d-2026-12-14.md).

**Câu chuyện chính:** Người xem thích phim nhưng ứng dụng bị đứng hình. Nếu chỉ đọc một nhãn tích cực, đội vận hành dễ bỏ lỡ lỗi phát. Synapse cho thấy từng ý, trả lời câu hỏi có căn cứ và cho phép kiểm tra lại bằng chứng.

Demo chạy trên SQLite riêng, dữ liệu phim mẫu và ViSoBERT v2 CPU. Phản hồi nền bật mặc định. Cảnh báo lỗi phát có cờ bật riêng. Môi trường demo tắt Gemini và collector.

## Chạy bản demo cục bộ

Từ thư mục gốc trên PowerShell, dùng môi trường Python của dự án và cài dependencies frontend trước khi chạy. Launcher tạo bản dữ liệu mới dưới `tmp/demo/` và in ba tài khoản của lượt chạy tại terminal.

```powershell
.\.venv\Scripts\python.exe -m scripts.synapse_demo --mode visobert --absa-reply
```

Mở `http://127.0.0.1:5190/login`. Dùng `--frontend-port` và `--backend-port` để chọn cổng khác khi cần. Chọn `--mode fixture` để dùng luật dự phòng. Thêm `--smoke` để chạy các ca API vào DB riêng và ghi `smoke.json`. Dùng `Ctrl+C` để dừng máy chủ.

Mặc định, hệ thống xác nhận ngay khi lưu bình luận và xử lý nhãn, phản hồi ở nền. Khi cần đối chiếu với luồng đồng bộ cũ, chạy với `--sync-reply` thay cho `--absa-reply`. Thêm `--playback-alerts` để diễn tập cảnh báo. Với `--mode fixture`, dùng câu hỏi lịch riêng vì luật có thể bỏ sót ý hỏi lịch trong câu ba ý. Đợi terminal báo đã khởi động API sau khi làm nóng model rồi mới đăng nhập.

## Chuẩn bị trước giờ thi

- Dùng môi trường demo S0 hoặc một bản thử tách riêng đã xác minh. Không dùng lệnh nạp nguyên `.env` từ hướng dẫn cũ để diễn tập trên DB đang dùng. Không dùng tài khoản thật hay hiển thị token. Chuẩn bị sẵn một video dự phòng và ghi rõ thời điểm quay.
- Mở hai phiên đăng nhập độc lập. **A – khán giả** vào [Frost & Glow](http://127.0.0.1:5190/phim?film=FILM001) sau khi đăng nhập. Bấm **Thảo luận**, cuộn tới **Bình luận**. **B – vận hành** mở [Xu hướng Phim & Cảm xúc](http://127.0.0.1:5190/trends). Xóa bộ lọc ngày. Dùng cổng đã in khi khởi động.
- Xác nhận kho dữ liệu đúng. FILM001 là phim bộ, nguồn SCH0001 ghi lịch tập 1 lúc 00:00 ngày 24/09/2026, giờ Việt Nam. FILM002 là phim lẻ. Tài liệu và phim của bộ dữ liệu này là giả lập. Chỉ dùng giờ phát đã công bố khi thời điểm hỏi cho phép.
- Làm nóng model bằng suy luận trực tiếp trong tiến trình nếu có thể. Ưu tiên DB demo chỉ có một phim được bình luận. Ghi lại ba số ở khối **Phân tích cảm xúc (ABSA)** theo thứ tự **tổng / khen nội dung phim / phản ánh lỗi phát**. Nếu chưa có dữ liệu, khối có thể chưa xuất hiện. Nếu có dữ liệu khác, so chênh lệch thay vì đọc giá trị tuyệt đối.
- Xác nhận phiên bản model thực từ kết quả phân tích. Nếu là `fallback_deterministic`, phải giới thiệu là chế độ luật dự phòng. Kiểm tra mạng ngoài đã tắt, hàng đợi trống. Tách hai cửa sổ để cả hai cùng hiển thị. UI hiện lấy lại bình luận khoảng 3 giây/lần và thống kê khoảng 2 giây/lần khi tab hiện. Đây là chu kỳ tải lại, không phải cam kết độ trễ AI.

## Lời thoại và thao tác từng phút

### 0:00–0:30 · Người trình bày nêu bài toán

> Nếu một khán giả nói phim hay nhưng ứng dụng đứng hình, đội nội dung muốn biết họ thích phim, còn đội kỹ thuật cần biết họ đang gặp lỗi. Bây giờ em sẽ gửi đúng một bình luận, có thêm câu hỏi về lịch chiếu, rồi kiểm tra cả hai phía.

Cho thấy tên phim ở A và ba số gốc ở B. Đừng mở đầu bằng sơ đồ hạ tầng.

### 0:30–1:20 · A đăng một bình luận nhiều ý

Trong **Bình luận** nhập nguyên văn, bỏ chọn spoiler và bấm **Đăng bình luận** một lần.

> Phim hay, nhưng app cứ đứng hình. Tập 1 phim Frost & Glow chiếu lúc mấy giờ?

- A chờ tin lưu và phản hồi. Đối chiếu mốc **00:00 ngày 24/09/2026**. Người xem chỉ cần câu trả lời. Không đọc khóa nguồn, tên model hay chuỗi trace cho khán giả.
- B mở **Phân tích cảm xúc (ABSA) → Nhãn của tối đa 40 bình luận gần nhất**. Tìm theo “đứng hình”. Đợi đúng câu có nhãn cuối cùng. Nếu còn pending, nói hệ thống đang xử lý. Không bấm gửi lại để ép đổi nhãn.
- Lần kiểm tra bằng API, model v2 nhận `opinion` và `schedule_question`, gán “Phim hay” tích cực nhưng bỏ sót lỗi phát. Engine trả lời đúng lịch. Hai kết quả này được xử lý riêng trong bản cơ sở.

> Hệ thống đã trả lời câu hỏi lịch chiếu. Bây giờ em kiểm tra xem phần phân tích có phản ánh đủ điều khán giả vừa nói hay chưa.

### 1:20–2:25 · B chứng minh người vận hành kiểm soát được sai sót

**Nếu thiếu lỗi phát**, chỉ vào phần câu bị bỏ sót rồi thao tác như sau.

1. Bấm **Duyệt nhãn** trên đúng dòng. Giữ ý định nhận xét, **Hỏi lịch chiếu** và ý kiến **Tổng thể phim → Tích cực**.
2. Bấm **Thêm ý kiến**. Ở ô mới chọn **Trải nghiệm phát → Tiêu cực**.
3. Trong **Bình luận gốc**, bôi đen đúng cụm **app cứ đứng hình**, bỏ dấu chấm. Bấm **Dùng đoạn được chọn** ở ý kiến mới. Kiểm tra bằng chứng của cả hai ý.
4. Bấm **Lưu nhãn đang xem**. Đọc lại ba số. Với DB sạch, trước khi sửa là **1 / 1 / 0**, sau khi sửa là **1 / 1 / 1**. A vẫn có một tin và một phản hồi.

**Nếu AI đã nhận đủ hai ý**, mở bằng chứng, giải thích và giữ kết quả đúng. Không chỉnh sai để tạo hiệu ứng. Có thể dùng câu mỉa mai ở phần dự phòng nếu còn thời gian.

> Đây là hai nhận xét về hai đối tượng trong cùng một bình luận. Người vận hành vừa sửa nhãn của bản ghi này. Model chưa được huấn luyện lại sau cú bấm đó.

### 2:25–3:05 · A kiểm tra câu hỏi có chữ “hay”

> Phim này có hay không?

B kiểm tra đúng dòng mới với ý định hỏi. So ba số sau khi xử lý xong. Từ **1 / 1 / 1** thành **2 / 1 / 1** nếu bắt đầu bằng DB sạch. Một câu hỏi làm tăng thảo luận, không cộng lời khen. Chỉ đọc con số đã đối chiếu.

**Lưu ý trước S1.** Đã quan sát phản hồi hiển thị cảm xúc tổng quát trung tính và ABSA có một lời khen. Hai cách đếm khác nhau. Nếu giao diện vẫn dễ gây hiểu nhầm, bỏ phần đọc câu trả lời thống kê, minh họa bằng bảng nhãn và công khai hạn chế khi được hỏi.

### 3:05–3:45 · A thử giới hạn nguồn dữ liệu

> Tập 99 phim Frost & Glow khi nào chiếu?

Kỳ vọng A nhận thông báo chưa có lịch chính thức được xác nhận. Không đưa ra một ngày giả định hoặc hứa sẽ phát hành. Nếu lần diễn tập kết quả khác, ghi lỗi và dùng bản quay đã kiểm chứng.

> Khi có nguồn, hệ thống trả lời mốc cụ thể. Khi dữ liệu thiếu, nó nói rõ giới hạn thông tin đang có.

### 3:45–4:30 · A mở Hỗ trợ riêng

Ghi ba số hiện tại ở B. Tại A bấm nút **Hỗ trợ** có biểu tượng tai nghe. Chỉ dán câu dưới vào cửa sổ hỗ trợ.

> Mình bị trừ tiền hai lần gói PLUS, làm sao hoàn tiền?

B mở **Hàng đợi hỗ trợ** để đối chiếu nếu đã có ticket. Quay lại ABSA. Ba số không đổi. A đóng cửa sổ hỗ trợ và kiểm tra bình luận công khai không có tin vừa gửi. Không hứa một khoản tiền đã được hoàn hay thao tác gửi ra dịch vụ bên ngoài.

> Thảo luận về bộ phim được giữ riêng với hội thoại chăm sóc khách hàng. Câu hỏi tài khoản này không được đưa vào thống kê phản hồi công khai về phim.

### 4:30–5:00 · Kết luận

> Chỉ với một bình luận, chúng ta kiểm tra được lời khen, vấn đề trải nghiệm và câu hỏi lịch chiếu. Khi AI bỏ sót một ý, người vận hành có thể sửa bằng chứng mà không tạo bình luận mới. Chúng em đang đo riêng lỗi bỏ sót, độ trễ và chi phí để quyết định ca nào đáng chuyển cho model mạnh hơn.

Nếu S4 đã có báo cáo, thay câu cuối bằng **một số đo thật**, kèm số mẫu và cách thu thập. Nếu S3 đã qua test, chỉ ra dấu vết quyết định trên phiên bản đang chạy. Không dùng số liệu từ thử nghiệm cũ làm kết quả của bản mới.

## Phương án rút gọn và xử lý tình huống

| Tình huống | Thao tác |
|---|---|
| Chỉ có 90 giây | 15 giây nêu vấn đề, 30 giây gửi câu ba ý, 35 giây mở bằng chứng và sửa nếu cần, 10 giây kết luận |
| Câu dài khó kiểm soát | Đăng “Phim hay nhưng app cứ đứng hình” rồi hỏi riêng “Tập 1 phim Frost & Glow chiếu lúc mấy giờ?”. Ở bản thử, câu đầu có đủ hai nhãn và AI không chen vào. Hai tin làm tổng tăng 2 |
| Giám khảo thử mỉa mai | Dùng “Hay ghê, đợi 40 phút vẫn chưa vào được 🙃”. V2 từng tính nhầm là khen. Duyệt lại và chọn **Chưa đủ ngữ cảnh** nếu chưa xác định được đối tượng. Không tự suy ra sự cố máy chủ |
| Nhãn không xuất hiện | Kiểm tra đúng vai trò, phim, bộ lọc ngày, 40 dòng gần nhất và trạng thái job. Chuyển sang video dự phòng nếu quá 15 giây. Ghi rõ đây là video |
| Duyệt báo 409 | Có cập nhật mới. Mở lại phiên bản mới nhất, so với bản nháp rồi mới lưu |
| Hỏi có học ngay không | Lưu kết quả người duyệt cho lần huấn luyện sau. Chỉ thay model khi đã đánh giá và được kích hoạt |
| Hỏi có dùng Gemini không | Buổi diễn tập offline đã tắt Gemini. Chỉ nói có gọi trong phiên nếu trace xác nhận |
| Hỏi khả năng chịu tải | Nêu kết quả đã đo trên phần cứng và quy mô cụ thể. Không quy đổi số test chức năng thành số người dùng đồng thời |

## Đoạn mở rộng 45 giây, chỉ dùng khi S5 đã đạt

Thay phần 3:45–4:30 nếu đội muốn trình diễn cảnh báo. Dùng ba viewer giả lập riêng trên một phim khác chưa có phản ánh gần đây. Mỗi người gửi một lời phàn nàn về phát video trong cửa sổ 60 giây. Xác nhận trước cả ba câu được phân tích đúng. Hai người đầu chưa có cảnh báo, người thứ ba kích hoạt đúng một cảnh báo. Một người gửi lại không tạo cảnh báo thứ hai. Mở bằng chứng. Nói rõ đây là tín hiệu cần kiểm tra, chưa chứng minh hạ tầng bị lỗi. Không gọi đây là phân tích live chat.

## Phiếu tổng duyệt

Mỗi lượt ghi SHA, cấu hình, phiên bản model, DB demo, ngày giờ, tên người điều khiển. Tùng có thể thuyết trình và nhập bình luận, Bình kiểm tra nhãn, Nhật phụ trách trình duyệt và bản quay. Đây là phân công gợi ý.

| Kiểm tra | Lượt 1 | Lượt 2 | Lượt 3 sau restart |
|---|---|---|---|
| A nhận đúng lịch tập 1 | Đạt | Đạt | Đạt |
| B có hai bằng chứng sau duyệt và số đếm đúng | Đạt | Đạt | Đạt |
| Câu hỏi không cộng lượt khen | Đạt | Đạt | Đạt |
| Không bịa lịch tập 99 | Đạt | Đạt | Đạt |
| Hỗ trợ riêng không lọt vào bình luận và ABSA | Đạt | Đạt | Đạt |
| Một ID chỉ thấy một bình luận | Đạt | Đạt | Đạt |

Đây là tổng duyệt tự động ngày 14/12/2026 với Chrome headless và ViSoBERT v2 ep3 CPU. Cả ba lượt cần người duyệt bổ sung lỗi phát. Lượt cuối bắt đầu với số tổng / khen / lỗi phát là **3 / 1 / 1** và kết thúc ở **6 / 2 / 2**. Chưa đo thời lượng khi thuyết trình có lời thoại.

| Thời gian quan sát | Lượt 1 | Lượt 2 | Lượt 3 |
|---|---:|---:|---:|
| Từ thao tác gửi đến khi nhận HTTP | 891 ms | 344 ms | 266 ms |
| Từ nhận HTTP đến khi đọc được nhãn qua API | 2.093 ms | 1.313 ms | 1.484 ms |
| Từ nhận HTTP đến khi hiện nhãn trên giao diện vận hành | 3.578 ms | 3.141 ms | 3.640 ms |

Các số trên gồm cả chu kỳ tải lại và chỉ mô tả ba lượt đã chạy. Tệp gốc là `tmp/demo/browser-026ef9f92e/results.json`. Ảnh và hai video riêng của lượt đầu nằm dưới `run-1/` trong cùng thư mục.

## Tổng duyệt tự động trên Chromium

Tại gốc repo, cần Playwright Python và một bản Chrome đã cài. Để quay video bằng `--record`, cài thêm FFmpeg của Playwright bằng `python -m playwright install ffmpeg`. Ví dụ chạy trên Windows.

```powershell
.\.venv\Scripts\python.exe -m scripts.rehearse_synapse_demo --chrome 'C:/Program Files/Google/Chrome/Application/chrome.exe' --record
```

Lệnh dùng hai phiên trình duyệt và hai DB riêng. Lượt cuối khởi động lại API với DB của lượt hai để kiểm tra dữ liệu còn nguyên. Mỗi lượt lưu ảnh, thời gian và kết quả trong `tmp/demo/browser-*/`. Video lượt đầu gồm hai góc quay dùng dữ liệu demo, đăng nhập qua API để tránh lộ thông tin đăng nhập trên hình.
