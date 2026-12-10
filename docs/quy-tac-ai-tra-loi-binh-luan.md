# Quy tắc AI trả lời bình luận phim

Trạng thái: thiết kế đề xuất cho trang phim, 08/12/2026. Người hưởng lợi chính là khán giả đã hỏi và những người đọc cùng thảo luận.

## Hiện trạng

API đăng bình luận đã chạy engine và lưu kết quả. Nhánh cộng đồng trả về ID và tác giả; API lịch sử cộng đồng chỉ lấy bình luận của người dùng. Vì vậy người vận hành có thể đọc kết quả ở dashboard trong khi khán giả chưa thấy phản hồi ở bài viết. Đầu mối triển khai: [API phim](../services/sync_and_eval/dashboard_api.py), [trang phim](../apps/dashboard/src/components/FilmPage.tsx), [bộ kiểm chứng](../services/ai_engine/verifier.py).

## Khi nào Synapse lên tiếng?

| Tình huống | Hành vi đề xuất | Điều kiện |
| --- | --- | --- |
| Câu hỏi chung về phim, tập, lịch, thời lượng hoặc gói xem | Đăng một phản hồi con dưới câu hỏi, ký tên **Synapse AI** | Hiểu rõ đối tượng và có nguồn phù hợp, còn hiệu lực tại thời điểm hỏi; kiểm chứng thành công |
| Lời khen có kèm câu hỏi | Ghi nhận cảm xúc một lần và trả lời phần câu hỏi | Không cộng phản hồi của bot vào thống kê khán giả |
| Lời khen, emoji hoặc tranh luận giữa khán giả | Ghi nhận tương tác; để khán giả tiếp tục trò chuyện | Nội dung có dấu hỏi chưa đủ để gọi bot; cân nhắc tác giả đang hỏi về dịch vụ, gọi bot hay đang trả lời một người khác |
| Câu hỏi rõ nhưng thiếu phim/tập tham chiếu | Hỏi lại một chi tiết ngay trong luồng | Ưu tiên mã phim của trang, tập đang mở và chuỗi bình luận cha. Không mượn tập từ bình luận độc lập của người khác |
| Lịch chưa có nguồn xác nhận | Báo ngắn rằng hệ thống chưa có lịch xác nhận | Phân biệt thiếu dữ liệu với quyết định hoãn hoặc hủy của nhà phát hành |
| Giao dịch, tài khoản hoặc trường hợp cần thông tin cá nhân | Đưa nút **Chat riêng với hỗ trợ** cho tác giả; nếu cần, trả lời công khai bằng hướng dẫn chung | Khán giả chủ động mở chat. Chi tiết tài khoản, câu trả lời cá nhân và nội dung chat riêng chỉ dành cho người được phép |
| Bình luận bị giữ vì spam, spoiler hoặc chính sách phòng | Chờ kết quả kiểm duyệt trước khi xuất bản phản hồi | Không trích lại spoiler, dữ liệu cá nhân hoặc nội dung đã gỡ |

## Cách xử lý “Tập tiếp theo khi nào ra?”

1. Lấy phim từ trang. Nếu người xem đang ở tập 5 hoặc bình luận cha nói rõ tập 5 thì tra lịch tập 6. Nếu chỉ biết tên phim và có nhiều cách hiểu “tiếp theo”, hỏi người xem đang ở tập mấy.
2. Dùng lịch có hiệu lực khi câu hỏi được gửi. Nếu có ngày nhưng chưa có giờ, chỉ đưa ngày. Nếu phim là phim lẻ, giải thích thông tin này từ danh mục; lịch phần tiếp theo cần nguồn riêng.
3. Khi đủ căn cứ, Synapse AI trả lời trực tiếp dưới bình luận, ghi ngày và giờ Việt Nam khi cần. Với cả bình luận công khai và chat hỗ trợ riêng, khán giả chỉ thấy nội dung trả lời và tên Synapse AI. Tên nguồn, mã tài liệu, liên kết trích dẫn và dấu vết kiểm chứng chỉ hiển thị trong dashboard quản trị.

## Quy tắc xuất bản và báo cáo

- Lưu bình luận độc lập với việc sinh câu trả lời. Lỗi hoặc chậm từ engine vẫn cho phép khán giả gửi bình luận; chỉ hiển thị công khai khi bình luận đạt chính sách cộng đồng.
- Dùng ID bình luận cha làm khóa chống đăng lặp cho phản hồi tự động. Sau retry, tải lại hoặc đổi thiết bị, mọi người đọc cùng một phản hồi đã lưu. Phản hồi của bot không kích hoạt bot trả lời tiếp.
- Kiểm tra lại trạng thái bình luận trước khi đăng. Nếu tác giả sửa nội dung trong lúc AI xử lý, bỏ kết quả cũ và đánh giá phiên bản mới. Bình luận bị ẩn hoặc xóa kéo theo việc ẩn phản hồi liên quan trên trang phim.
- Dashboard phân biệt đề xuất nội bộ, đã đăng, chuyển hỗ trợ và lỗi xuất bản. Chỉ trạng thái đã đăng mới mang nghĩa khán giả đã có thể đọc. Khi nhân viên đã tiếp nhận và trả lời, dừng trả lời tự động cho cùng yêu cầu.
- Nguồn thống kê xu hướng chỉ đếm tương tác của khán giả. Với hai khán giả hỏi hai câu riêng, mỗi người có luồng của mình; có thể tái dùng kết quả tra cứu nếu phim, tập, thời điểm hiệu lực và quyền hiển thị phù hợp.

## Nghiệm thu

Đối chiếu cùng một câu trả lời ở hai vai trò. Nội dung và payload API cho khán giả có câu trả lời tự nhiên, không kèm trích dẫn trong văn bản hay trường dữ liệu nguồn. Tài khoản quản trị mở chi tiết phản hồi để xem nguồn đã dùng và kết quả kiểm chứng.

Dùng hai tài khoản khán giả và một tài khoản vận hành. A hỏi lịch có nguồn, B thấy đúng một phản hồi có nhãn AI dưới câu của A, kể cả sau khi tải lại. Dashboard ghi đã đăng và lượt thảo luận khán giả tăng một. Thử thêm lịch chưa công bố, câu khen đơn thuần, yêu cầu hoàn tiền, hai luồng nói về hai tập khác nhau và retry khi mất mạng. Với yêu cầu hoàn tiền, B chỉ thấy hướng dẫn chung; nội dung trao đổi riêng của A không xuất hiện trong dữ liệu trả về cho B.
