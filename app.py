# OGK Dashboard - trang web dành cho phụ huynh của OpenGuard Kids (xem README.md)
# Người viết: Nguyễn Ngọc Phương Vy
# Cài thư viện:  pip install -r requirements.txt
# Chạy thử:      python app.py   (chạy fake_api.py trước, ở một Terminal khác)
# Server thật:   đặt biến môi trường OGK_API_GOC=https://api.openguardkids.com/api/v1
#                (xem README.md, mục "Chạy với server thật" và "Triển khai lên VPS")
# Chức năng: đăng nhập, tài khoản, hồ sơ trẻ, ghép thiết bị, thiết bị và lệnh khẩn, giờ dùng máy,
#   luật chặn, duyệt yêu cầu của trẻ, báo cáo, nhật ký thay đổi luật, xóa dữ liệu của con
# Khớp Tài liệu tích hợp API v2 + openapi.yaml (Contract Pack v1.3.8)
# Chỉ chạy 1 tiến trình: phiên đăng nhập nằm trong bộ nhớ (cac_phien).

import http.cookiejar
import os
import re
import secrets
import uuid
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
import uvicorn
from fastapi import FastAPI, Form, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

# ---- Cấu hình: đọc từ biến môi trường, không có thì dùng giá trị mặc định khi phát triển ----
# Triển khai thật chỉ cần đặt biến môi trường, KHÔNG sửa code (xem README.md, mục Triển khai).
#   OGK_API_GOC        địa chỉ API của server (mặc định: API giả trên máy mình)
#   OGK_COOKIE_SECURE  "1" khi trang chạy qua HTTPS (cookie chỉ gửi qua HTTPS)
#   OGK_DIA_CHI        địa chỉ lắng nghe (mặc định 127.0.0.1: chỉ máy này / nginx gọi được)
#   OGK_CONG           cổng (mặc định 8001)
# Server thật: https://api.openguardkids.com/api/v1 (địa chỉ sslip.io cũ đã ngừng từ 10/12)
API_GOC = os.environ.get("OGK_API_GOC", "http://127.0.0.1:8002/api/v1").rstrip("/")
COOKIE_SECURE = os.environ.get("OGK_COOKIE_SECURE", "0") == "1"
DIA_CHI = os.environ.get("OGK_DIA_CHI", "127.0.0.1")
CONG = int(os.environ.get("OGK_CONG", "8001"))

THU_MUC = Path(__file__).parent
TEN_COOKIE = "ogk_dash"     # cookie riêng của Dashboard, KHÔNG phải cookie của Sang

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=THU_MUC / "static"), name="static")
templates = Jinja2Templates(directory=THU_MUC / "templates")


# ==== 1. Phiên phía server ====
# ma_phien (nằm trong cookie ogk_dash của trình duyệt) ->
#     {"ogk_session", "csrf": của Sang, "email", "role", "must_change_password"}
# Trình duyệt không bao giờ thấy ogk_session và csrf_token của Sang.
# Giữ trong bộ nhớ: tắt app là mọi phụ huynh phải đăng nhập lại (chấp nhận được với đồ án).
cac_phien = {}

# Câu thông báo cố định: chỉ hiện câu có trong bảng, không hiện chữ lấy thẳng từ địa chỉ
THONG_BAO = {
    "het_phien": "Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.",
    "da_dang_xuat": "Bạn đã đăng xuất.",
    "da_doi_mat_khau": "Đã đổi mật khẩu.",
    "da_luu": "Đã lưu.",
    "da_them_con": "Đã tạo hồ sơ trẻ.",
    "da_sua_con": "Đã lưu hồ sơ trẻ.",
    "khong_thay_con": "Không tìm thấy hồ sơ này.",
    "ma_da_hien": "Mã ghép chỉ hiện một lần. Nếu chưa kịp ghi lại, hãy tạo mã mới.",
    "da_doi_ten_tb": "Đã đổi tên thiết bị.",
    "da_thu_hoi": "Đã thu hồi thiết bị.",
    "da_go": "Đã gỡ thiết bị.",
    "khong_thay_tb": "Không tìm thấy thiết bị này.",
    "tb_da_doi": "Thiết bị vừa thay đổi trạng thái, đây là thông tin mới nhất.",
    "bao_tri": "Hệ thống đang bảo trì, một số chức năng có thể chưa dùng được. Vui lòng thử lại sau.",
    "mat_ket_noi": "Không kết nối được máy chủ OpenGuard Kids. Vui lòng thử lại sau.",
    "da_luu_gio": "Đã lưu giờ dùng máy. Máy của con sẽ nhận luật mới trong vài giây.",
    "da_luu_luat": "Đã lưu luật chặn. Máy của con sẽ nhận luật mới trong vài giây.",
    "da_dong_y": "Đã đồng ý. Con sẽ thấy câu trả lời trên máy.",
    "da_tu_choi": "Đã từ chối. Con sẽ thấy câu trả lời trên máy.",
    "yc_da_xu_ly": "Yêu cầu này đã được trả lời trước đó (có thể ở tab hoặc máy khác).",
    "yc_het_han": "Yêu cầu này đã hết hạn nên không trả lời được nữa.",
    "may_khong_hoat_dong": "Máy gửi yêu cầu đã bị thu hồi hoặc gỡ nên không cộng giờ được.",
    "khong_thay_yc": "Không tìm thấy yêu cầu này.",
    "da_gui_LOCK": "Đã gửi lệnh khóa máy. Máy của con sẽ khóa trong vài giây nếu đang trực tuyến.",
    "da_gui_UNLOCK": "Đã gửi lệnh mở khóa. Máy của con sẽ mở trong vài giây nếu đang trực tuyến.",
    "da_gui_GRANT_EXTRA_TIME": "Đã gửi lệnh cộng 15 phút cho hôm nay.",
    "lenh_khong_gui_duoc": "Không gửi được lệnh: thiết bị không còn hoạt động.",
    "da_yeu_cau_xoa": "Đã gửi yêu cầu xóa. Server xóa dữ liệu của con, rồi gửi lệnh xóa tới từng máy; "
                      "trạng thái từng máy ở bảng dưới.",
    "chua_dong_y_xoa": "Hãy đánh dấu ô xác nhận trước khi xóa.",
    "sai_ngay_xoa": "Hãy chọn một ngày hợp lệ (không sau hôm nay) để xóa dữ liệu đến hết ngày đó.",
}

NHOM_TUOI = {
    "UNDER_6": "Dưới 6 tuổi",
    "AGE_6_11": "6–11 tuổi",
    "AGE_12_14": "12–14 tuổi",
    "AGE_15_17": "15–17 tuổi",
}

# Danh sách múi giờ cho phụ huynh chọn (tài liệu API: "nên cho người dùng chọn từ danh sách").
# Giá trị gửi server là tên IANA; chữ hiện lên là tên nước cho dễ hiểu.
MUI_GIO = {
    "Asia/Ho_Chi_Minh": "Việt Nam (UTC+7)",
    "Asia/Bangkok": "Thái Lan (UTC+7)",
    "Asia/Jakarta": "Indonesia - Jakarta (UTC+7)",
    "Asia/Singapore": "Singapore (UTC+8)",
    "Asia/Kuala_Lumpur": "Malaysia (UTC+8)",
    "Asia/Manila": "Philippines (UTC+8)",
    "Asia/Shanghai": "Trung Quốc (UTC+8)",
    "Asia/Seoul": "Hàn Quốc (UTC+9)",
    "Asia/Tokyo": "Nhật Bản (UTC+9)",
    "Australia/Sydney": "Úc - Sydney (UTC+10/+11)",
    "Europe/London": "Anh (UTC+0/+1)",
    "Europe/Berlin": "Đức (UTC+1/+2)",
    "America/New_York": "Mỹ - New York (UTC-5/-4)",
    "America/Los_Angeles": "Mỹ - Los Angeles (UTC-8/-7)",
}
MUI_GIO_MAC_DINH = "Asia/Ho_Chi_Minh"

# Lời nhắn cho lỗi 422 theo TÊN Ô (details[].field), không dùng message tiếng Anh của server.
# Tên ô đúng theo openapi.yaml: display_name, age_band, time_zone
LOI_THEO_O = {
    "display_name": "Tên phải dài 1–64 ký tự.",
    "age_band": "Hãy chọn nhóm tuổi.",
    "time_zone": "Hãy chọn múi giờ trong danh sách.",
}


def lay_phien(request):
    ma = request.cookies.get(TEN_COOKIE)
    if ma is None:
        return None, None
    return ma, cac_phien.get(ma)


def xoa_phien(ma):
    cac_phien.pop(ma, None)


# ==== 2. Gọi API ====

class KhongLuuCookie(http.cookiejar.DefaultCookiePolicy):
    # httpx.Client mặc định tự nhớ cookie. Một Client dùng chung cho mọi phụ huynh
    # mà tự nhớ thì cookie của người này có thể bị gửi kèm request của người khác.
    # Nên cấm Client nhớ: cookie của ai do mình tự gắn cho đúng người đó.
    def set_ok(self, cookie, request):
        return False


http_api = httpx.Client(
    base_url=API_GOC,
    timeout=10.0,
    cookies=http.cookiejar.CookieJar(policy=KhongLuuCookie()),
)


def ip_phu_huynh(request):
    # Chạy trên máy mình: luôn là 127.0.0.1.
    # Lên VPS sau nginx: phải lấy IP thật mà nginx chuyển tới (làm khi triển khai).
    return request.client.host if request.client else ""


def goi_api(request, phuong_thuc, duong_dan, phien=None, json=None, nen=False,
            params=None, them_header=None):
    """Gọi API của Sang. Trả về httpx.Response, hoặc None nếu không kết nối được."""
    headers = {"X-Forwarded-For": ip_phu_huynh(request)}
    if them_header:
        headers.update(them_header)
    if phien is not None:
        headers["Cookie"] = f"ogk_session={phien['ogk_session']}"
        if phuong_thuc != "GET":
            headers["X-CSRF-Token"] = phien["csrf"]
    if nen:
        # Request tự động (làm mới định kỳ): báo server đừng gia hạn phiên
        headers["X-OGK-Background"] = "1"
    try:
        return http_api.request(phuong_thuc, duong_dan, headers=headers,
                                json=json, params=params)
    except httpx.HTTPError:
        return None


def ma_loi(tra_ve):
    """Đọc error.code. Chỉ dựa vào code, không dựa vào message."""
    try:
        return tra_ve.json()["error"]["code"]
    except (ValueError, KeyError, TypeError):
        return f"HTTP_{tra_ve.status_code}"


def loi_tung_o(tra_ve):
    """Lỗi 422: trả về {tên ô: lời nhắn} để tô đỏ đúng ô."""
    try:
        chi_tiet = tra_ve.json()["error"].get("details") or []
    except (ValueError, KeyError, TypeError, AttributeError):
        return {}
    ket_qua = {}
    for muc in chi_tiet:
        o = muc.get("field") if isinstance(muc, dict) else None
        if o:
            ket_qua[o] = LOI_THEO_O.get(o, "Giá trị không hợp lệ.")
    return ket_qua


# ---- Xử lý lỗi chung: mọi trang đã đăng nhập đều gọi API qua hàm dưới ----

class CanChuyenTrang(Exception):
    """Ném ra khi phải đưa phụ huynh sang trang khác (hết phiên, phải đổi mật khẩu...)."""
    def __init__(self, dich):
        self.dich = dich


class MatKetNoi(Exception):
    pass


def la_htmx(request):
    """Request do HTMX gửi (tự làm mới một phần trang) có header HX-Request: true."""
    return request.headers.get("HX-Request") == "true"


@app.exception_handler(CanChuyenTrang)
def xu_ly_chuyen_trang(request, loi):
    if la_htmx(request):
        # HTMX chỉ thay một phần trang: nếu trả 303 thì trang đăng nhập bị nhét vào giữa trang.
        # Header HX-Redirect bảo HTMX chuyển CẢ trang sang địa chỉ mới.
        tra_ve = Response(status_code=200, headers={"HX-Redirect": loi.dich})
    else:
        tra_ve = RedirectResponse(loi.dich, status_code=303)
    if loi.dich.startswith("/login"):
        tra_ve.delete_cookie(TEN_COOKIE, path="/")
    return tra_ve


@app.exception_handler(MatKetNoi)
def xu_ly_mat_ket_noi(request, loi):
    if la_htmx(request):
        # 204: HTMX giữ nguyên danh sách đang hiện, 60 giây sau tự thử lại
        return Response(status_code=204)
    return templates.TemplateResponse(
        request, "loi.html",
        {"thong_bao": "Không kết nối được máy chủ OpenGuard Kids. Thử lại sau."},
        status_code=503,
    )


def can_dang_nhap(request):
    """Trả về (ma, phien). Chưa đăng nhập thì chuyển về trang đăng nhập."""
    ma, phien = lay_phien(request)
    if phien is None:
        raise CanChuyenTrang("/login")
    return ma, phien


