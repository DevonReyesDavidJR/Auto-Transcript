# Tìm video theo chủ đề & chú thích chữ trên hình

## Mục đích
Có nguồn video đều để đăng YouTube Shorts mà không phải dò Douyin bằng tay, và để người xem Thái hiểu cả chữ Trung trên biển hiệu, b-roll.

## Tìm video
- Trang **Tìm video**: chủ đề, nguồn (kênh đã lưu, toàn Douyin), khung hình, lượt thích, thời lượng, chu kỳ tự quét.
- Chủ đề tiếng Việt được dịch sang tiếng Trung, người dùng sửa được trước khi tìm.
- Mặc định **ưu tiên dọc**: dọc/vuông xếp trước, ngang xếp sau. Có lựa chọn "Chỉ dọc". Mặc định tối đa 3 phút (giới hạn Shorts).
- Xem: phát thẳng từ Douyin qua backend, chưa tải về. Biên tập: tải, nhận dạng, dịch và mở trang Biên tập.
- Douyin đòi CAPTCHA/đăng nhập: báo rõ, có nút mở trình duyệt để xác minh. Phần quét kênh vẫn trả kết quả.
- Tự quét chỉ chạy khi app đang mở.

## Chữ trên hình
OCR offline (RapidOCR), 2 khung/giây. Video dài hơn 4 phút được lấy mẫu thưa hơn (tối đa 480 khung).

**Làm mờ tự động**
- Phụ đề gốc là hàng chữ có nhiều câu khác nhau trùng với lời thoại. Vùng mờ bám theo từng câu, không đặt khung trước.
- Mỗi vùng mờ bắt đầu sớm và kết thúc muộn hơn một mẫu để chữ không lộ ra.
- Người dùng chỉ bật hoặc tắt. Video chưa dò sẽ được dò khi xuất.

**Chú thích tiếng Thái**
- Chỉ dịch chữ mà video muốn người xem thấy: chữ to và giữ ít nhất 1,5 giây, hoặc chữ được nhắc trong lời thoại.
- Bỏ qua nhãn mác, bao bì, watermark Douyin và chữ lặp lại.
- Font Itim, khác hẳn sub chính, đặt sát mép trên. Nếu biển hiệu ở mép trên thì nằm ngay dưới biển hiệu.
- Tối đa 2 chú thích cùng lúc, mỗi chú thích hiện 2 đến 8 giây.
- Sửa, xoá, quét lại được ở trang Biên tập. Lỗi OCR không làm hỏng phụ đề chính.
- Series tự động có làm mờ nhưng không gắn chú thích, vì video được đăng mà không có người duyệt.

## Cách làm đã cân nhắc
- **Chọn: nguồn dọc 9:16**, không chuyển đổi khung. Nguồn 16:9 phải cắt hoặc thêm nền mờ.
- **Chọn: OCR offline**, chạy giống nhau trên Mac và Windows. Model hình ảnh trả phí hiểu ngữ cảnh tốt hơn nhưng cần API key.
