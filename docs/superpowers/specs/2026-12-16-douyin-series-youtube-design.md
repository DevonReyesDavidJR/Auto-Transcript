# Từ series ẩm thực Douyin đến playlist YouTube tiếng Thái

## Cách vận hành đã chọn

Người dùng mở Mac và mở app. Sau lần kết nối Google và chọn kênh YouTube, app tự tìm tác giả mới từ video liên quan, đề xuất series ẩm thực Trung Quốc và chờ chủ kênh duyệt từng bộ. Với bộ đã duyệt, app tải từng tập, tạo lời đọc và phụ đề Thái rồi đăng vào playlist của series. Mục tiêu là 10 video mỗi ngày khi đủ nguồn, máy đang chạy và YouTube cho phép đăng. Không yêu cầu duyệt từng tập.

Người dùng chọn phương án A. Với bộ 64 tập, sáu ngày đầu lần lượt đăng các tập 1–10, 11–20 cho tới 51–60. Ngày thứ bảy đăng 61–64. Đề xuất để duyệt là bắt đầu bộ kế tiếp vào ngày thứ tám. Mỗi ngày chỉ có một series. Nếu tác giả bổ sung tập sau khi đã chuyển bộ, xếp các tập mới vào hàng chờ để tiếp tục playlist cũ sau bộ đang chạy.

## Các phương án đã cân nhắc

- A tập trung toàn bộ lượt đăng trong ngày vào một series. Người dùng chọn cách này để duy trì mạch tập.
- B chia hai bộ, mỗi bộ năm tập mỗi ngày. Hai playlist cùng tiến triển nhưng khán giả chờ lâu hơn để xem hết từng bộ.
- C chia năm bộ, mỗi bộ hai tập mỗi ngày. Nội dung đa dạng hơn và thời gian hoàn thành mỗi bộ dài nhất.

Về nguồn, người dùng chọn vận hành trên Mac và muốn xây dựa trên Evil0ctal/Douyin_TikTok_Download_API. Bản thử đã dùng trình duyệt cùng bộ phân tích của DTK 5.2.0 tại commit f8333fe. Từ một video của 舌尖漫游记, app thử nghiệm đọc được 10 video liên quan, tìm thấy tác giả 刘小欠教做菜 và đối chiếu được đủ 64 mã video khác nhau với nhãn tập 1–64 của 家常菜合集. Thử nghiệm này chưa đo thông lượng dịch, render hoặc đăng.

## Sử dụng DTK trên Mac

Dùng hợp đồng API v5 của DTK cho video, bài đăng của tác giả, video liên quan, danh sách series của tác giả và các trang tập trong series. Dùng khả năng tải, kho nội dung, bộ nhớ đệm và theo dõi tác vụ của DTK khi dịch vụ đã chạy tại máy. Xử lý cả kết quả trả ngay và tác vụ trả HTTP 202. Lưu mã tác vụ để lấy kết quả khi mở lại app. Với tác vụ lỗi, phân biệt lỗi nguồn, xác thực, giới hạn lượt gọi và dữ liệu thay đổi.

Bản v5 hỗ trợ Mac Apple Silicon qua Docker. Máy thử nghiệm chưa có Docker hoặc bộ dịch vụ PostgreSQL/TimescaleDB và Redis mà v5 yêu cầu để chạy trực tiếp. Giữ đường đọc dữ liệu công khai bằng trình duyệt và bộ phân tích DTK đã thử làm phương án chạy gọn. Khi bật dịch vụ đầy đủ, chọn cổng loopback riêng vì app hiện chiếm cổng 8000. Dùng khóa của instance cục bộ. Duy trì tương thích với cấu hình cookie và API cũ. Các chức năng khác nền tảng như TikTok, theo dõi live hoặc quản trị người dùng nằm ngoài luồng series Douyin.

Đi từ video nguồn tới video liên quan rồi tới tác giả mới. Bản DTK hiện tại không cung cấp tìm kiếm từ khóa Douyin. So khớp chủ đề từ tên series, tên tập và mô tả mẫu. Ưu tiên series có món ăn, cách chế biến hoặc địa phương Trung Quốc rõ ràng. Đề xuất ban đầu chọn bộ đủ thứ tự, có nhiều tập sẵn sàng nhất, phá hòa bằng mã bộ để lần chạy lại cho cùng kết quả. Ngưỡng like dùng để tìm nguồn mới, không loại một tập nằm giữa bộ đã chọn.

Chỉ nhận series có mã bộ và tập có số thứ tự đối chiếu được từ nguồn. Phân trang tới cuối, phát hiện cursor lặp, số tập thiếu, số bị trùng với hai video khác nhau và video bị gỡ. Khoá định danh là nền tảng, mã bộ và mã video. Cố định thứ tự hàng đợi khi đang xử lý. Khi chưa xác minh được tập tiếp theo, dừng đăng ngay trước khoảng trống và báo rõ tập nào cần kiểm tra. CAPTCHA được giải trong cửa sổ Douyin do người dùng điều khiển. Trong thời gian chờ, app vẫn xử lý tập đã tải.

## Bản tiếng Thái

Lấy luồng video sạch, chất lượng cao nhất mà nguồn thực sự cung cấp. Khi không có luồng phù hợp, ghi nhận lý do tại tập đó. Bản phân phối từ Douyin có thể đã qua nén. Giữ hình gốc, tách giọng Trung, giữ nhạc và hiệu ứng. Nhận dạng có mốc thời gian bằng Whisper trên máy. Dịch bằng mô hình Trung–Thái chạy tại máy và đọc bằng giọng Thái cục bộ. Đánh giá giọng Kanya có sẵn trên macOS và mô hình dịch với mẫu tên món, nguyên liệu và tên vùng miền trước khi chọn mặc định. Dữ liệu thoại không cần gửi đến dịch vụ dịch hoặc đọc bên ngoài. Phụ đề được ghi vào hình và xuất kèm SRT.

