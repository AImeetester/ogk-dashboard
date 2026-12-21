# ogk-dashboard — Dashboard phụ huynh của OpenGuard Kids

Dashboard là trang web **dành cho phụ huynh**: đăng nhập, quản lý hồ sơ của con, tạo mã ghép thiết bị và quản lý thiết bị. Trang dùng được trên điện thoại.

Dashboard là **một app riêng chạy phía server** (FastAPI + Jinja2 + HTMX). Trình duyệt chỉ nói chuyện với app này; app gọi sang **API của server** bằng `httpx`. Hợp đồng với server là **Tài liệu tích hợp API v2** và `openapi.yaml` (Contract Pack v1.3.8) của nhóm server.

| Thành phần | Người làm | Repo |
|---|---|---|
| Dashboard phụ huynh (repo này) | Nguyễn Ngọc Phương Vy | `ogk-dashboard` |
| Tray UI (máy của trẻ) | Nguyễn Ngọc Phương Vy | `ogk-tray` |
| Agent Service | Vinh | `ogk-agent-service` |
| Server + API | Sang | `ogk-server` |

## Sơ đồ

```
Trình duyệt phụ huynh                 Dashboard (repo này)                    Server (Sang)
┌──────────────┐  cookie ogk_dash  ┌─────────────────────────┐  cookie ogk_session  ┌──────────┐
│ HTML + HTMX  │ ────────────────▶ │ FastAPI + Jinja2        │ ───────────────────▶ │  API v1  │
│              │ ◀──────────────── │ giữ phiên phía server   │ ◀─────────────────── │          │
└──────────────┘   trang HTML      └─────────────────────────┘  JSON, X-CSRF-Token  └──────────┘
```

- Trình duyệt **không bao giờ** thấy cookie `ogk_session` và `csrf_token` của server. Dashboard giữ chúng trong bộ nhớ, theo từng phụ huynh; trình duyệt chỉ có cookie `ogk_dash` (HttpOnly) để Dashboard nhận ra phiên.
- Vì trình duyệt không gọi thẳng API nên **không cần CORS** và không vướng chuyện cookie khác domain.

## Các file

| File | Nội dung |
|---|---|
| `app.py` | Toàn bộ Dashboard: cấu hình, phiên, hàm gọi API, các trang |
| `fake_api.py` | **API giả** mô phỏng server theo tài liệu API v2, dùng khi phát triển. Có thêm các đường dẫn `/test/...` chỉ để test |
| `templates/` | Các trang Jinja2. `base.html` là khung chung (nạp CSS, HTMX, câu nhắc form tiếng Việt) |
| `templates/ds_thiet_bi.html` | Phần danh sách thiết bị, HTMX tải lại mỗi 60 giây |
| `static/style.css` | Giao diện, dùng được trên điện thoại |
| `static/htmx.min.js` | Thư viện HTMX 2.0.11 (không sửa) |
| `requirements.txt` | `fastapi`, `uvicorn`, `jinja2`, `httpx`, `python-multipart` |

## Cài đặt (Python 3.11+)

```
cd C:\OGK\ogk-dashboard
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Linux: `python3 -m venv .venv` rồi `source .venv/bin/activate`.

## Chạy với API giả (không cần server, không cần tài khoản)

Mở 2 Terminal, cả hai đều có `(.venv)`:

```
# Terminal 1: API giả, cổng 8002
python fake_api.py

# Terminal 2: Dashboard, cổng 8001
python app.py
```

Mở `http://127.0.0.1:8001`.

| Tài khoản thử (API giả) | Mật khẩu | Dùng cho |
|---|---|---|
| `phuhuynh@test.vn` | `matkhau-thu-123` | Phụ huynh có sẵn 4 hồ sơ trẻ và vài thiết bị |
| `moi@test.vn` | `matkhau-tam-123` | Phụ huynh mới, bị bắt đổi mật khẩu |
| `admin@test.vn` | `matkhau-admin-123` | Quản trị viên (Dashboard chỉ báo "không phải phụ huynh") |

Tắt và chạy lại `fake_api.py` là dữ liệu về như ban đầu.

### Đường dẫn test của API giả (mở bằng trình duyệt, cổng 8002)

