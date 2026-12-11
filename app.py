# OGK Dashboard - trang web dành cho phụ huynh của OpenGuard Kids
# Người viết: Nguyễn Ngọc Phương Vy
# Bước B4–B6: tài khoản phụ huynh, hồ sơ trẻ, mã ghép thiết bị
# Khớp Tài liệu tích hợp API v2 + openapi.yaml (Contract Pack v1.3.8)

import http.cookiejar
import secrets
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI, Form, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

DIA_CHI = "127.0.0.1"   # chỉ máy này mở được; lên VPS thì nginx đứng trước
CONG = 8001
THU_MUC = Path(__file__).parent

# Địa chỉ API: API giả khi phát triển, đổi sang staging khi có tài khoản test
API_GOC = "http://127.0.0.1:8002/api/v1"
# API_GOC = "https://api.openguardkids.com/api/v1"   # địa chỉ sslip.io cũ đã ngừng (10/12)

TEN_COOKIE = "ogk_dash"     # cookie riêng của Dashboard, KHÔNG phải cookie của Sang
COOKIE_SECURE = False       # True khi chạy qua HTTPS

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


@app.exception_handler(CanChuyenTrang)
def xu_ly_chuyen_trang(request, loi):
    tra_ve = RedirectResponse(loi.dich, status_code=303)
    if loi.dich.startswith("/login"):
        tra_ve.delete_cookie(TEN_COOKIE, path="/")
    return tra_ve


@app.exception_handler(MatKetNoi)
def xu_ly_mat_ket_noi(request, loi):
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


@app.get("/login")
def xem_trang_dang_nhap(request: Request, ly_do: str = ""):
    ma, phien = lay_phien(request)
    if phien is not None:
        return RedirectResponse("/", status_code=303)
    return trang_dang_nhap(request, THONG_BAO.get(ly_do))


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


if __name__ == "__main__":
    uvicorn.run(app, host=DIA_CHI, port=CONG)