Nếu lời Thái vượt khung, tự dịch ngắn lại rồi tổng hợp và đo lại, tối đa hai lần. Sau đó đưa tập vào mục cần xử lý và tiếp tục chuẩn bị các tập sau. Phần đăng vẫn giữ thứ tự. Dùng bản xem thử để kiểm tra âm lượng, chữ Thái và lời nói có khớp cảnh. Với đích YouTube Shorts, kiểm tra tỷ lệ và thời lượng trước khi đăng. Với tập đủ ngắn, đề xuất đặt nguồn ngang trên nền dọc làm mờ để giữ trọn hình. Tập vượt thời lượng Shorts được đăng nguyên tập dưới dạng video thường, giữ tỷ lệ nguồn, đúng vị trí trong cùng playlist và tính một lượt trong giới hạn 10 video mỗi ngày.

## Đăng lên YouTube và phục hồi

Đăng nhập OAuth cho ứng dụng desktop qua trình duyệt Google, hiển thị kênh đích để người dùng xác nhận một lần và lưu token làm mới trong Keychain. Cần thông tin OAuth của dự án đã bật YouTube Data API. Kiểm tra hạn mức và khả năng đăng công khai của dự án trước khi bật tự động; dự án chưa qua kiểm tra của YouTube có thể bị giới hạn ở chế độ riêng tư. Chỉ bật lịch đăng sau khi đã chọn kênh và người dùng bật chế độ tự động. Mặc định đề xuất đăng công khai với tiêu đề, mô tả và tên playlist bằng tiếng Thái, gồm tên bộ và số tập.

Lưu trạng thái mỗi bước bằng SQLite. Mỗi playlist ánh xạ từ kênh YouTube và mã series. Chỉ một tiến trình được giữ quyền đăng. Lưu phiên upload có thể tiếp tục, mã video YouTube và mục playlist riêng biệt. Nếu tải video xong nhưng thêm playlist lỗi, thử lại bước playlist. Nếu mất phản hồi sau khi đăng, đối chiếu phiên tải và danh sách video của kênh trước khi gửi lại. Kết quả mơ hồ chuyển sang chờ đối chiếu. Áp dụng cùng nguyên tắc khi tạo playlist. Chỉ cho tập tiếp theo đăng khi tập trước đã có đúng playlist và vị trí. Nếu một video nguồn xuất hiện trong hai bộ, tái sử dụng bản đã đăng khi phù hợp.

Đếm số video đã đăng trong ngày theo múi giờ của Mac, lưu thời điểm UTC. Lượt thêm playlist lại không tăng bộ đếm. Đề xuất đăng lần lượt khi máy mở, dừng ở 10, không bù lượt của ngày tắt máy. Máy ngủ giữa chừng sẽ tiếp tục sau khi mở. Lập danh mục trước và tải dự trữ theo dung lượng còn trống. Máy thử chỉ còn khoảng 17 GiB tại thời điểm khảo sát, vì vậy không tải hàng chục video 4K cùng lúc. Dọn tệp tạm do tác vụ tự tạo sau khi đã xác nhận kết quả, giữ lịch sử, phụ đề và bản xuất theo chính sách dung lượng có thể cấu hình.

## Duyệt nguồn một lần cho từng series

Chủ kênh chọn phương án B về nguồn. Khi phát hiện một bộ mới, app hiển thị tên tác giả, liên kết bộ gốc, số tập và các tập mẫu trong mục Chờ duyệt. Chủ kênh duyệt một lần để app tự tải, dịch và đăng cả bộ. Mỗi bộ khác của cùng tác giả cần được duyệt riêng.

Đề xuất lưu quyết định theo mã tác giả, mã bộ và kênh YouTube đích để các tập mới của cùng bộ cũng được xử lý tự động. Có thể thu hồi quyết định để dừng các lượt đăng tiếp theo. App kiểm tra trạng thái duyệt trước khi bắt đầu xử lý và trước khi đăng, kể cả khi tiếp tục tác vụ cũ sau khi mở máy.

## Nghiệm thu

1. Mở app hai lần không tạo hai hàng đợi đăng. App tìm được một series của tác giả mới và lưu từng mã video cùng thứ tự.
2. Hoàn thành một tập thật với dịch và giọng Thái cục bộ. Đo thời gian và dung lượng trên Mac để ước lượng số giờ mở máy cho 10 tập.
3. Kiểm chứng giới hạn 10/ngày, tình huống bộ kết thúc giữa ngày và trường hợp thiếu tập. Ngắt mạng sau mỗi bước có tác dụng bên ngoài, mở app lại và xác nhận chỉ có một video ở đúng vị trí trong playlist.
4. Sau khi chủ kênh kết nối Google, kiểm tra bằng một lượt đăng thử riêng tư được cho phép, đối chiếu video và playlist qua API trước khi bật đăng công khai.
5. Kiểm tra hai bộ cùng tác giả, chỉ bộ đã duyệt được tự xử lý. Kiểm tra một tập dài giữa hai tập Shorts, cả ba phải xuất hiện theo thứ tự trong cùng playlist và tính ba lượt.
6. Trang trạng thái hiển thị series đang chạy, tập tiếp theo, số đã đăng hôm nay và nguyên nhân đang chờ. Các quyết định chọn model, kích thước bộ đệm, lịch thử lại và giới hạn xử lý song song thuộc phần triển khai dựa trên đo đạc thực tế.

[Nguồn DTK](https://github.com/Evil0ctal/Douyin_TikTok_Download_API/tree/f8333fe) · [Series dùng để đối chiếu](https://www.douyin.com/collection/7638494259909396518/1)
