# OGK Dashboard - trang web dành cho phụ huynh của OpenGuard Kids
# Người viết: Nguyễn Ngọc Phương Vy
# Bước B2b: giữ phiên phía server + hàm gọi API dùng chung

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
#     {"ogk_session": cookie của Sang, "csrf": csrf_token của Sang, "email": ...}
# Trình duyệt không bao giờ thấy ogk_session và csrf_token của Sang.
# Giữ trong bộ nhớ: tắt app là mọi phụ huynh phải đăng nhập lại (chấp nhận được với đồ án).
cac_phien = {}

THONG_BAO_LOGIN = {
    "het_phien": "Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.",
    "da_dang_xuat": "Bạn đã đăng xuất.",
}


def lay_phien(request):
    ma = request.cookies.get(TEN_COOKIE)
    if ma is None:
        return None, None
    return ma, cac_phien.get(ma)


def xoa_phien(ma):
    cac_phien.pop(ma, None)


# ==== 2. Hàm gọi API dùng chung ====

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


def goi_api(request, phuong_thuc, duong_dan, phien=None, json=None):
    """Gọi API của Sang. Trả về httpx.Response, hoặc None nếu không kết nối được."""
    headers = {"X-Forwarded-For": ip_phu_huynh(request)}
    if phien is not None:
        headers["Cookie"] = f"ogk_session={phien['ogk_session']}"
        if phuong_thuc != "GET":
            headers["X-CSRF-Token"] = phien["csrf"]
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


# ==== 3. Các trang ====

def trang_dang_nhap(request, thong_bao=None, email=""):
    return templates.TemplateResponse(
        request, "login.html", {"thong_bao": thong_bao, "email": email}
    )


def ve_dang_nhap(ly_do=None):
    dich = "/login" if ly_do is None else f"/login?ly_do={ly_do}"
    tra_ve = RedirectResponse(dich, status_code=303)
    tra_ve.delete_cookie(TEN_COOKIE, path="/")
    return tra_ve


@app.get("/")
def trang_chu(request: Request):
    ma, phien = lay_phien(request)
    if phien is None:
        return ve_dang_nhap()

    tra_ve = goi_api(request, "GET", "/parents/me", phien)
    if tra_ve is None:
        return templates.TemplateResponse(
            request, "loi.html", {"thong_bao": "Không kết nối được máy chủ OpenGuard Kids."}
        )
    if tra_ve.status_code == 401:
        xoa_phien(ma)
        return ve_dang_nhap("het_phien")
    if tra_ve.status_code != 200:
        return templates.TemplateResponse(
            request, "loi.html", {"thong_bao": f"Có lỗi từ máy chủ ({ma_loi(tra_ve)})."}
        )

    return templates.TemplateResponse(
        request, "trang_chinh.html", {"phu_huynh": tra_ve.json()}
    )


@app.get("/login")
def xem_trang_dang_nhap(request: Request, ly_do: str = ""):
    ma, phien = lay_phien(request)
    if phien is not None:
        return RedirectResponse("/", status_code=303)
    # Chỉ hiện câu có sẵn trong bảng, không hiện chữ lấy thẳng từ địa chỉ
    return trang_dang_nhap(request, THONG_BAO_LOGIN.get(ly_do))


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
        giay = tra_ve.headers.get("Retry-After", "?")
        return trang_dang_nhap(request, f"Bạn thử quá nhiều lần. Chờ {giay} giây rồi thử lại.", email)
    if tra_ve.status_code != 200:
        # Một câu chung cho sai email, sai mật khẩu, tài khoản bị khóa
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
    # must_change_password và role sẽ xử lý ở B3

    chuyen = RedirectResponse("/", status_code=303)
    chuyen.set_cookie(TEN_COOKIE, ma, httponly=True, samesite="lax",
                      secure=COOKIE_SECURE, path="/")
    return chuyen


@app.post("/logout")
def dang_xuat(request: Request):
    ma, phien = lay_phien(request)
    if phien is not None:
        goi_api(request, "POST", "/auth/logout", phien)   # báo server hủy phiên
        xoa_phien(ma)
    return ve_dang_nhap("da_dang_xuat")


if __name__ == "__main__":
    uvicorn.run(app, host=DIA_CHI, port=CONG)