| Địa chỉ | Tác dụng |
|---|---|
| `/test/het-phien` | Xóa mọi phiên: Dashboard sẽ đưa về trang đăng nhập "phiên đã hết hạn" |
| `/test/doi-csrf` | Đổi `csrf_token` của mọi phiên: thử cơ chế lấy token mới và thử lại 1 lần |
| `/test/bat-doi-mat-khau` | Bắt `phuhuynh@test.vn` phải đổi mật khẩu |
| `/test/gioi-han-ip` | Giả lập đã đăng nhập 20 lần: lần sau nhận 429, nút đăng nhập đếm ngược |
| `/test/cham-lan-sau` | Lần tạo hồ sơ kế tiếp trả lời chậm 12 giây: thử chống tạo trùng (Idempotency-Key) |
| `/test/ma-ngan?giay=20` | Mã ghép tạo sau đó chỉ có hạn 20 giây (`?giay=600` để trả lại 10 phút) |
| `/test/xoa-ma` | Xóa các mã ghép chưa dùng (sau khi chạm giới hạn 3 mã) |
| `/test/doi-online` | Đảo online/offline các thiết bị: xem HTMX tự làm mới |
| `/test/bao-tri` | Bật/tắt bảo trì: `/health/ready` trả 503 |
| `/test/tao-yeu-cau` | Giả lập bé An gửi "xin thêm giờ"; `?loai=BLOCKED_SITE&ten_mien=scratch.mit.edu` để báo chặn nhầm |
| `/test/het-han-yeu-cau` | Mọi yêu cầu đang chờ chuyển sang hết hạn |
| `/test/xac-nhan-xoa` | Giả lập các máy đã xóa xong bộ đệm sau khi phụ huynh bấm xóa dữ liệu |
| `/test/lenh-xong` | Giả lập máy của con đã làm xong mọi lệnh đang chờ |

Các đường dẫn `/test/...` **chỉ có trong API giả**, server thật không có.

Yêu cầu của trẻ, lệnh khẩn (và báo cáo, nhật ký, xóa dữ liệu) đã có trong `openapi.yaml` nhưng **server chưa cài**: Dashboard làm theo contract và đã chạy với API giả; khi server cài xong các route này thì Dashboard dùng được ngay.

## Chạy với server thật

Cấu hình đọc từ **biến môi trường**, không cần sửa code:

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `OGK_API_GOC` | `http://127.0.0.1:8002/api/v1` (API giả) | Địa chỉ API của server, ví dụ `https://api.openguardkids.com/api/v1` |
| `OGK_COOKIE_SECURE` | `0` | Đặt `1` khi người dùng mở Dashboard qua **HTTPS** (cookie `ogk_dash` chỉ gửi qua HTTPS) |
| `OGK_DIA_CHI` | `127.0.0.1` | Địa chỉ lắng nghe. Để nguyên khi có nginx đứng trước |
| `OGK_CONG` | `8001` | Cổng |

Windows PowerShell (chỉ có tác dụng trong Terminal đó):

```
$env:OGK_API_GOC = "https://api.openguardkids.com/api/v1"
python app.py
```

Dòng đầu tiên app in ra cho biết đang dùng API nào, ví dụ:
`OGK Dashboard: http://127.0.0.1:8001  |  API: https://api.openguardkids.com/api/v1  |  cookie Secure: False`

## Triển khai lên VPS (cho người integrate)

App rất nhẹ (khoảng 50–100 MB RAM), chạy được trên VPS 1 GB cạnh API.

**1. Chạy đúng 1 tiến trình.** Phiên đăng nhập nằm trong bộ nhớ của app (`cac_phien`). Không chạy nhiều worker (`--workers`) hoặc nhiều bản cùng lúc, nếu không phụ huynh sẽ bị đăng xuất ngẫu nhiên. Tắt hoặc khởi động lại app thì mọi phụ huynh phải đăng nhập lại.

**2. Ví dụ systemd** (`/etc/systemd/system/ogk-dashboard.service`; sửa đường dẫn và user cho đúng):

