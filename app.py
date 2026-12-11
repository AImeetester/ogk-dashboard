# OGK Dashboard - trang web dành cho phụ huynh của OpenGuard Kids
# Người viết: Nguyễn Ngọc Phương Vy
# Bước B3: đăng nhập, đổi mật khẩu bắt buộc, kiểm tra role, xử lý lỗi chung

import http.cookiejar
import secrets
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
# API_GOC = "https://178.128.88.191.sslip.io/api/v1"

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


def goi_api(request, phuong_thuc, duong_dan, phien=None, json=None, nen=False):
    """Gọi API của Sang. Trả về httpx.Response, hoặc None nếu không kết nối được."""
    headers = {"X-Forwarded-For": ip_phu_huynh(request)}
    if phien is not None:
        headers["Cookie"] = f"ogk_session={phien['ogk_session']}"
        if phuong_thuc != "GET":
            headers["X-CSRF-Token"] = phien["csrf"]
    if nen:
        # Request tự động (làm mới định kỳ): báo server đừng gia hạn phiên
        headers["X-OGK-Background"] = "1"
    try:
        return http_api.request(phuong_thuc, duong_dan, headers=headers, json=json)
    except httpx.HTTPError:
        return None


def ma_loi(tra_ve):
    """Đọc error.code. Chỉ dựa vào code, không dựa vào message."""
    try:
        return tra_ve.json()["error"]["code"]
    except (ValueError, KeyError, TypeError):
        return f"HTTP_{tra_ve.status_code}"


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


def lam_moi_csrf(request, phien):
    """Lấy csrf_token mới bằng GET /auth/session. Trả về True nếu được."""
    tra_ve = goi_api(request, "GET", "/auth/session", phien)
    if tra_ve is None or tra_ve.status_code != 200:
        return False
    phien["csrf"] = tra_ve.json()["csrf_token"]
    return True


def goi_api_dang_nhap(request, phuong_thuc, duong_dan, json=None, nen=False):
    """Gọi API thay cho phụ huynh đang đăng nhập, xử lý sẵn các lỗi chung."""
    ma, phien = can_dang_nhap(request)

    tra_ve = goi_api(request, phuong_thuc, duong_dan, phien, json, nen)
    if tra_ve is None:
        raise MatKetNoi()

    # 403 CSRF_FAILED: lấy token mới rồi thử lại ĐÚNG MỘT lần
    if tra_ve.status_code == 403 and ma_loi(tra_ve) == "CSRF_FAILED":
        if lam_moi_csrf(request, phien):
            tra_ve = goi_api(request, phuong_thuc, duong_dan, phien, json, nen)
            if tra_ve is None:
                raise MatKetNoi()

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
            request, f"Bạn thử sai quá nhiều lần. Chờ {giay} giây rồi thử lại.", email, giay
        )
    if tra_ve.status_code != 200:
        # Một câu chung cho sai email, sai mật khẩu, tài khoản bị khóa (chống dò tài khoản)
        return trang_dang_nhap(request, "Email hoặc mật khẩu không đúng.", email)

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
        return templates.TemplateResponse(
            request, "loi.html", {"thong_bao": f"Có lỗi từ máy chủ ({ma_loi(tra_ve)})."}
        )
    return templates.TemplateResponse(
        request, "trang_chinh.html",
        {"phu_huynh": tra_ve.json(), "thong_bao": THONG_BAO.get(ly_do)},
    )


if __name__ == "__main__":
    uvicorn.run(app, host=DIA_CHI, port=CONG)