def can_phu_huynh(request):
    """Trang chỉ dành cho phụ huynh đã đổi mật khẩu."""
    ma, phien = can_dang_nhap(request)
    if phien["must_change_password"]:
        raise CanChuyenTrang("/doi-mat-khau")
    if phien["role"] != "PARENT":
        raise CanChuyenTrang("/")
    return ma, phien


def ma_yeu_cau(tra_ve):
    """request_id: gửi kèm khi báo lỗi cho nhóm server."""
    try:
        return tra_ve.json()["error"].get("request_id")
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def trang_loi(request, tra_ve):
    return templates.TemplateResponse(
        request, "loi.html",
        {"thong_bao": f"Có lỗi từ máy chủ ({ma_loi(tra_ve)}).",
         "request_id": ma_yeu_cau(tra_ve)},
    )


def lam_moi_phien(request, phien):
    """GET /auth/session: lấy csrf_token mới và must_change_password hiện tại.
    Trả về True nếu được."""
    tra_ve = goi_api(request, "GET", "/auth/session", phien)
    if tra_ve is None or tra_ve.status_code != 200:
        return False
    du_lieu = tra_ve.json()
    phien["csrf"] = du_lieu["csrf_token"]
    phien["must_change_password"] = du_lieu.get("must_change_password", False)
    return True


def goi_api_dang_nhap(request, phuong_thuc, duong_dan, json=None, nen=False,
                      params=None, them_header=None):
    """Gọi API thay cho phụ huynh đang đăng nhập, xử lý sẵn các lỗi chung."""
    ma, phien = can_dang_nhap(request)

    def goi():
        return goi_api(request, phuong_thuc, duong_dan, phien, json, nen,
                       params, them_header)

    tra_ve = goi()
    if tra_ve is None:
        raise MatKetNoi()

    # 403 CSRF_FAILED: lấy token mới rồi thử lại ĐÚNG MỘT lần; vẫn lỗi thì về đăng nhập
    if tra_ve.status_code == 403 and ma_loi(tra_ve) == "CSRF_FAILED":
        if lam_moi_phien(request, phien):
            tra_ve = goi()
            if tra_ve is None:
                raise MatKetNoi()
        if tra_ve.status_code == 403 and ma_loi(tra_ve) == "CSRF_FAILED":
            xoa_phien(ma)
            raise CanChuyenTrang("/login?ly_do=het_phien")

    # 401: phiên hết hạn hoặc không còn (riêng sai mật khẩu hiện tại thì để trang tự xử lý)
    if tra_ve.status_code == 401 and ma_loi(tra_ve) != "INVALID_CREDENTIALS":
        xoa_phien(ma)
        raise CanChuyenTrang("/login?ly_do=het_phien")

    # 403 PASSWORD_CHANGE_REQUIRED: phải đổi mật khẩu trước khi làm gì khác
    if tra_ve.status_code == 403 and ma_loi(tra_ve) == "PASSWORD_CHANGE_REQUIRED":
        phien["must_change_password"] = True
        raise CanChuyenTrang("/doi-mat-khau")

    return tra_ve


# ==== 3. Đăng nhập, đăng xuất ====

def trang_dang_nhap(request, thong_bao=None, email="", cho_giay=0):
    return templates.TemplateResponse(
        request, "login.html",
        {"thong_bao": thong_bao, "email": email, "cho_giay": cho_giay},
    )


def kiem_tra_server(request):
    """GET /health/ready (không cần đăng nhập). Trả về mã câu thông báo nếu server chưa sẵn sàng."""
    tra_ve = goi_api(request, "GET", "/health/ready")
    if tra_ve is None:
        return "mat_ket_noi"
    if tra_ve.status_code == 503:
        return "bao_tri"
    return None


@app.get("/login")
def xem_trang_dang_nhap(request: Request, ly_do: str = ""):
    ma, phien = lay_phien(request)
    if phien is not None:
        return RedirectResponse("/", status_code=303)
    # Mở trang đăng nhập thì hỏi server trước: đang bảo trì thì báo luôn, khỏi gõ mật khẩu vô ích
    tinh_trang = kiem_tra_server(request)
    return trang_dang_nhap(request, THONG_BAO.get(tinh_trang or ly_do))


@app.post("/login")
def nhan_form_dang_nhap(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
):
    email = email.strip()
    tra_ve = goi_api(request, "POST", "/auth/login",
                     json={"email": email, "password": password})

    if tra_ve is None:
        return trang_dang_nhap(request, "Không kết nối được máy chủ. Thử lại sau.", email)
    if tra_ve.status_code == 429:
        try:
            giay = int(tra_ve.headers.get("Retry-After", "30"))
        except ValueError:
            giay = 30
        return trang_dang_nhap(
            request, f"Có quá nhiều lần đăng nhập. Chờ {giay} giây rồi thử lại.", email, giay
        )
    if tra_ve.status_code != 200:
        # Một câu chung cho sai email, sai mật khẩu, tài khoản bị khóa (chống dò tài khoản).
        # Server khóa tài khoản 15 phút sau 5 lần sai liên tiếp, nhưng vẫn trả cùng lỗi.
        return trang_dang_nhap(
            request,
            "Email hoặc mật khẩu không đúng. Nếu bạn đã nhập sai nhiều lần, "
            "hãy chờ 15 phút rồi thử lại.",
            email,
        )

    du_lieu = tra_ve.json()
    cookie_cua_sang = tra_ve.cookies.get("ogk_session")
    if not cookie_cua_sang:
        return trang_dang_nhap(request, "Máy chủ không tạo được phiên. Báo nhóm server.", email)

    ma = secrets.token_urlsafe(32)
    cac_phien[ma] = {
        "ogk_session": cookie_cua_sang,
        "csrf": du_lieu["csrf_token"],
        "email": email,
        "role": du_lieu.get("role"),
        "must_change_password": du_lieu.get("must_change_password", False),
    }

    chuyen = RedirectResponse("/", status_code=303)
    chuyen.set_cookie(TEN_COOKIE, ma, httponly=True, samesite="lax",
                      secure=COOKIE_SECURE, path="/")
    return chuyen


@app.post("/logout")
def dang_xuat(request: Request):
    ma, phien = lay_phien(request)
    if phien is not None:
        try:
            # Báo server hủy phiên (đi qua hàm chung để được thử lại khi CSRF_FAILED)
            goi_api_dang_nhap(request, "POST", "/auth/logout")
        except (CanChuyenTrang, MatKetNoi):
            pass    # phiên bên server đã hết hoặc mất kết nối: vẫn đăng xuất phía Dashboard
        xoa_phien(ma)
    raise CanChuyenTrang("/login?ly_do=da_dang_xuat")


# ==== 4. Đổi mật khẩu ====

def trang_doi_mat_khau(request, phien, thong_bao=None):
    return templates.TemplateResponse(
        request, "doi_mat_khau.html",
        {"thong_bao": thong_bao, "bat_buoc": phien["must_change_password"]},
    )


@app.get("/doi-mat-khau")
def xem_doi_mat_khau(request: Request):
    ma, phien = can_dang_nhap(request)
    return trang_doi_mat_khau(request, phien)


@app.post("/doi-mat-khau")
def nhan_doi_mat_khau(
    request: Request,
    mat_khau_cu: str = Form(...),
    mat_khau_moi: str = Form(...),
    nhap_lai: str = Form(...),
):
    ma, phien = can_dang_nhap(request)

    # Kiểm tra trước ở Dashboard cho phụ huynh đỡ chờ; server vẫn kiểm tra lại
    if mat_khau_moi != nhap_lai:
        return trang_doi_mat_khau(request, phien, "Hai lần nhập mật khẩu mới không giống nhau.")
    if not 10 <= len(mat_khau_moi) <= 128:
        return trang_doi_mat_khau(request, phien, "Mật khẩu mới phải dài từ 10 đến 128 ký tự.")
    if mat_khau_moi == mat_khau_cu:
        return trang_doi_mat_khau(request, phien, "Mật khẩu mới phải khác mật khẩu hiện tại.")

    tra_ve = goi_api_dang_nhap(
        request, "POST", "/auth/password",
        json={"current_password": mat_khau_cu, "new_password": mat_khau_moi},
    )
    if tra_ve.status_code in (200, 204):
        # Tài liệu API: đổi xong gọi lại GET /auth/session để cập nhật must_change_password
        if not lam_moi_phien(request, phien):
            phien["must_change_password"] = False
        return RedirectResponse("/?ly_do=da_doi_mat_khau", status_code=303)

    code = ma_loi(tra_ve)
    if code == "INVALID_CREDENTIALS":
        thong_bao = "Mật khẩu hiện tại không đúng."
    elif code == "PASSWORD_UNCHANGED":
        thong_bao = "Mật khẩu mới phải khác mật khẩu hiện tại."
    else:
        thong_bao = f"Không đổi được mật khẩu ({code})."
    return trang_doi_mat_khau(request, phien, thong_bao)


# ==== 5. Trang chính ====

@app.get("/")
def trang_chu(request: Request, ly_do: str = ""):
    ma, phien = lay_phien(request)
    if phien is None:
        raise CanChuyenTrang("/login")
    if phien["must_change_password"]:
        raise CanChuyenTrang("/doi-mat-khau")
    if phien["role"] != "PARENT":
        # Dashboard chỉ dành cho phụ huynh; trang Admin (B10) là tùy chọn, chưa làm
        return templates.TemplateResponse(request, "khong_phai_phu_huynh.html", {})

    tra_ve = goi_api_dang_nhap(request, "GET", "/parents/me")
    if tra_ve.status_code != 200:
        return trang_loi(request, tra_ve)
    return templates.TemplateResponse(
        request, "trang_chinh.html",
        {"phu_huynh": tra_ve.json(), "thong_bao": THONG_BAO.get(ly_do)},
    )


# ==== 6. Tài khoản phụ huynh (B4) ====

def trang_tai_khoan(request, phu_huynh, thong_bao=None, loi_o=None, ten_dang_nhap=None):
    return templates.TemplateResponse(
        request, "tai_khoan.html",
        {"phu_huynh": phu_huynh, "thong_bao": thong_bao, "loi_o": loi_o or {},
         "ten_dang_nhap": ten_dang_nhap if ten_dang_nhap is not None
                          else phu_huynh.get("display_name", "")},
    )


@app.get("/tai-khoan")
def xem_tai_khoan(request: Request, ly_do: str = ""):
    can_phu_huynh(request)
    tra_ve = goi_api_dang_nhap(request, "GET", "/parents/me")
    if tra_ve.status_code != 200:
        return trang_loi(request, tra_ve)
    return trang_tai_khoan(request, tra_ve.json(), THONG_BAO.get(ly_do))


@app.post("/tai-khoan")
def doi_ten_hien_thi(request: Request, display_name: str = Form("")):
    can_phu_huynh(request)
    ten = display_name.strip()

    tra_ve = goi_api_dang_nhap(request, "GET", "/parents/me")
    if tra_ve.status_code != 200:
        return trang_loi(request, tra_ve)
    phu_huynh = tra_ve.json()

    if not 1 <= len(ten) <= 64:
        return trang_tai_khoan(request, phu_huynh, loi_o={"display_name": LOI_THEO_O["display_name"]},
                               ten_dang_nhap=ten)

    tra_ve = goi_api_dang_nhap(request, "PATCH", "/parents/me", json={"display_name": ten})
    if tra_ve.status_code == 200:
        return RedirectResponse("/tai-khoan?ly_do=da_luu", status_code=303)
    if tra_ve.status_code == 422:
        return trang_tai_khoan(request, phu_huynh, loi_o=loi_tung_o(tra_ve), ten_dang_nhap=ten)
    return trang_loi(request, tra_ve)


# ==== 7. Hồ sơ trẻ (B5) ====

@app.get("/con")
def danh_sach_con(request: Request, cursor: str = "", ly_do: str = ""):
    can_phu_huynh(request)
    # cursor do server tạo, Dashboard chỉ chuyển lại nguyên văn, không tự tạo
    params = {"cursor": cursor} if cursor else None
    tra_ve = goi_api_dang_nhap(request, "GET", "/children", params=params)
    if tra_ve.status_code != 200:
        return trang_loi(request, tra_ve)
    du_lieu = tra_ve.json()
    return templates.TemplateResponse(
        request, "con_danh_sach.html",
        {"cac_con": du_lieu.get("items", []), "next_cursor": du_lieu.get("next_cursor"),
         "dang_o_trang_sau": bool(cursor), "nhom_tuoi": NHOM_TUOI, "mui_gio": MUI_GIO,
         "thong_bao": THONG_BAO.get(ly_do)},
    )