```
[Unit]
Description=OGK Dashboard
After=network.target

[Service]
User=ogk
WorkingDirectory=/opt/ogk-dashboard
Environment=OGK_API_GOC=https://api.openguardkids.com/api/v1
Environment=OGK_COOKIE_SECURE=1
ExecStart=/opt/ogk-dashboard/.venv/bin/python app.py
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

**3. Ví dụ nginx**: thêm vào `server { ... }` của domain đang chạy API. `/api/` vẫn vào server như cũ; các đường dẫn còn lại vào Dashboard:

```
location / {
    proxy_pass http://127.0.0.1:8001;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

`location /api/` đã có thì giữ nguyên (nginx chọn khối khớp dài nhất, nên `/api/...` không bị chuyển sang Dashboard).

**4. IP của phụ huynh.** App chạy uvicorn với `proxy_headers`, chỉ tin header của nginx gửi từ `127.0.0.1`, nên `request.client.host` là IP thật của phụ huynh. App luôn gửi IP đó lên server trong `X-Forwarded-For`. Hiện server **chỉ lấy IP của bên kết nối trực tiếp** (là Dashboard), xem mục Giới hạn.

**5. Kiểm tra sau khi triển khai:** mở trang đăng nhập (app tự gọi `/health/ready`; server lỗi thì trang báo "đang bảo trì" hoặc "không kết nối được"), đăng nhập, mở "Hồ sơ của con", mở "Thiết bị" và để yên 60 giây xem danh sách tự làm mới (tab Network có request `danh-sach`).

## Đối chiếu đề bài → trang

| Yêu cầu | Trang / hàm trong `app.py` |
|---|---|
| F5 đăng nhập, đổi mật khẩu bắt buộc, phiên, đăng xuất | `/login`, `/doi-mat-khau`, `/logout`; `goi_api_dang_nhap` xử lý 401, CSRF, `PASSWORD_CHANGE_REQUIRED` |
| F4 tài khoản phụ huynh | `/tai-khoan` |
| F4 hồ sơ trẻ (1 phụ huynh : n trẻ) | `/con` (phân trang `next_cursor`), `/con/them` (`Idempotency-Key`), `/con/<id>/sua` (`version`, 409) |
| Mục 2.3 ghép thiết bị, Nghị định 13/2023 | `/con/<id>/ma-ghep`: văn bản đồng ý v1 (`PHIEN_BAN_DONG_Y`), mã hiện một lần, đếm ngược 10 phút, giới hạn 3 mã |
| F4, F5 thiết bị (n trẻ : m thiết bị) | `/con/<id>/thiet-bi`: online/offline, đổi tên, thu hồi, gỡ; HTMX tự làm mới 60 giây kèm `X-OGK-Background: 1` |
| F1 hạn mức ngày thường / cuối tuần, lịch tuần 7 × 48 ô | `/con/<id>/gio-dung-may`: lưu phiên bản mới của chính sách (`expected_version`, 409), giữ nguyên các phần khác của chính sách |
| F2 luật chặn: 6 nhóm nội dung, SafeSearch, luật ứng dụng, luật tên miền, trang miễn chặn | `/con/<id>/luat-chan`: mỗi phần lưu thành phiên bản chính sách mới; lỗi theo `details[].issue` (`EXEMPTION_CONFLICT`, `DUPLICATE`…), cảnh báo `EXEMPTION_PRESERVED` |
| F3, NT3 duyệt yêu cầu của trẻ (xin thêm 15 phút, báo chặn nhầm trang) | `/con/<id>/yeu-cau`: Đồng ý / Từ chối kèm lời nhắn; xử lý 409 `REQUEST_ALREADY_RESOLVED`, `REQUEST_EXPIRED`, `TARGET_DEVICE_INACTIVE`; HTMX tự làm mới 60 giây (bỏ qua khi đang gõ lời nhắn) |
| F3 báo cáo: thời lượng theo ngày và tuần, top 10 ứng dụng, top 10 tên miền, số lần bị chặn | `/con/<id>/bao-cao` (7 ngày) và `?kieu=tuan` (8 tuần): gọi 4 route `/children/<id>/reports/...` cùng khoảng ngày theo múi giờ của con; biểu đồ cột vẽ bằng thẻ `<progress>` (xanh = đã dùng, xám = hạn mức), không cần thư viện; ghi rõ ứng dụng là thời gian chạy, tên miền là số lần tra cứu (ước lượng) |
| F4 nhật ký kiểm toán: ai, lúc nào, IP nào, giá trị cũ và mới | `/con/<id>/nhat-ky`: `GET /children/<id>/policy-history` (phân trang `next_cursor`); `so_sanh_chinh_sach` so `previous_value` với `new_value`, mỗi mục thay đổi một dòng (hạn mức, lịch, SafeSearch, từng nhóm, từng luật ứng dụng / trang web) |
| F3 xóa dữ liệu của con (server và bộ đệm của agent): toàn bộ, hoặc từ đầu đến hết một ngày | `/con/<id>/xoa-du-lieu`: phải tick xác nhận; `POST /children/<id>/activity-deletions` thân `{}` (xóa toàn bộ) hoặc `{"range_end": ...}` (23:59:59 ngày đã chọn theo giờ của con, đổi ra UTC; chọn hôm nay thì dùng bây giờ) kèm `Idempotency-Key`; hiện khoảng đã xóa và trạng thái xóa trên server và từng máy (`PENDING`, `DELIVERED`, `CONFIRMED`, `UNCONFIRMABLE`) |
| F4 lệnh khẩn: khóa ngay, mở khóa, cộng 15 phút | Nút trên từng máy ở `/con/<id>/thiet-bi`; `POST /devices/<id>/commands` kèm `Idempotency-Key`; hiện trạng thái lệnh gần nhất |
| Mục 2.2 giao diện, dùng được trên điện thoại | `static/style.css`; trang lỗi hiện `request_id`; `/health/ready` khi mở trang đăng nhập |

Văn bản đồng ý v1 trong `templates/ma_ghep.html` phải khớp với màn hình "OpenGuard Kids thu thập gì?" của Tray và với PRIVACY.md. Sửa văn bản thì đổi `PHIEN_BAN_DONG_Y` và báo nhóm server.

## Giới hạn đã biết

- **IP trong nhật ký:** server chỉ lấy IP của bên kết nối trực tiếp, nên mọi phụ huynh đi qua Dashboard đều có chung IP của Dashboard. Ảnh hưởng: nhật ký kiểm toán (F4) ghi IP của Dashboard; giới hạn 20 lần đăng nhập / 15 phút / IP dùng chung cho mọi phụ huynh. Cách khắc phục: server tin `X-Forwarded-For` khi request đến từ Dashboard. Theo `openapi.yaml`, server có cấu hình `OGK_TRUSTED_PROXIES` cho việc này: thêm địa chỉ của Dashboard (ví dụ `127.0.0.1` nếu chạy cùng VPS và gọi API qua `http://127.0.0.1`) là xong, Dashboard không phải sửa gì.
- **Phiên trong bộ nhớ:** khởi động lại app thì phụ huynh phải đăng nhập lại; chỉ chạy được 1 tiến trình.
- **Báo cáo, nhật ký, xóa dữ liệu:** server đã cài các route `/children/<id>/reports/...` (US11, Contract Pack v1.9.0), `/children/<id>/policy-history` và `/children/<id>/activity-deletions`; Dashboard đã chạy với server thật. Ngày có `status` = `UNAVAILABLE` (đã xóa hoặc quá 90 ngày) hiện "Dữ liệu đã xóa" / "Quá 90 ngày, đã tự xóa" thay cho 0, kèm tóm tắt từ `unavailable_days`; server chỉ trả `quota_sec` cho hôm nay nên cột Hạn mức chỉ có ở ngày hôm nay.
- **Nhật ký chỉ gồm thay đổi luật:** đề F4 yêu cầu nhật ký "mọi thay đổi". `openapi.yaml` v1.3.8 mới có lịch sử chính sách; thay đổi tài khoản và hồ sơ trẻ (US7) chưa có route nên Dashboard chưa hiện.
- **Xóa dữ liệu theo khoảng:** Dashboard có "toàn bộ" và "từ đầu đến hết một ngày" (`range_end`); chưa có ô chọn ngày bắt đầu (`range_start`).
- **Múi giờ trên Windows:** máy Windows chưa cài gói `tzdata` thì Dashboard tính "hôm nay" theo giờ Việt Nam. Trên VPS Linux không bị.
- **Không có trang quản trị** (nhóm đã chốt): tài khoản phụ huynh do server cấp.

## Lưu ý cho người sửa code

1. Trang cần đăng nhập thì gọi API qua `goi_api_dang_nhap`, **không** gọi `http_api` trực tiếp: hàm này lo cookie, CSRF, thử lại khi `CSRF_FAILED`, hết phiên, bắt đổi mật khẩu.
2. Xử lý lỗi theo `error.code` (và `details[].field` cho lỗi 422), **không** dựa vào `message` của server.
3. Không in mật khẩu, cookie, `csrf_token` ra log hay đưa lại vào trang.
4. `httpx.Client` dùng chung cho mọi phụ huynh nên **không được nhớ cookie** (`KhongLuuCookie`). Cookie của ai do code tự gắn cho đúng người đó.
5. Câu thông báo trên trang lấy từ bảng `THONG_BAO` theo khóa; không hiện chữ lấy thẳng từ địa chỉ trang.
6. Sửa hồ sơ trẻ, thiết bị luôn gửi kèm `version`; gặp 409 thì tải lại bản mới, **không** tự ghi đè.
7. Request HTMX tự động phải gửi `nen=True` (header `X-OGK-Background: 1`) để không gia hạn phiên; chuyển trang khi đang dùng HTMX thì trả `HX-Redirect`, không trả 303.
8. File dùng UTF-8, xuống dòng kiểu Windows (CRLF).