def trang_them_con(request, khoa, gia_tri=None, thong_bao=None, loi_o=None, lan_dau=False):
    return templates.TemplateResponse(
        request, "con_them.html",
        {"khoa": khoa, "gia_tri": gia_tri or {"time_zone": MUI_GIO_MAC_DINH},
         "thong_bao": thong_bao, "loi_o": loi_o or {}, "nhom_tuoi": NHOM_TUOI,
         "mui_gio": MUI_GIO, "lan_dau": lan_dau},
    )


@app.get("/con/them")
def form_them_con(request: Request):
    can_phu_huynh(request)
    # Mỗi lần mở form = một lần "bấm Tạo" mới = một Idempotency-Key mới
    return trang_them_con(request, khoa=str(uuid.uuid4()), lan_dau=True)


@app.post("/con/them")
def them_con(
    request: Request,
    display_name: str = Form(""),
    age_band: str = Form(""),
    time_zone: str = Form(""),
    idempotency_key: str = Form(""),
):
    can_phu_huynh(request)
    # Hồ sơ chỉ có đúng 3 trường này; gửi thêm trường khác server trả 422
    gia_tri = {"display_name": display_name.strip(), "age_band": age_band,
               "time_zone": time_zone.strip()}

    try:
        khoa = str(uuid.UUID(idempotency_key))
    except ValueError:
        khoa = str(uuid.uuid4())

    # Kiểm tra trước ở Dashboard; server vẫn kiểm tra lại (lỗi 422)
    loi_o = {}
    if not 1 <= len(gia_tri["display_name"]) <= 64:
        loi_o["display_name"] = LOI_THEO_O["display_name"]
    if gia_tri["age_band"] not in NHOM_TUOI:
        loi_o["age_band"] = LOI_THEO_O["age_band"]
    if gia_tri["time_zone"] not in MUI_GIO:
        loi_o["time_zone"] = LOI_THEO_O["time_zone"]
    if loi_o:
        return trang_them_con(request, khoa, gia_tri, loi_o=loi_o)

    try:
        tra_ve = goi_api_dang_nhap(request, "POST", "/children", json=gia_tri,
                                   them_header={"Idempotency-Key": khoa})
    except MatKetNoi:
        # Không biết server đã tạo hay chưa. Giữ NGUYÊN khóa: gửi lại sẽ không tạo trùng.
        return trang_them_con(
            request, khoa, gia_tri,
            thong_bao="Mất kết nối, chưa rõ hồ sơ đã được tạo chưa. Bấm \"Tạo hồ sơ\" "
                      "lần nữa: hệ thống sẽ không tạo trùng.",
        )

    # 201 = vừa tạo; 200 = gửi lại cùng khóa, server trả hồ sơ đã tạo (Idempotent-Replayed)
    if tra_ve.status_code in (200, 201):
        return RedirectResponse("/con?ly_do=da_them_con", status_code=303)
    code = ma_loi(tra_ve)
    if code == "IDEMPOTENCY_KEY_REUSED":
        # Cùng khóa mà nội dung đã sửa: coi như lần tạo mới, cấp khóa mới
        return trang_them_con(request, str(uuid.uuid4()), gia_tri,
                              thong_bao="Nội dung đã thay đổi. Bấm \"Tạo hồ sơ\" lần nữa để tạo.")
    if tra_ve.status_code == 422:
        loi_o = loi_tung_o(tra_ve)
        if loi_o:
            return trang_them_con(request, khoa, gia_tri, loi_o=loi_o)
    return trang_them_con(request, str(uuid.uuid4()), gia_tri,
                          thong_bao=f"Không tạo được hồ sơ ({code}).")


# ---- Sửa hồ sơ trẻ (B5b): optimistic locking bằng version ----

def ma_hop_le(chuoi):
    """child_id phải là UUID trước khi ghép vào đường dẫn API."""
    try:
        return str(uuid.UUID(chuoi))
    except ValueError:
        return None


def trang_sua_con(request, con, gia_tri=None, thong_bao=None, loi_o=None):
    # gia_tri: điều phụ huynh đang nhập; mặc định lấy từ hồ sơ trên server
    gia_tri = gia_tri or {k: con.get(k) for k in ("display_name", "age_band", "time_zone")}
    return templates.TemplateResponse(
        request, "con_sua.html",
        {"con": con, "gia_tri": gia_tri, "thong_bao": thong_bao, "loi_o": loi_o or {},
         "nhom_tuoi": NHOM_TUOI, "mui_gio": MUI_GIO},
    )


def lay_con(request, child_id):
    """GET /children/{id}. Trả về dict hồ sơ; không có thì chuyển về danh sách."""
    tra_ve = goi_api_dang_nhap(request, "GET", f"/children/{child_id}")
    if tra_ve.status_code == 404:
        # Hồ sơ không có hoặc của hộ khác: server trả 404 như nhau (không lộ là có tồn tại)
        raise CanChuyenTrang("/con?ly_do=khong_thay_con")
    if tra_ve.status_code != 200:
        return None, tra_ve
    return tra_ve.json(), tra_ve


@app.get("/con/{child_id}/sua")
def form_sua_con(request: Request, child_id: str):
    can_phu_huynh(request)
    child_id = ma_hop_le(child_id)
    if child_id is None:
        raise CanChuyenTrang("/con?ly_do=khong_thay_con")
    con, tra_ve = lay_con(request, child_id)
    if con is None:
        return trang_loi(request, tra_ve)
    return trang_sua_con(request, con)


@app.post("/con/{child_id}/sua")
def sua_con(
    request: Request,
    child_id: str,
    display_name: str = Form(""),
    age_band: str = Form(""),
    time_zone: str = Form(""),
    version: int = Form(0),
):
    can_phu_huynh(request)
    child_id = ma_hop_le(child_id)
    if child_id is None:
        raise CanChuyenTrang("/con?ly_do=khong_thay_con")
    gia_tri = {"display_name": display_name.strip(), "age_band": age_band,
               "time_zone": time_zone}

    loi_o = {}
    if not 1 <= len(gia_tri["display_name"]) <= 64:
        loi_o["display_name"] = LOI_THEO_O["display_name"]
    if gia_tri["age_band"] not in NHOM_TUOI:
        loi_o["age_band"] = LOI_THEO_O["age_band"]
    if not gia_tri["time_zone"]:   # hồ sơ cũ có thể có múi giờ ngoài danh sách: để server kiểm tra
        loi_o["time_zone"] = LOI_THEO_O["time_zone"]
    if loi_o:
        # Giữ version phụ huynh đang sửa (chưa gửi gì lên server)
        con = {"id": child_id, "version": version, **gia_tri}
        return trang_sua_con(request, con, gia_tri, loi_o=loi_o)

    # Gửi kèm version đang hiển thị: server chỉ lưu nếu hồ sơ chưa bị ai sửa từ lúc đó
    tra_ve = goi_api_dang_nhap(request, "PATCH", f"/children/{child_id}",
                               json={**gia_tri, "version": version})

    if tra_ve.status_code == 200:
        return RedirectResponse("/con?ly_do=da_sua_con", status_code=303)
    if tra_ve.status_code == 404:
        raise CanChuyenTrang("/con?ly_do=khong_thay_con")
    if tra_ve.status_code == 409 and ma_loi(tra_ve) == "VERSION_CONFLICT":
        # Có người sửa trước: KHÔNG ghi đè. Tải lại bản mới nhất để phụ huynh xem rồi sửa lại.
        con, tra_ve_moi = lay_con(request, child_id)
        if con is None:
            return trang_loi(request, tra_ve_moi)
        return trang_sua_con(
            request, con,
            thong_bao="Hồ sơ vừa được thay đổi ở nơi khác. Đây là bản mới nhất, "
                      "bạn kiểm tra lại rồi lưu lần nữa.",
        )
    if tra_ve.status_code == 422:
        loi_o = loi_tung_o(tra_ve)
        if loi_o:
            con = {"id": child_id, "version": version, **gia_tri}
            return trang_sua_con(request, con, gia_tri, loi_o=loi_o)
    return trang_loi(request, tra_ve)


# ---- Mã ghép thiết bị (B6): đề mục 2.3, Nghị định 13/2023 ----

# Phiên bản văn bản đồng ý (nội dung nằm trong templates/ma_ghep.html).
# Đổi nội dung văn bản thì PHẢI đổi phiên bản và báo nhóm server (server chỉ nhận phiên bản hiện hành).
PHIEN_BAN_DONG_Y = "v1"


def so_giay_con_lai(expires_at):
    """Python tính số giây còn lại từ expires_at (giờ UTC) và giờ của server.
    Không dùng đồng hồ máy phụ huynh, nên máy đó chỉnh giờ sai thì vẫn đếm đúng."""
    try:
        het_han = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return 0
    return max(0, int((het_han - datetime.now(timezone.utc)).total_seconds()))


def trang_ma_ghep(request, con, thong_bao=None):
    return templates.TemplateResponse(
        request, "ma_ghep.html", {"con": con, "thong_bao": thong_bao}
    )


@app.get("/con/{child_id}/ma-ghep")
def form_ma_ghep(request: Request, child_id: str):
    can_phu_huynh(request)
    child_id = ma_hop_le(child_id)
    if child_id is None:
        raise CanChuyenTrang("/con?ly_do=khong_thay_con")
    con, tra_ve = lay_con(request, child_id)
    if con is None:
        return trang_loi(request, tra_ve)
    return trang_ma_ghep(request, con)


@app.post("/con/{child_id}/ma-ghep")
def tao_ma_ghep(request: Request, child_id: str, dong_y: str = Form("")):
    ma, phien = can_phu_huynh(request)
    child_id = ma_hop_le(child_id)
    if child_id is None:
        raise CanChuyenTrang("/con?ly_do=khong_thay_con")

    if dong_y != "co":
        # Trình duyệt đã chặn (ô tick có required), đây là kiểm tra lại ở server
        con, tra_ve = lay_con(request, child_id)
        if con is None:
            return trang_loi(request, tra_ve)
        return trang_ma_ghep(request, con, "Bạn cần tick xác nhận đồng ý trước khi tạo mã.")

    tra_ve = goi_api_dang_nhap(
        request, "POST", f"/children/{child_id}/enrollment-codes",
        json={"consent_acknowledged": True, "consent_text_version": PHIEN_BAN_DONG_Y},
    )

    if tra_ve.status_code == 201:
        # Cất mã vào phiên rồi chuyển trang (POST -> chuyển -> GET).
        # Nhờ vậy bấm F5 không gửi lại form, không tạo thêm mã thứ hai.
        phien["ma_ghep_moi"] = tra_ve.json()
        return RedirectResponse(f"/con/{child_id}/ma-ghep/da-tao", status_code=303)
    if tra_ve.status_code == 404:
        raise CanChuyenTrang("/con?ly_do=khong_thay_con")

    code = ma_loi(tra_ve)
    if code == "ENROLLMENT_CODE_LIMIT_REACHED":
        thong_bao = ("Bạn đang có 3 mã chưa dùng. Hãy dùng mã cũ "
                     "hoặc chờ mã hết hạn (10 phút) rồi tạo mã mới.")
    else:
        thong_bao = f"Không tạo được mã ({code})."
    con, tra_ve_con = lay_con(request, child_id)
    if con is None:
        return trang_loi(request, tra_ve_con)
    return trang_ma_ghep(request, con, thong_bao)


@app.get("/con/{child_id}/ma-ghep/da-tao")
def xem_ma_vua_tao(request: Request, child_id: str):
    ma, phien = can_phu_huynh(request)
    # pop: lấy ra rồi xóa luôn, nên mã chỉ hiện đúng một lần
    ma_ghep = phien.pop("ma_ghep_moi", None)
    if ma_ghep is None or ma_ghep.get("child_id") != ma_hop_le(child_id):
        raise CanChuyenTrang("/con?ly_do=ma_da_hien")
    return templates.TemplateResponse(
        request, "ma_ghep_da_tao.html",
        {"ma_ghep": ma_ghep, "con_lai_giay": so_giay_con_lai(ma_ghep.get("expires_at"))},
    )


# ---- Quản lý thiết bị (B7) ----

GIO_VN = timezone(timedelta(hours=7))    # Việt Nam không đổi giờ mùa hè nên dùng độ lệch cố định

TRANG_THAI_TB = {
    "ACTIVE": "Đang hoạt động",
    "REVOKED": "Đã thu hồi",
    "REMOVED": "Đã gỡ",
}


def doc_gio(chuoi_iso):
    """'2026-12-06T07:02:00.000Z' -> datetime có múi giờ; lỗi hoặc null -> None."""
    try:
        return datetime.fromisoformat(chuoi_iso.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None


def cach_day(chuoi_iso):
    """Thời điểm -> 'vừa xong', '5 phút trước', '2 giờ trước', '3 ngày trước'."""
    t = doc_gio(chuoi_iso)
    if t is None:
        return None
    giay = int((datetime.now(timezone.utc) - t).total_seconds())
    if giay < 60:
        return "vừa xong"
    if giay < 3600:
        return f"{giay // 60} phút trước"
    if giay < 86400:
        return f"{giay // 3600} giờ trước"
    return f"{giay // 86400} ngày trước"


def ngay_vn(chuoi_iso):
    t = doc_gio(chuoi_iso)
    return t.astimezone(GIO_VN).strftime("%d/%m/%Y") if t else None


def so_phut(giay):
    """Số giây (có thể null) -> '1 giờ 5 phút' / '45 phút'; null -> None."""
    if giay is None:
        return None
    gio, phut = divmod(int(giay) // 60, 60)
    return f"{gio} giờ {phut} phút" if gio else f"{phut} phút"


templates.env.globals.update(cach_day=cach_day, ngay_vn=ngay_vn, so_phut=so_phut,
                             TRANG_THAI_TB=TRANG_THAI_TB)


def du_lieu_ds_thiet_bi(request, child_id, da_go, nen=False):
    """Gọi GET /children/{id}/devices; trả dict để vẽ phần danh sách."""
    params = {"status": "REMOVED"} if da_go else None
    tra_ve = goi_api_dang_nhap(request, "GET", f"/children/{child_id}/devices",
                               params=params, nen=nen)
    if tra_ve.status_code == 404:
        raise CanChuyenTrang("/con?ly_do=khong_thay_con")
    if tra_ve.status_code != 200:
        return None, tra_ve
    cac_thiet_bi = tra_ve.json()
    # Lệnh khẩn gần nhất của mỗi máy đang hoạt động (để biết máy đã làm theo chưa)
    lenh_cuoi = {}
    for tb in cac_thiet_bi:
        if tb.get("status") == "ACTIVE":
            tl = goi_api_dang_nhap(request, "GET", f"/devices/{tb['id']}/commands",
                                   params={"limit": 1}, nen=nen)
            if tl.status_code == 200 and tl.json().get("items"):
                lenh_cuoi[tb["id"]] = tl.json()["items"][0]
    return {"child_id": child_id, "da_go": da_go, "cac_thiet_bi": cac_thiet_bi,
            "lenh_cuoi": lenh_cuoi,
            # Mỗi nút lệnh của mỗi máy một Idempotency-Key riêng cho lần hiện trang này
            "khoa_lenh": {tb["id"]: {loai: str(uuid.uuid4()) for loai in ("LOCK", "UNLOCK", "GRANT_EXTRA_TIME")}
                          for tb in cac_thiet_bi if tb.get("status") == "ACTIVE"},
            "luc_cap_nhat": datetime.now(GIO_VN).strftime("%H:%M:%S")}, tra_ve


@app.get("/con/{child_id}/thiet-bi")
def trang_thiet_bi(request: Request, child_id: str, da_go: int = 0, ly_do: str = ""):
    can_phu_huynh(request)
    child_id = ma_hop_le(child_id)
    if child_id is None:
        raise CanChuyenTrang("/con?ly_do=khong_thay_con")
    con, tra_ve = lay_con(request, child_id)
    if con is None:
        return trang_loi(request, tra_ve)
    ds, tra_ve = du_lieu_ds_thiet_bi(request, child_id, bool(da_go))
    if ds is None:
        return trang_loi(request, tra_ve)
    return templates.TemplateResponse(
        request, "thiet_bi.html", {"con": con, "thong_bao": THONG_BAO.get(ly_do), **ds}
    )


@app.get("/con/{child_id}/thiet-bi/danh-sach")
def phan_ds_thiet_bi(request: Request, child_id: str, da_go: int = 0):
    """Chỉ trả PHẦN danh sách (không có khung trang). HTMX gọi mỗi 60 giây để thay vào trang.
    Đây là request tự động nên gửi lên server kèm X-OGK-Background: 1 (không gia hạn phiên)."""
    can_phu_huynh(request)
    child_id = ma_hop_le(child_id)
    if child_id is None:
        raise CanChuyenTrang("/con?ly_do=khong_thay_con")
    ds, tra_ve = du_lieu_ds_thiet_bi(request, child_id, bool(da_go), nen=True)
    if ds is None:
        return Response(status_code=204)    # lỗi tạm thời: giữ danh sách cũ, lần sau thử lại
    return templates.TemplateResponse(request, "ds_thiet_bi.html", ds)


def lay_thiet_bi(request, device_id):
    device_id = ma_hop_le(device_id)
    if device_id is None:
        raise CanChuyenTrang("/con?ly_do=khong_thay_tb")
    tra_ve = goi_api_dang_nhap(request, "GET", f"/devices/{device_id}")
    if tra_ve.status_code == 404:
        raise CanChuyenTrang("/con?ly_do=khong_thay_tb")
    if tra_ve.status_code != 200:
        return None, tra_ve
    return tra_ve.json(), tra_ve


def ve_ds_thiet_bi(tb, ly_do):
    return RedirectResponse(f"/con/{tb['child_id']}/thiet-bi?ly_do={ly_do}", status_code=303)


def trang_doi_ten_tb(request, tb, ten=None, thong_bao=None, loi_o=None):
    return templates.TemplateResponse(
        request, "thiet_bi_doi_ten.html",
        {"tb": tb, "ten": tb["name"] if ten is None else ten,
         "thong_bao": thong_bao, "loi_o": loi_o or {}},
    )


@app.get("/thiet-bi/{device_id}/doi-ten")
def form_doi_ten_tb(request: Request, device_id: str):
    can_phu_huynh(request)
    tb, tra_ve = lay_thiet_bi(request, device_id)
    if tb is None:
        return trang_loi(request, tra_ve)
    if tb["status"] == "REMOVED":
        return ve_ds_thiet_bi(tb, "tb_da_doi")
    return trang_doi_ten_tb(request, tb)


@app.post("/thiet-bi/{device_id}/doi-ten")
def doi_ten_tb(request: Request, device_id: str, name: str = Form(""), version: int = Form(0)):
    can_phu_huynh(request)
    tb, tra_ve = lay_thiet_bi(request, device_id)
    if tb is None:
        return trang_loi(request, tra_ve)
    ten = name.strip()
    if not 1 <= len(ten) <= 64:
        tb["version"] = version
        return trang_doi_ten_tb(request, tb, ten, loi_o={"name": "Tên phải dài 1–64 ký tự."})

    tra_ve = goi_api_dang_nhap(request, "PATCH", f"/devices/{tb['id']}",
                               json={"name": ten, "version": version})
    if tra_ve.status_code == 200:
        return ve_ds_thiet_bi(tb, "da_doi_ten_tb")
    if tra_ve.status_code == 409 and ma_loi(tra_ve) == "VERSION_CONFLICT":
        # Giống hồ sơ trẻ: không ghi đè, hiện bản mới nhất (tb vừa lấy ở trên) để sửa lại
        return trang_doi_ten_tb(request, tb, thong_bao=(
            "Thiết bị vừa được thay đổi ở nơi khác. Đây là tên mới nhất, "
            "bạn kiểm tra lại rồi lưu lần nữa."))
    if tra_ve.status_code == 409:
        return ve_ds_thiet_bi(tb, "tb_da_doi")      # thiết bị đã bị gỡ
    if tra_ve.status_code == 422:
        tb["version"] = version
        return trang_doi_ten_tb(request, tb, ten, loi_o={"name": "Tên phải dài 1–64 ký tự."})
    return trang_loi(request, tra_ve)


# ---- Lệnh khẩn (B9d, F4): khóa ngay, mở khóa, cộng 15 phút ----

TEN_LENH = {"LOCK": "Khóa ngay", "UNLOCK": "Mở khóa", "GRANT_EXTRA_TIME": "Cộng 15 phút"}
TRANG_THAI_LENH_KHAN = {
    "PENDING": "Đang gửi tới máy", "DELIVERED": "Máy đã nhận", "ACKNOWLEDGED": "Máy đang xử lý",
    "EXECUTED": "Máy đã làm xong", "FAILED": "Máy không làm được",
    "EXPIRED": "Hết hạn, máy chưa nhận", "SUPERSEDED": "Bị thay bằng lệnh mới hơn",
}
templates.env.globals.update(TEN_LENH=TEN_LENH, TRANG_THAI_LENH_KHAN=TRANG_THAI_LENH_KHAN)


@app.post("/thiet-bi/{device_id}/lenh")
def gui_lenh_khan(request: Request, device_id: str, loai: str = Form(""),
                  idempotency_key: str = Form("")):
    can_phu_huynh(request)
    tb, tra_ve = lay_thiet_bi(request, device_id)
    if tb is None:
        return trang_loi(request, tra_ve)
    if loai not in TEN_LENH:
        return ve_ds_thiet_bi(tb, "tb_da_doi")
    try:
        khoa = str(uuid.UUID(idempotency_key))
    except ValueError:
        khoa = str(uuid.uuid4())
    # Idempotency-Key: mạng chập chờn mà bấm lại thì server không tạo lệnh thứ hai
    tra_ve = goi_api_dang_nhap(request, "POST", f"/devices/{tb['id']}/commands",
                               json={"type": loai}, them_header={"Idempotency-Key": khoa})
    if tra_ve.status_code in (200, 201):
        return ve_ds_thiet_bi(tb, f"da_gui_{loai}")
    if tra_ve.status_code in (404, 409):
        return ve_ds_thiet_bi(tb, "lenh_khong_gui_duoc")
    return trang_loi(request, tra_ve)


# Hai việc dễ nhầm, nên trang xác nhận giải thích rõ khác nhau (theo tài liệu API của server)
VIEC_THIET_BI = {
    "thu-hoi": {
        "tieu_de": "Thu hồi thiết bị",
        "giai_thich": [
            "Chặn thiết bị này ngay lập tức. Máy của con sẽ tự xóa dữ liệu đang lưu trên máy.",
            "Thiết bị vẫn nằm trong danh sách với trạng thái \"Đã thu hồi\".",
            "Không mở lại được. Muốn dùng lại máy này thì tạo mã ghép mới.",
        ],
        "nut": "Thu hồi",
        "cho_phep": {"ACTIVE"},
    },
    "go": {
        "tieu_de": "Gỡ thiết bị",
        "giai_thich": [
            "Làm mọi việc của thu hồi, đồng thời rút lại sự đồng ý của bạn cho thiết bị này.",
            "Thiết bị bị ẩn khỏi danh sách, và bị xóa hẳn khỏi hệ thống sau 90 ngày.",
            "Không hoàn tác được. Muốn dùng lại máy này thì tạo mã ghép mới.",
        ],
        "nut": "Gỡ thiết bị",
        "cho_phep": {"ACTIVE", "REVOKED"},
    },
}


@app.get("/thiet-bi/{device_id}/{viec}")
def xac_nhan_viec_tb(request: Request, device_id: str, viec: str):
    if viec not in VIEC_THIET_BI:
        raise CanChuyenTrang("/con")
    can_phu_huynh(request)
    tb, tra_ve = lay_thiet_bi(request, device_id)
    if tb is None:
        return trang_loi(request, tra_ve)
    if tb["status"] not in VIEC_THIET_BI[viec]["cho_phep"]:
        return ve_ds_thiet_bi(tb, "tb_da_doi")
    return templates.TemplateResponse(
        request, "thiet_bi_xac_nhan.html", {"tb": tb, "viec": viec, **VIEC_THIET_BI[viec]}
    )


@app.post("/thiet-bi/{device_id}/{viec}")
def lam_viec_tb(request: Request, device_id: str, viec: str):
    if viec not in VIEC_THIET_BI:
        raise CanChuyenTrang("/con")
    can_phu_huynh(request)
    tb, tra_ve = lay_thiet_bi(request, device_id)
    if tb is None:
        return trang_loi(request, tra_ve)

    if viec == "thu-hoi":
        tra_ve = goi_api_dang_nhap(request, "POST", f"/devices/{tb['id']}/revoke")
        xong, ly_do = tra_ve.status_code == 200, "da_thu_hoi"
    else:
        tra_ve = goi_api_dang_nhap(request, "DELETE", f"/devices/{tb['id']}")
        xong, ly_do = tra_ve.status_code == 204, "da_go"

    if xong:
        return ve_ds_thiet_bi(tb, ly_do)
    if tra_ve.status_code in (404, 409):
        # Không còn ở trạng thái làm được (vd: đã thu hồi / đã gỡ ở tab khác)
        return ve_ds_thiet_bi(tb, "tb_da_doi")
    return trang_loi(request, tra_ve)


# ---- Giờ dùng máy (B9a, F1): hạn mức mỗi ngày + lịch tuần 7 × 48 ô ----

THU = ["Thứ 2", "Thứ 3", "Thứ 4", "Thứ 5", "Thứ 6", "Thứ 7", "CN"]   # server tính từ thứ Hai
GIO_O = [f"{i // 2:02d}:{(i % 2) * 30:02d}" for i in range(48)]          # nhãn 48 ô: 00:00 … 23:30

LOI_CHINH_SACH = {
    "content.weekday_quota_min": "Hạn mức ngày thường phải từ 0 đến 1440 phút.",
    "content.weekend_quota_min": "Hạn mức cuối tuần phải từ 0 đến 1440 phút.",
    "content.schedule_slots": "Lịch tuần không hợp lệ.",
}


def lay_chinh_sach(request, child_id):
    tra_ve = goi_api_dang_nhap(request, "GET", f"/children/{child_id}/policy")
    if tra_ve.status_code == 404:
        raise CanChuyenTrang("/con?ly_do=khong_thay_con")
    if tra_ve.status_code != 200:
        return None, tra_ve
    return tra_ve.json(), tra_ve


def trang_gio_dung_may(request, con, chinh_sach, nhap=None, thong_bao=None, loi_o=None):
    """nhap: giá trị phụ huynh vừa nhập (khi trả lại form vì lỗi); không có thì lấy từ server."""
    nd = chinh_sach["content"]
    nhap = nhap or {"weekday": nd["weekday_quota_min"], "weekend": nd["weekend_quota_min"],
                    "lich": nd["schedule_slots"]}
    return templates.TemplateResponse(
        request, "gio_dung_may.html",
        {"con": con, "version": chinh_sach["version"], "luc_luu": chinh_sach.get("created_at"),
         "nhap": nhap, "thu": THU, "gio_o": GIO_O, "thong_bao": thong_bao, "loi_o": loi_o or {},
         "mui_gio": MUI_GIO},
    )


@app.get("/con/{child_id}/gio-dung-may")
def xem_gio_dung_may(request: Request, child_id: str, ly_do: str = ""):
    can_phu_huynh(request)
    child_id = ma_hop_le(child_id)
    if child_id is None:
        raise CanChuyenTrang("/con?ly_do=khong_thay_con")
    con, tra_ve = lay_con(request, child_id)
    if con is None:
        return trang_loi(request, tra_ve)
    chinh_sach, tra_ve = lay_chinh_sach(request, child_id)
    if chinh_sach is None:
        return trang_loi(request, tra_ve)
    return trang_gio_dung_may(request, con, chinh_sach, thong_bao=THONG_BAO.get(ly_do))


def doc_so_phut(chuoi):
    try:
        so = int(chuoi)
    except ValueError:
        return None
    return so if 0 <= so <= 1440 else None


@app.post("/con/{child_id}/gio-dung-may")
def luu_gio_dung_may(
    request: Request,
    child_id: str,
    version: int = Form(0),
    weekday: str = Form(""),
    weekend: str = Form(""),
    o: list[int] = Form([]),        # chỉ số các ô được tick (0–335); ô không tick thì trình duyệt không gửi
):
    can_phu_huynh(request)
    child_id = ma_hop_le(child_id)
    if child_id is None:
        raise CanChuyenTrang("/con?ly_do=khong_thay_con")
    con, tra_ve = lay_con(request, child_id)
    if con is None:
        return trang_loi(request, tra_ve)
    chinh_sach, tra_ve = lay_chinh_sach(request, child_id)
    if chinh_sach is None:
        return trang_loi(request, tra_ve)

    # Ghép 336 ô thành chuỗi 0/1 đúng như server cần
    duoc_dung = {i for i in o if 0 <= i < 336}
    lich = "".join("1" if i in duoc_dung else "0" for i in range(336))
    nhap = {"weekday": weekday, "weekend": weekend, "lich": lich}

    ngay_thuong, cuoi_tuan = doc_so_phut(weekday), doc_so_phut(weekend)
    loi_o = {}
    if ngay_thuong is None:
        loi_o["weekday"] = LOI_CHINH_SACH["content.weekday_quota_min"]
    if cuoi_tuan is None:
        loi_o["weekend"] = LOI_CHINH_SACH["content.weekend_quota_min"]
    if loi_o:
        chinh_sach["version"] = version
        return trang_gio_dung_may(request, con, chinh_sach, nhap, loi_o=loi_o)

    # Chỉ thay 3 trường của trang này; luật ứng dụng, tên miền, nhóm nội dung, SafeSearch giữ nguyên
    noi_dung = {**chinh_sach["content"], "weekday_quota_min": ngay_thuong,
                "weekend_quota_min": cuoi_tuan, "schedule_slots": lich}
    tra_ve = goi_api_dang_nhap(request, "POST", f"/children/{child_id}/policy/versions",
                               json={"expected_version": version, "content": noi_dung})

    if tra_ve.status_code == 201:
        return RedirectResponse(f"/con/{child_id}/gio-dung-may?ly_do=da_luu_gio", status_code=303)
    if tra_ve.status_code == 409 and ma_loi(tra_ve) == "VERSION_CONFLICT":
        # chinh_sach vừa lấy ở trên là bản mới nhất: hiện bản đó, không ghi đè
        return trang_gio_dung_may(request, con, chinh_sach, thong_bao=(
            "Giờ dùng máy vừa được thay đổi ở nơi khác. Đây là bản mới nhất, "
            "bạn kiểm tra lại rồi lưu lần nữa."))
    if tra_ve.status_code == 422:
        loi_o = {}
        try:
            for muc in tra_ve.json()["error"].get("details") or []:
                truong = muc.get("field", "")
                if truong == "content.weekday_quota_min":
                    loi_o["weekday"] = LOI_CHINH_SACH[truong]
                elif truong == "content.weekend_quota_min":
                    loi_o["weekend"] = LOI_CHINH_SACH[truong]
                elif truong == "content.schedule_slots":
                    loi_o["lich"] = LOI_CHINH_SACH[truong]
        except (ValueError, KeyError, TypeError, AttributeError):
            pass
        if loi_o:
            chinh_sach["version"] = version
            return trang_gio_dung_may(request, con, chinh_sach, nhap, loi_o=loi_o)
    return trang_loi(request, tra_ve)


# ---- Luật chặn (B9b, F2): nhóm nội dung, SafeSearch, luật ứng dụng, luật tên miền ----

NHOM_NOI_DUNG = {
    "EDUCATION": "Học tập",
    "ENTERTAINMENT": "Giải trí",
    "SOCIAL_NETWORKING": "Mạng xã hội",
    "GAMING": "Trò chơi",
    "AGE_INAPPROPRIATE": "Không phù hợp lứa tuổi",
    "UNCLASSIFIED": "Chưa phân loại",
}
MAU_EXE = re.compile(r"^[a-z0-9 ._()-]{1,124}\.exe$")
MAU_SHA256 = re.compile(r"^[0-9a-f]{64}$")
MAU_TEN_MIEN = re.compile(r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}$")

# Lỗi 422 của luật: đọc details[].issue (không dùng message)
LOI_LUAT = {
    "EXEMPTION_CONFLICT": "Không thể chặn trang này: đây là trang luôn được phép (xem danh sách cuối trang).",
    "DUPLICATE": "Đã có luật cho mục này rồi. Xóa luật cũ trước nếu muốn đổi.",
    "INVALID_EXE_NAME": "Tên ứng dụng phải là tên file kết thúc bằng .exe, ví dụ: game.exe.",
    "INVALID_SHA256": "Mã SHA-256 phải gồm đúng 64 ký tự 0-9 và a-f.",
    "INVALID_HOSTNAME": "Tên miền không hợp lệ, ví dụ đúng: youtube.com.",
    "UNSUPPORTED_CHARACTER": "Lý do có ký tự không dùng được (ví dụ biểu tượng cảm xúc).",
    "LENGTH": "Lý do phải dài 1–200 ký tự.",
}


def chuan_hoa_exe(chuoi):
    """'C:\\Games\\Game.EXE' -> 'game.exe' (server không tự sửa, nên mình gửi đúng dạng)."""
    return re.split(r"[\\/]", chuoi.strip())[-1].lower()


def chuan_hoa_ten_mien(chuoi):
    """'https://WWW.YouTube.com/watch?v=1' -> 'www.youtube.com'; tên miền tiếng Việt -> punycode."""
    ten = chuoi.strip().lower()
    ten = re.sub(r"^[a-z]+://", "", ten)          # bỏ http://, https://
    ten = re.split(r"[/?#:]", ten)[0].rstrip(".")  # bỏ đường dẫn, cổng, dấu chấm cuối
    try:
        ten = ten.encode("idna").decode("ascii")   # vd: 'tiếngviệt.vn' -> 'xn--...'
    except UnicodeError:
        pass
    return ten


def hien_ten_mien(ten):
    """Hiện lại tên miền tiếng Việt cho dễ đọc: 'xn--...' -> 'tiếngviệt.vn'."""
    try:
        return ten.encode("ascii").decode("idna")
    except (UnicodeError, AttributeError):
        return ten


templates.env.globals["hien_ten_mien"] = hien_ten_mien


def kiem_tra_ly_do(ly_do):
    if not 1 <= len(ly_do) <= 200:
        return LOI_LUAT["LENGTH"]
    if any(ord(c) > 0xFFFF for c in ly_do):
        return LOI_LUAT["UNSUPPORTED_CHARACTER"]
    return None


def trang_luat_chan(request, con, chinh_sach, thong_bao=None, loi=None, canh_bao=None,
                    ten_mien_san=""):
    """loi: {"nhom" | "ung_dung" | "ten_mien": câu lỗi} hiện ngay dưới phần tương ứng."""
    return templates.TemplateResponse(
        request, "luat_chan.html",
        {"con": con, "version": chinh_sach["version"], "nd": chinh_sach["content"],
         "mien_chan": chinh_sach.get("exemptions") or [], "nhom_noi_dung": NHOM_NOI_DUNG,
         "thong_bao": thong_bao, "loi": loi or {}, "canh_bao": canh_bao or [],
         "ten_mien_san": ten_mien_san},
    )


def mo_luat_chan(request, child_id):
    """Lấy hồ sơ + chính sách hiện hành. Trả về (con, chinh_sach, trang_loi_hoac_None)."""
    can_phu_huynh(request)
    child_id = ma_hop_le(child_id)
    if child_id is None:
        raise CanChuyenTrang("/con?ly_do=khong_thay_con")
    con, tra_ve = lay_con(request, child_id)
    if con is None:
        return None, None, trang_loi(request, tra_ve)
    chinh_sach, tra_ve = lay_chinh_sach(request, child_id)
    if chinh_sach is None:
        return None, None, trang_loi(request, tra_ve)
    return con, chinh_sach, None


@app.get("/con/{child_id}/luat-chan")
def xem_luat_chan(request: Request, child_id: str, ly_do: str = "", ten_mien: str = ""):
    con, chinh_sach, loi_trang = mo_luat_chan(request, child_id)
    if loi_trang:
        return loi_trang
    ma, phien = lay_phien(request)
    canh_bao = phien.pop("canh_bao_luat", []) if phien else []   # cảnh báo chỉ hiện một lần
    # Đến từ yêu cầu "chặn nhầm": điền sẵn tên miền vào ô "Thêm luật trang web" (Jinja tự escape)
    ten_mien_san = chuan_hoa_ten_mien(ten_mien)[:253] if ten_mien else ""
    return trang_luat_chan(request, con, chinh_sach, THONG_BAO.get(ly_do), canh_bao=canh_bao,
                           ten_mien_san=ten_mien_san)


def luu_luat(request, con, chinh_sach, version, noi_dung, phan):
    """Lưu phiên bản mới của chính sách rồi trả trang phù hợp. phan: phần nào gây lỗi để hiện đúng chỗ."""
    tra_ve = goi_api_dang_nhap(request, "POST", f"/children/{con['id']}/policy/versions",
                               json={"expected_version": version, "content": noi_dung})
    if tra_ve.status_code == 201:
        # Luật chặn rộng bao trùm trang miễn chặn: server vẫn lưu nhưng cảnh báo
        ma, phien = lay_phien(request)
        nhan = [c.get("exemption_label") for c in tra_ve.json().get("warnings", [])
                if c.get("code") == "EXEMPTION_PRESERVED"]
        if phien is not None and nhan:
            phien["canh_bao_luat"] = nhan
        return RedirectResponse(f"/con/{con['id']}/luat-chan?ly_do=da_luu_luat", status_code=303)
    if tra_ve.status_code == 409 and ma_loi(tra_ve) == "VERSION_CONFLICT":
        return trang_luat_chan(request, con, chinh_sach, thong_bao=(
            "Luật vừa được thay đổi ở nơi khác. Đây là bản mới nhất, bạn kiểm tra lại rồi làm lại."))
    if tra_ve.status_code == 422:
        cau = None
        if ma_loi(tra_ve) == "EXEMPTION_CONFLICT":
            cau = LOI_LUAT["EXEMPTION_CONFLICT"]
        else:
            try:
                for muc in tra_ve.json()["error"].get("details") or []:
                    if muc.get("issue") in LOI_LUAT:
                        cau = LOI_LUAT[muc["issue"]]
                        break
            except (ValueError, KeyError, TypeError, AttributeError):
                pass
        if cau:
            return trang_luat_chan(request, con, chinh_sach, loi={phan: cau})
    return trang_loi(request, tra_ve)


@app.post("/con/{child_id}/luat-chan/nhom")
async def luu_nhom_noi_dung(request: Request, child_id: str):
    con, chinh_sach, loi_trang = mo_luat_chan(request, child_id)
    if loi_trang:
        return loi_trang
    form = await request.form()
    try:
        version = int(form.get("version", "0"))
    except ValueError:
        version = 0
    # Mỗi nhóm có 2 nút chọn ALLOW/BLOCK; giá trị lạ thì giữ như cũ
    nhom = {ma: (form.get(f"nhom_{ma}") if form.get(f"nhom_{ma}") in ("ALLOW", "BLOCK")
                 else chinh_sach["content"]["categories"].get(ma, "ALLOW"))
            for ma in NHOM_NOI_DUNG}
    noi_dung = {**chinh_sach["content"], "categories": nhom,
                "safesearch_enabled": form.get("safesearch") == "co"}
    return luu_luat(request, con, chinh_sach, version, noi_dung, "nhom")


@app.post("/con/{child_id}/luat-chan/ung-dung/them")
def them_luat_ung_dung(request: Request, child_id: str, version: int = Form(0),
                       hanh_dong: str = Form("BLOCK"), ten_exe: str = Form(""),
                       ly_do_luat: str = Form(""), kieu_luat: str = Form("EXE_NAME")):
    """F2: luật theo tên file (EXE_NAME) hoặc theo mã SHA-256 của file (đổi tên file vẫn bị nhận ra)."""
    con, chinh_sach, loi_trang = mo_luat_chan(request, child_id)
    if loi_trang:
        return loi_trang
    kieu = "SHA256" if kieu_luat == "SHA256" else "EXE_NAME"
    ly_do = ly_do_luat.strip()
    if kieu == "SHA256":
        ten = ten_exe.strip().lower()
        cau = (None if MAU_SHA256.match(ten) else LOI_LUAT["INVALID_SHA256"]) or kiem_tra_ly_do(ly_do)
    else:
        ten = chuan_hoa_exe(ten_exe)
        cau = (None if MAU_EXE.match(ten) else LOI_LUAT["INVALID_EXE_NAME"]) or kiem_tra_ly_do(ly_do)
    if cau is None and any(l["match_type"] == kieu and l["value"] == ten
                           for l in chinh_sach["content"]["applications"]):
        cau = LOI_LUAT["DUPLICATE"]
    if cau:
        return trang_luat_chan(request, con, chinh_sach, loi={"ung_dung": cau})
    luat = {"action": "ALLOW" if hanh_dong == "ALLOW" else "BLOCK", "match_type": kieu,
            "value": ten, "reason": ly_do}
    noi_dung = {**chinh_sach["content"],
                "applications": chinh_sach["content"]["applications"] + [luat]}
    return luu_luat(request, con, chinh_sach, version, noi_dung, "ung_dung")


@app.post("/con/{child_id}/luat-chan/ten-mien/them")
def them_luat_ten_mien(request: Request, child_id: str, version: int = Form(0),
                       hanh_dong: str = Form("BLOCK"), ten_mien: str = Form(""),
                       gom_ten_mien_con: str = Form(""), ly_do_luat: str = Form("")):
    con, chinh_sach, loi_trang = mo_luat_chan(request, child_id)
    if loi_trang:
        return loi_trang
    ten, ly_do = chuan_hoa_ten_mien(ten_mien), ly_do_luat.strip()
    hop_le = MAU_TEN_MIEN.match(ten) and not ten.split(".")[-1].isdigit()   # không nhận địa chỉ IP
    cau = (None if hop_le else LOI_LUAT["INVALID_HOSTNAME"]) or kiem_tra_ly_do(ly_do)
    if cau is None and any(l["domain"] == ten for l in chinh_sach["content"]["domains"]):
        cau = LOI_LUAT["DUPLICATE"]
    if cau:
        return trang_luat_chan(request, con, chinh_sach, loi={"ten_mien": cau})
    luat = {"action": "ALLOW" if hanh_dong == "ALLOW" else "BLOCK", "domain": ten,
            "include_subdomains": gom_ten_mien_con == "co", "reason": ly_do}
    noi_dung = {**chinh_sach["content"], "domains": chinh_sach["content"]["domains"] + [luat]}
    return luu_luat(request, con, chinh_sach, version, noi_dung, "ten_mien")


@app.post("/con/{child_id}/luat-chan/{loai}/xoa")
def xoa_luat(request: Request, child_id: str, loai: str, version: int = Form(0),
             vi_tri: int = Form(-1)):
    if loai not in ("ung-dung", "ten-mien"):
        raise CanChuyenTrang("/con")
    con, chinh_sach, loi_trang = mo_luat_chan(request, child_id)
    if loi_trang:
        return loi_trang
    truong = "applications" if loai == "ung-dung" else "domains"
    ds = list(chinh_sach["content"][truong])
    if not 0 <= vi_tri < len(ds):
        return trang_luat_chan(request, con, chinh_sach, thong_bao=(
            "Luật vừa được thay đổi ở nơi khác. Đây là bản mới nhất, bạn kiểm tra lại rồi làm lại."))
    del ds[vi_tri]
    noi_dung = {**chinh_sach["content"], truong: ds}
    # version cũ: nếu luật đã đổi ở nơi khác thì server trả 409, không xóa nhầm luật khác
    return luu_luat(request, con, chinh_sach, version, noi_dung,
                    "ung_dung" if loai == "ung-dung" else "ten_mien")


# ---- Yêu cầu của trẻ (B9c, F3, NT3): duyệt / từ chối ----

TRANG_THAI_YC = {"PENDING": "Đang chờ", "APPROVED": "Đã đồng ý",
                 "REJECTED": "Đã từ chối", "EXPIRED": "Đã hết hạn"}
TRANG_THAI_LENH = {
    "PENDING": "Đang gửi lệnh cộng giờ tới máy",
    "DELIVERED": "Máy đã nhận lệnh cộng giờ",
    "ACKNOWLEDGED": "Máy đang cộng giờ",
    "EXECUTED": "Đã cộng 15 phút trên máy của con",
    "FAILED": "Máy không cộng giờ được",
    "EXPIRED": "Lệnh cộng giờ đã hết hạn",
    "SUPERSEDED": "Lệnh cộng giờ bị thay bằng lệnh mới hơn",
}
LOI_YC = {"REQUEST_ALREADY_RESOLVED": "yc_da_xu_ly", "REQUEST_EXPIRED": "yc_het_han",
          "TARGET_DEVICE_INACTIVE": "may_khong_hoat_dong"}

templates.env.globals.update(TRANG_THAI_YC=TRANG_THAI_YC, TRANG_THAI_LENH=TRANG_THAI_LENH)


def du_lieu_ds_yeu_cau(request, child_id, tat_ca, nen=False):
    """Danh sách yêu cầu (mới nhất trước) + tên máy gửi. Trả (dict, tra_ve)."""
    params = None if tat_ca else {"status": "PENDING"}
    tra_ve = goi_api_dang_nhap(request, "GET", f"/children/{child_id}/requests",
                               params=params, nen=nen)
    if tra_ve.status_code == 404:
        raise CanChuyenTrang("/con?ly_do=khong_thay_con")
    if tra_ve.status_code != 200:
        return None, tra_ve
    cac_yc = tra_ve.json().get("items", [])

    # Đổi device_id thành tên máy cho phụ huynh dễ hiểu
    ten_may = {}
    tra_ve_tb = goi_api_dang_nhap(request, "GET", f"/children/{child_id}/devices", nen=nen)
    if tra_ve_tb.status_code == 200:
        ten_may = {tb["id"]: tb["name"] for tb in tra_ve_tb.json()}
    return {"child_id": child_id, "tat_ca": tat_ca, "cac_yc": cac_yc, "ten_may": ten_may,
            "luc_cap_nhat": datetime.now(GIO_VN).strftime("%H:%M:%S")}, tra_ve


@app.get("/con/{child_id}/yeu-cau")
def trang_yeu_cau(request: Request, child_id: str, tat_ca: int = 0, ly_do: str = ""):
    can_phu_huynh(request)
    child_id = ma_hop_le(child_id)
    if child_id is None:
        raise CanChuyenTrang("/con?ly_do=khong_thay_con")
    con, tra_ve = lay_con(request, child_id)
    if con is None:
        return trang_loi(request, tra_ve)
    ds, tra_ve = du_lieu_ds_yeu_cau(request, child_id, bool(tat_ca))
    if ds is None:
        return trang_loi(request, tra_ve)
    return templates.TemplateResponse(
        request, "yeu_cau.html", {"con": con, "thong_bao": THONG_BAO.get(ly_do), **ds}
    )


@app.get("/con/{child_id}/yeu-cau/danh-sach")
def phan_ds_yeu_cau(request: Request, child_id: str, tat_ca: int = 0):
    """Phần danh sách cho HTMX tự làm mới (giống danh sách thiết bị, chạy nền)."""
    can_phu_huynh(request)
    child_id = ma_hop_le(child_id)
    if child_id is None:
        raise CanChuyenTrang("/con?ly_do=khong_thay_con")
    ds, tra_ve = du_lieu_ds_yeu_cau(request, child_id, bool(tat_ca), nen=True)
    if ds is None:
        return Response(status_code=204)
    return templates.TemplateResponse(request, "ds_yeu_cau.html", ds)


@app.post("/con/{child_id}/yeu-cau/{request_id}")
def tra_loi_yeu_cau(request: Request, child_id: str, request_id: str,
                    quyet_dinh: str = Form(""), ghi_chu: str = Form("")):
    can_phu_huynh(request)
    child_id, request_id = ma_hop_le(child_id), ma_hop_le(request_id)
    if child_id is None or request_id is None:
        raise CanChuyenTrang("/con?ly_do=khong_thay_con")
    if quyet_dinh not in ("dong_y", "tu_choi"):
        return RedirectResponse(f"/con/{child_id}/yeu-cau", status_code=303)

    ghi_chu = ghi_chu.strip()[:200]
    duong = "approve" if quyet_dinh == "dong_y" else "reject"
    # Lời nhắn của bố mẹ không bắt buộc; không có thì không gửi thân request
    tra_ve = goi_api_dang_nhap(request, "POST", f"/child-requests/{request_id}/{duong}",
                               json={"note": ghi_chu} if ghi_chu else None)

    if tra_ve.status_code == 200:
        ly_do = "da_dong_y" if quyet_dinh == "dong_y" else "da_tu_choi"
    elif tra_ve.status_code == 404:
        ly_do = "khong_thay_yc"
    elif tra_ve.status_code == 409 and ma_loi(tra_ve) in LOI_YC:
        ly_do = LOI_YC[ma_loi(tra_ve)]
    else:
        return trang_loi(request, tra_ve)
    return RedirectResponse(f"/con/{child_id}/yeu-cau?ly_do={ly_do}", status_code=303)


# ---- Báo cáo (B9e, F3): thời lượng theo ngày / tuần, top 10 ứng dụng, top 10 tên miền, số lần bị chặn ----

THU_NGAN = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"]
GHI_CHU_BAO_CAO = {
    "SUM_COUNTS_SIMULTANEOUS_USE_TWICE":
        "Con có nhiều máy: nếu dùng hai máy cùng lúc thì thời gian được cộng cả hai, "
        "nên tổng có thể lớn hơn thời gian thực tế. Hạn mức tính riêng cho từng máy, "
        "nên tổng của các máy có thể dài hơn thanh xám.",
}

# Báo cáo ứng dụng: tách 3 nhóm để phụ huynh đọc đúng (không bỏ dòng nào).
# - TRAY_EXE: agent ghi app_start/app_stop cho chính biểu tượng OGK để phụ huynh biết khi Tray bị tắt
#   (lược đồ sự kiện của đề không có loại "Tray tắt").
# - TIEN_TRINH_NEN: tiến trình nền của Windows, driver, công cụ hệ thống: chạy suốt phiên dù con không mở.
#   Gồm danh sách agent đã bỏ từ lần 22 (BACKGROUND_EXE của ogk-service) và các tên đo thêm trên máy thật 21/12.
TRAY_EXE = "ogktray.exe"
TIEN_TRINH_NEN = {
    "ogkagentservice.exe", "explorer.exe", "svchost.exe", "runtimebroker.exe", "sihost.exe", "ctfmon.exe",
    "fontdrvhost.exe", "conhost.exe", "dllhost.exe", "taskhostw.exe", "backgroundtaskhost.exe",
    "textinputhost.exe", "smartscreen.exe", "securityhealthsystray.exe", "applicationframehost.exe",
    "widgets.exe", "widgetservice.exe", "widgetboard.exe", "useroobebroker.exe", "searchprotocolhost.exe",
    "searchfilterhost.exe", "searchhost.exe", "searchapp.exe", "startmenuexperiencehost.exe",
    "shellexperiencehost.exe", "shellhost.exe", "lockapp.exe", "msedgewebview2.exe", "crashpad_handler.exe",
    "phoneexperiencehost.exe", "audiodg.exe", "wmiprvse.exe", "onedrive.exe", "onedrivestandaloneupdater.exe",
    "onedrive.sync.service.exe", "onedrivelauncher.exe", "defendersessionhelper.exe", "ipf_helper.exe",
    "crossdeviceservice.exe", "crossdeviceresume.exe", "microsoftstartfeedprovider.exe", "copilotapphost.exe",
    "copilotapp.exe", "copilotapp_proxy.exe", "windowspackagemanagerserver.exe", "softlandingtask.exe",
    "userinit.exe", "identity_helper.exe", "nissrv.exe", "securityhealthhost.exe", "dataexchangehost.exe",
    "ai.exe", "runonce.exe", "rundll32.exe", "pickerhost.exe", "opushutil.exe", "devicecensus.exe",
    "platform_experiences_helper.exe", "systemsettingsbroker.exe", "bdeuisrv.exe", "storedesktopextension.exe",
    "gamebarpresencewriter.exe", "gamebarftserver.exe", "microsoftedgeupdate.exe", "filecoauth.exe",
    "sdxhelper.exe", "esrv.exe", "logi_download_assistant.exe",
    # driver và phần mềm đi kèm máy (Realtek, Brother, Intel, Asus)
    "rtkauduservice64.exe", "rtkuwp.exe", "brctrlcntr.exe", "brlogrx.exe", "brccuxsys.exe", "brccboot.exe",
    "brstmonw.exe", "intelgraphicssoftware.exe", "intelgraphicssoftware.overlay.exe",
    "asusoptimizationstartuptask.exe", "asussoftwaremanageragent.exe", "asusswitch.exe", "asussplendid.exe",
    "asushotkey.exe",
}


def chia_ung_dung(items):
    """Top ứng dụng server trả -> (ứng dụng, tiến trình nền, dòng của Tray hoặc None)."""
    ung_dung, nen, tray = [], [], None
    for u in items or []:
        ten = (u.get("application") or "").lower()
        if ten == TRAY_EXE:
            tray = u
        elif ten in TIEN_TRINH_NEN:
            nen.append(u)
        else:
            ung_dung.append(u)
    return ung_dung, nen, tray


# Ngày không còn số liệu (status UNAVAILABLE, Contract Pack v1.9.0): lý do server gửi -> chữ cho phụ huynh
LY_DO_KHONG_CO = {"DELETED": "Dữ liệu đã xóa", "RETENTION": "Quá 90 ngày, đã tự xóa"}
GIAI_THICH_KHONG_CO = {
    "DELETED": "dữ liệu đã bị xóa theo yêu cầu của phụ huynh",
    "RETENTION": "quá 90 ngày nên server đã tự xóa",
}


def tom_tat_ngay_khong_co(cac_ngay):
    """unavailable_days [{date, reason}] -> các câu ngắn, gộp những ngày liền nhau cùng lý do.
    Ví dụ: '15/12 – 20/12: dữ liệu đã bị xóa theo yêu cầu của phụ huynh, không tính vào số liệu.'"""
    doan = []      # [ngày đầu, ngày cuối, lý do]
    for muc in sorted(cac_ngay or [], key=lambda m: m.get("date", "")):
        try:
            d = date.fromisoformat(muc["date"])
        except (KeyError, TypeError, ValueError):
            continue
        ly_do = muc.get("reason")
        if doan and doan[-1][2] == ly_do and doan[-1][1] + timedelta(days=1) == d:
            doan[-1][1] = d
        else:
            doan.append([d, d, ly_do])
    cau = []
    for dau, cuoi, ly_do in doan:
        khoang = f"{dau:%d/%m}" if dau == cuoi else f"{dau:%d/%m} – {cuoi:%d/%m}"
        cau.append(f"{khoang}: {GIAI_THICH_KHONG_CO.get(ly_do, 'không còn dữ liệu')}, không tính vào số liệu.")
    return cau


def hom_nay_cua_con(con):
    """Ngày hôm nay theo múi giờ của con (server tính báo cáo theo ngày của con).
    Máy Windows thiếu dữ liệu múi giờ (chưa cài tzdata) thì tạm dùng giờ Việt Nam."""
    try:
        mui = ZoneInfo(con.get("time_zone") or MUI_GIO_MAC_DINH)
    except (ZoneInfoNotFoundError, ValueError):
        mui = GIO_VN
    return datetime.now(mui).date()


def khoang_ngay(con, kieu):
    """kieu 'ngay': 7 ngày gần nhất. kieu 'tuan': 8 tuần gần nhất (tính từ thứ Hai, dưới giới hạn 92 ngày)."""
    den = hom_nay_cua_con(con)
    if kieu == "tuan":
        tu = den - timedelta(days=den.weekday()) - timedelta(weeks=7)
    else:
        tu = den - timedelta(days=6)
    return tu, den


def gio_ngan(giay):
    """Viết tắt cho bảng báo cáo: 8040 -> '2g14p', 10800 -> '3g', 2700 -> '45p'."""
    gio, phut = divmod(int(giay or 0) // 60, 60)
    if gio and phut:
        return f"{gio}g{phut}p"
    return f"{gio}g" if gio else f"{phut}p"


templates.env.globals.update(gio_ngan=gio_ngan)


def nhan_cot(chuoi_ngay, kieu):
    d = date.fromisoformat(chuoi_ngay)
    if kieu == "tuan":
        return f"Tuần từ {d:%d/%m}"
    return f"{THU_NGAN[d.weekday()]} {d:%d/%m}"


@app.get("/con/{child_id}/bao-cao")
def trang_bao_cao(request: Request, child_id: str, kieu: str = "ngay"):
    can_phu_huynh(request)
    child_id = ma_hop_le(child_id)
    if child_id is None:
        raise CanChuyenTrang("/con?ly_do=khong_thay_con")
    if kieu not in ("ngay", "tuan"):
        kieu = "ngay"
    con, tra_ve = lay_con(request, child_id)
    if con is None:
        return trang_loi(request, tra_ve)

    tu, den = khoang_ngay(con, kieu)
    khoang = {"from": tu.isoformat(), "to": den.isoformat()}
    goc = f"/children/{child_id}/reports"
    # 4 báo cáo dùng cùng một khoảng ngày; báo cáo nào lỗi thì hiện trang lỗi (có request_id)
    ket_qua = {}
    for ten, duong, them in (("thoi_luong", "screen-time",
                              {"period": "weekly" if kieu == "tuan" else "daily"}),
                             ("ung_dung", "top-applications", {}),
                             ("ten_mien", "top-domains", {}),
                             ("bi_chan", "blocked-counts", {})):
        tra_ve = goi_api_dang_nhap(request, "GET", f"{goc}/{duong}", params={**khoang, **them})
        if tra_ve.status_code == 404:
            raise CanChuyenTrang("/con?ly_do=khong_thay_con")
        if tra_ve.status_code != 200:
            return trang_loi(request, tra_ve)
        ket_qua[ten] = tra_ve.json()

    ten_may = {}
    tra_ve_tb = goi_api_dang_nhap(request, "GET", f"/children/{child_id}/devices")
    if tra_ve_tb.status_code == 200:
        ten_may = {tb["id"]: tb["name"] for tb in tra_ve_tb.json()}

    # Biểu đồ cột ngang: thanh xanh = đã dùng, thanh xám phía sau = hạn mức của ngày.
    # Mọi dòng dùng chung một thang đo (giá trị lớn nhất của cả "đã dùng" lẫn "hạn mức"),
    # nên ngày hạn mức 3g có thanh xám dài hơn ngày 2g, và dùng quá hạn mức thì xanh dài hơn xám.
    dong = ket_qua["thoi_luong"].get("rows", [])
    cot = []
    for r in dong:
        han = [p.get("quota_sec") for p in r.get("per_device", []) if p.get("quota_sec") is not None]
        tung_may = [f"{ten_may.get(p.get('device_id'), 'Máy đã gỡ')}: {gio_ngan(p.get('used_sec'))}"
                    for p in r.get("per_device", [])]
        # UNAVAILABLE: mọi ngày của dòng này không còn số liệu (đã xóa / quá 90 ngày) -> ghi chữ thay cho 0 phút
        khong_co = (LY_DO_KHONG_CO.get(r.get("unavailable_reason"), "Không còn dữ liệu")
                    if r.get("status") == "UNAVAILABLE" else None)
        cot.append({"nhan": nhan_cot(r["bucket_start"], kieu),
                    "giay": r.get("sum_of_devices_sec") or 0,
                    "han_muc": han[0] if kieu == "ngay" and han and not khong_co else None,
                    "tung_may": "\n".join(tung_may), "khong_co": khong_co})
    thang_do = max([c["giay"] for c in cot] + [c["han_muc"] or 0 for c in cot] + [1])
    for c in cot:
        c["phan_tram"] = round(c["giay"] * 100 / thang_do)
        c["phan_tram_han"] = round((c["han_muc"] or 0) * 100 / thang_do)

    # Số lần bị chặn: theo ngày; xem theo tuần thì cộng dồn vào tuần chứa ngày đó
    bi_chan = {}
    for r in ket_qua["bi_chan"].get("rows", []):
        d = date.fromisoformat(r["date"])
        khoa = (d - timedelta(days=d.weekday())).isoformat() if kieu == "tuan" else r["date"]
        o = bi_chan.setdefault(khoa, {"nhan": nhan_cot(khoa, kieu), "ung_dung": 0, "trang_web": 0,
                                      "so_ngay": 0, "ngay_mat": 0, "ly_do": None})
        o["ung_dung"] += r.get("blocked_app_events") or 0
        o["trang_web"] += r.get("blocked_domain_events") or 0
        o["so_ngay"] += 1
        if r.get("status") == "UNAVAILABLE":
            o["ngay_mat"] += 1
            o["ly_do"] = r.get("unavailable_reason")
    for o in bi_chan.values():
        # cả ngày (hoặc cả tuần) không còn số liệu -> ghi chữ thay cho số 0
        o["khong_co"] = (LY_DO_KHONG_CO.get(o["ly_do"], "Không còn dữ liệu")
                         if o["so_ngay"] and o["ngay_mat"] == o["so_ngay"] else None)
    tong = ket_qua["bi_chan"].get("totals") or {
        "blocked_app_events": sum(o["ung_dung"] for o in bi_chan.values()),
        "blocked_domain_events": sum(o["trang_web"] for o in bi_chan.values())}

    return templates.TemplateResponse(request, "bao_cao.html", {
        "con": con, "kieu": kieu, "tu": tu, "den": den, "cot": cot, "mui_gio": MUI_GIO,
        "tong_giay": sum(c["giay"] for c in cot),
        "co_ngay_mat": any(c["khong_co"] for c in cot),
        "ngay_khong_co": tom_tat_ngay_khong_co(ket_qua["thoi_luong"].get("unavailable_days")),
        "ghi_chu": [GHI_CHU_BAO_CAO.get(n, n) for n in ket_qua["thoi_luong"].get("notes", [])],
        **dict(zip(("ung_dung", "tien_trinh_nen", "tray"), chia_ung_dung(ket_qua["ung_dung"].get("items", [])))),
        "ten_mien": ket_qua["ten_mien"].get("items", []),
        "bi_chan": list(bi_chan.values()), "tong_chan": tong,
    })



# ---- Nhật ký thay đổi luật (B9f, F4): ai, lúc nào, IP nào, giá trị cũ -> mới ----

VIEC_NHAT_KY = {
    "POLICY_CREATED": "Tạo chính sách",
    "POLICY_PUBLISHED": "Lưu thay đổi",
    "OVERRIDE_CREATED": "Tạo luật riêng cho một máy",
    "OVERRIDE_REMOVED": "Bỏ luật riêng của một máy",
    "DATASET_CHANGED": "Cập nhật danh sách phân loại trang web",
}
NGUOI_NHAT_KY = {"PARENT": "Phụ huynh", "SYSTEM": "Hệ thống (chính sách mặc định)",
                 "ADMIN": "Quản trị viên"}
CHO_PHEP_CHAN = {"ALLOW": "Cho phép", "BLOCK": "Chặn"}


def gio_cua_con(con, chuoi_iso):
    """Thời điểm server gửi (giờ UTC) -> 'dd/mm/yyyy HH:MM' theo múi giờ của con."""
    t = doc_gio(chuoi_iso)
    if t is None:
        return "—"
    try:
        mui = ZoneInfo(con.get("time_zone") or MUI_GIO_MAC_DINH)
    except (ZoneInfoNotFoundError, ValueError):
        mui = GIO_VN
    return t.astimezone(mui).strftime("%d/%m/%Y %H:%M")


def mo_ta_luat(loai, luat):
    """Một luật ứng dụng / tên miền -> chữ ngắn, ví dụ 'Chặn roblox.exe'."""
    hanh_dong = CHO_PHEP_CHAN.get(luat.get("action"), luat.get("action"))
    if loai == "ung_dung":
        return f"{hanh_dong} {luat.get('value')}"
    duoi = " (cả tên miền con)" if luat.get("include_subdomains") else ""
    return f"{hanh_dong} {hien_ten_mien(luat.get('domain'))}{duoi}"


def so_sanh_chinh_sach(cu, moi):
    """So 2 PolicyContent, trả danh sách (mục, cũ, mới). Mỗi mục thay đổi là một dòng.
    cu = None: chính sách vừa được tạo. moi = None: máy bỏ luật riêng (OVERRIDE_REMOVED)."""
    if moi is None:
        return [("Luật riêng của máy này", "Đang dùng", "Dùng lại luật chung của con")]
    tao_moi = cu is None
    cu = cu or {}
    dong = []

    def them(muc, gia_tri_cu, gia_tri_moi):
        if tao_moi:
            dong.append((muc, "Chưa có", gia_tri_moi))
        elif gia_tri_cu != gia_tri_moi:
            dong.append((muc, gia_tri_cu, gia_tri_moi))

    for khoa, muc in (("weekday_quota_min", "Hạn mức ngày thường"),
                      ("weekend_quota_min", "Hạn mức cuối tuần")):
        them(muc, gio_ngan((cu.get(khoa) or 0) * 60) if khoa in cu else None,
             gio_ngan((moi.get(khoa) or 0) * 60))
    gio_tuan = lambda nd: f"{gio_ngan((nd.get('schedule_slots') or '').count('1') * 1800)}/tuần"
    if tao_moi or cu.get("schedule_slots") != moi.get("schedule_slots"):
        them("Lịch dùng máy", gio_tuan(cu), gio_tuan(moi))
    bat_tat = lambda b: "Bật" if b else "Tắt"
    them("SafeSearch", bat_tat(cu.get("safesearch_enabled")), bat_tat(moi.get("safesearch_enabled")))

    nhom_cu, nhom_moi = cu.get("categories") or {}, moi.get("categories") or {}
    for khoa, ten in NHOM_NOI_DUNG.items():
        if tao_moi and nhom_moi.get(khoa) != "BLOCK":
            continue                    # chính sách mới: chỉ nêu nhóm bị chặn cho gọn
        them(f"Nhóm {ten}", CHO_PHEP_CHAN.get(nhom_cu.get(khoa)), CHO_PHEP_CHAN.get(nhom_moi.get(khoa)))

    # Luật ứng dụng / tên miền: so theo tập luật, mỗi luật thêm hoặc bỏ là một dòng
    for truong, loai, muc in (("applications", "ung_dung", "Luật ứng dụng"),
                              ("domains", "ten_mien", "Luật trang web")):
        tap_cu = {mo_ta_luat(loai, l) for l in cu.get(truong) or []}
        tap_moi = {mo_ta_luat(loai, l) for l in moi.get(truong) or []}
        for l in sorted(tap_moi - tap_cu):
            dong.append((muc, "Chưa có" if tao_moi else "—", l))
        for l in sorted(tap_cu - tap_moi):
            dong.append((muc, l, "Đã bỏ"))
    return dong


@app.get("/con/{child_id}/nhat-ky")
def trang_nhat_ky(request: Request, child_id: str, cursor: str = ""):
    can_phu_huynh(request)
    child_id = ma_hop_le(child_id)
    if child_id is None:
        raise CanChuyenTrang("/con?ly_do=khong_thay_con")
    con, tra_ve = lay_con(request, child_id)
    if con is None:
        return trang_loi(request, tra_ve)

    params = {"limit": 20}
    if cursor:
        params["cursor"] = cursor[:512]
    tra_ve = goi_api_dang_nhap(request, "GET", f"/children/{child_id}/policy-history", params=params)
    if tra_ve.status_code == 404:
        raise CanChuyenTrang("/con?ly_do=khong_thay_con")
    if tra_ve.status_code == 400 and cursor:
        # cursor hỏng (gõ tay, hoặc quá cũ): quay về trang đầu
        return RedirectResponse(f"/con/{child_id}/nhat-ky", status_code=303)
    if tra_ve.status_code != 200:
        return trang_loi(request, tra_ve)
    du_lieu = tra_ve.json()

    ten_may = {}
    if any(r.get("device_id") for r in du_lieu.get("items", [])):
        tra_ve_tb = goi_api_dang_nhap(request, "GET", f"/children/{child_id}/devices",
                                      params={"status": "REMOVED"})
        tra_ve_tb2 = goi_api_dang_nhap(request, "GET", f"/children/{child_id}/devices")
        for t in (tra_ve_tb, tra_ve_tb2):
            if t.status_code == 200:
                ten_may.update({tb["id"]: tb["name"] for tb in t.json()})

    ban_ghi = []
    for r in du_lieu.get("items", []):
        ban_ghi.append({
            "luc": gio_cua_con(con, r.get("occurred_at")),
            "viec": VIEC_NHAT_KY.get(r.get("action"), r.get("action")),
            "nguoi": NGUOI_NHAT_KY.get(r.get("actor_role"), r.get("actor_role")),
            "ip": r.get("source_ip") or "—",
            "may": ten_may.get(r.get("device_id"), "Máy đã gỡ") if r.get("device_id") else None,
            "phien_ban": r.get("policy_version"),
            "thay_doi": so_sanh_chinh_sach(r.get("previous_value"), r.get("new_value")),
        })
    return templates.TemplateResponse(request, "nhat_ky.html", {
        "con": con, "ban_ghi": ban_ghi, "next_cursor": du_lieu.get("next_cursor"), "mui_gio": MUI_GIO,
        "dang_o_trang_sau": bool(cursor),
    })



# ---- Xóa dữ liệu của con (B9g, F3): toàn bộ, hoặc từ đầu đến hết một ngày; xóa trên server và trong bộ đệm của agent ----

TRANG_THAI_XOA_SERVER = {"IN_PROGRESS": "Server đang xóa", "COMPLETED": "Server đã xóa xong"}
TRANG_THAI_XOA_MAY = {
    "PENDING": "Chờ máy nhận lệnh (máy đang tắt hoặc mất mạng)",
    "DELIVERED": "Máy đã nhận lệnh, đang xóa",
    "CONFIRMED": "Máy đã xóa xong",
    "UNCONFIRMABLE": "Không xác nhận được (máy đã bị thu hồi hoặc gỡ)",
}


def mui_gio_cua(con):
    try:
        return ZoneInfo(con.get("time_zone") or MUI_GIO_MAC_DINH)
    except (ZoneInfoNotFoundError, ValueError):
        return GIO_VN


def moc_het_ngay(con, chuoi_ngay):
    """'2026-12-20' -> 23:59:59 ngày đó theo giờ của con, đổi ra UTC dạng RFC 3339 cho range_end.
    Chọn hôm nay thì dùng 'bây giờ' (server không nhận range_end ở tương lai). Ngày sai/tương lai -> None."""
    try:
        d = date.fromisoformat(chuoi_ngay)
    except (TypeError, ValueError):
        return None
    hom_nay = hom_nay_cua_con(con)
    if d > hom_nay:
        return None
    if d == hom_nay:
        moc = datetime.now(timezone.utc)
    else:
        moc = datetime.combine(d, time(23, 59, 59), tzinfo=mui_gio_cua(con)).astimezone(timezone.utc)
    return moc.isoformat(timespec="seconds").replace("+00:00", "Z")


def pham_vi_xoa(con, yc):
    """Mô tả khoảng của một yêu cầu xóa: toàn bộ / đến hết ngày ... / một khoảng."""
    dau, cuoi = doc_gio(yc.get("range_start")), doc_gio(yc.get("range_end"))
    mui = mui_gio_cua(con)
    if dau is None and cuoi is None:
        return "Toàn bộ dữ liệu"
    if dau is None:
        return f"Từ đầu đến {cuoi.astimezone(mui):%H:%M %d/%m/%Y}"
    if cuoi is None:
        return f"Từ {dau.astimezone(mui):%H:%M %d/%m/%Y} đến lúc xóa"
    return f"Từ {dau.astimezone(mui):%H:%M %d/%m/%Y} đến {cuoi.astimezone(mui):%H:%M %d/%m/%Y}"


@app.get("/con/{child_id}/xoa-du-lieu")
def trang_xoa_du_lieu(request: Request, child_id: str, ly_do: str = ""):
    can_phu_huynh(request)
    child_id = ma_hop_le(child_id)
    if child_id is None:
        raise CanChuyenTrang("/con?ly_do=khong_thay_con")
    con, tra_ve = lay_con(request, child_id)
    if con is None:
        return trang_loi(request, tra_ve)
    tra_ve = goi_api_dang_nhap(request, "GET", f"/children/{child_id}/activity-deletions",
                               params={"limit": 10})
    if tra_ve.status_code != 200:
        return trang_loi(request, tra_ve)
    ten_may = {}
    for params in (None, {"status": "REMOVED"}):     # máy đã gỡ vẫn có thể nằm trong yêu cầu cũ
        t = goi_api_dang_nhap(request, "GET", f"/children/{child_id}/devices", params=params)
        if t.status_code == 200:
            ten_may.update({tb["id"]: tb["name"] for tb in t.json()})
    return templates.TemplateResponse(request, "xoa_du_lieu.html", {
        "con": con, "thong_bao": THONG_BAO.get(ly_do), "cac_yc": tra_ve.json().get("items", []),
        "ten_may": ten_may, "TT_SERVER": TRANG_THAI_XOA_SERVER, "TT_MAY": TRANG_THAI_XOA_MAY,
        "pham_vi_xoa": lambda yc: pham_vi_xoa(con, yc),
        "hom_qua": (hom_nay_cua_con(con) - timedelta(days=1)).isoformat(),
        "hom_nay": hom_nay_cua_con(con).isoformat(),
        # Mỗi lần mở trang = một Idempotency-Key mới; bấm Xóa 2 lần (mạng chậm) server chỉ xóa 1 lần
        "khoa": str(uuid.uuid4()),
    })


@app.post("/con/{child_id}/xoa-du-lieu")
def xoa_du_lieu(request: Request, child_id: str, khoa: str = Form(""), xac_nhan: str = Form(""),
                pham_vi: str = Form("toan_bo"), den_ngay: str = Form("")):
    can_phu_huynh(request)
    child_id = ma_hop_le(child_id)
    if child_id is None:
        raise CanChuyenTrang("/con?ly_do=khong_thay_con")
    if xac_nhan != "co":
        return RedirectResponse(f"/con/{child_id}/xoa-du-lieu?ly_do=chua_dong_y_xoa", status_code=303)
    khoa = ma_hop_le(khoa) or str(uuid.uuid4())
    # Thân rỗng {} = xóa TOÀN BỘ. Chỉ range_end = xóa từ đầu tới mốc đó (Contract Pack: DeletionRequestCreate).
    than = {}
    if pham_vi == "den_ngay":
        con, tra_ve = lay_con(request, child_id)
        if con is None:
            return trang_loi(request, tra_ve)
        moc = moc_het_ngay(con, den_ngay)
        if moc is None:
            return RedirectResponse(f"/con/{child_id}/xoa-du-lieu?ly_do=sai_ngay_xoa", status_code=303)
        than = {"range_end": moc}
    tra_ve = goi_api_dang_nhap(request, "POST", f"/children/{child_id}/activity-deletions",
                               json=than, them_header={"Idempotency-Key": khoa})
    if tra_ve.status_code == 404:
        raise CanChuyenTrang("/con?ly_do=khong_thay_con")
    if tra_ve.status_code not in (200, 202):      # 200 = gửi lại cùng khóa, server trả yêu cầu cũ
        return trang_loi(request, tra_ve)
    return RedirectResponse(f"/con/{child_id}/xoa-du-lieu?ly_do=da_yeu_cau_xoa", status_code=303)


if __name__ == "__main__":
    # Chỉ chạy 1 tiến trình: phiên đăng nhập nằm trong bộ nhớ (cac_phien), nhiều tiến trình sẽ không thấy nhau.
    # proxy_headers: khi nginx đứng trước, lấy IP thật của phụ huynh từ header nginx gửi (chỉ tin 127.0.0.1).
    print(f"OGK Dashboard: http://{DIA_CHI}:{CONG}  |  API: {API_GOC}  |  cookie Secure: {COOKIE_SECURE}")
    uvicorn.run(app, host=DIA_CHI, port=CONG, proxy_headers=True, forwarded_allow_ips="127.0.0.1")