# API giả của ogk-server - CHỈ dùng khi phát triển Dashboard, không nộp như server thật
# Người viết: Nguyễn Ngọc Phương Vy
# Mô phỏng vài đường dẫn của Sang theo tài liệu API (05/12/2026).
# Tên trường, mã lỗi và status code cần kiểm lại khi có openapi.yaml.
#
# Chạy: python fake_api.py   (cổng 8002)
# Tài khoản thử:
#   phuhuynh@test.vn / matkhau-thu-123     phụ huynh bình thường
#   moi@test.vn      / matkhau-tam-123     phụ huynh mới, phải đổi mật khẩu
#   admin@test.vn    / matkhau-admin-123   quản trị viên

import secrets
import time

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

DIA_CHI = "127.0.0.1"
CONG = 8002
HET_HAN_GIAY = 30 * 60      # phiên hết hạn sau 30 phút không dùng
SAI_TOI_DA = 5              # sai 5 lần liên tiếp...
KHOA_GIAY = 30              # ...thì khóa đăng nhập 30 giây

TAI_KHOAN = {
    "phuhuynh@test.vn": {"mat_khau": "matkhau-thu-123", "id": "p_001",
                         "display_name": "Phụ huynh Test", "role": "PARENT",
                         "must_change_password": False},
    "moi@test.vn": {"mat_khau": "matkhau-tam-123", "id": "p_002",
                    "display_name": "Phụ huynh Mới", "role": "PARENT",
                    "must_change_password": True},
    "admin@test.vn": {"mat_khau": "matkhau-admin-123", "id": "a_001",
                      "display_name": "Quản trị", "role": "ADMIN",
                      "must_change_password": False},
}

cac_phien = {}      # ma_phien -> {"email", "csrf", "lan_cuoi"}
dem_sai = {}        # IP -> {"so_lan", "khoa_den"}

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def loi(status, code, message, headers=None):
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message,
                           "request_id": secrets.token_hex(4)}},
        headers=headers,
    )


def ip_nguoi_dung(request):
    # Dashboard đứng giữa nên IP trực tiếp luôn là của Dashboard.
    # API giả tin X-Forwarded-For; server thật chỉ nên tin khi request đến từ proxy tin cậy.
    return request.headers.get("x-forwarded-for") or request.client.host


def ghi_log(request, viec):
    print(f"[API giả] {viec} | X-Forwarded-For = {request.headers.get('x-forwarded-for')}")


def lay_phien(request):
    """Trả về (ma_phien, phien) hoặc (None, mã lỗi)."""
    ma = request.cookies.get("ogk_session")
    if not ma:
        return None, "UNAUTHENTICATED"
    phien = cac_phien.get(ma)
    if phien is None:
        return None, "SESSION_EXPIRED"
    if time.monotonic() - phien["lan_cuoi"] > HET_HAN_GIAY:
        del cac_phien[ma]
        return None, "SESSION_EXPIRED"
    # Request nền (X-OGK-Background: 1) không gia hạn phiên
    if request.headers.get("x-ogk-background") != "1":
        phien["lan_cuoi"] = time.monotonic()
    return ma, phien


def sai_csrf(request, phien):
    return not secrets.compare_digest(request.headers.get("x-csrf-token", ""), phien["csrf"])


@app.post("/api/v1/auth/login")
async def dang_nhap(request: Request):
    du_lieu = await request.json()
    email = str(du_lieu.get("email", "")).strip().lower()
    mat_khau = str(du_lieu.get("password", ""))
    ip = ip_nguoi_dung(request)
    ghi_log(request, f"login {email}")

    dem = dem_sai.setdefault(ip, {"so_lan": 0, "khoa_den": 0})
    con_khoa = dem["khoa_den"] - time.monotonic()
    if con_khoa > 0:
        return loi(429, "RATE_LIMITED", "Too many attempts",
                   headers={"Retry-After": str(int(con_khoa) + 1)})

    tk = TAI_KHOAN.get(email)
    # Sai email hay sai mật khẩu đều trả cùng một lỗi (chống dò tài khoản)
    if tk is None or not secrets.compare_digest(tk["mat_khau"], mat_khau):
        dem["so_lan"] += 1
        if dem["so_lan"] >= SAI_TOI_DA:
            dem["so_lan"] = 0
            dem["khoa_den"] = time.monotonic() + KHOA_GIAY
        return loi(401, "INVALID_CREDENTIALS", "Invalid email or password")

    dem["so_lan"] = 0
    ma = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    cac_phien[ma] = {"email": email, "csrf": csrf, "lan_cuoi": time.monotonic()}

    tra_ve = JSONResponse({
        "csrf_token": csrf,
        "role": tk["role"],
        "must_change_password": tk["must_change_password"],
    })
    # Server thật có thêm Secure (chỉ gửi qua HTTPS); ở đây chạy http nên bỏ
    tra_ve.set_cookie("ogk_session", ma, httponly=True, samesite="lax", path="/api")
    return tra_ve


@app.get("/api/v1/auth/session")
def xem_phien(request: Request):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    tk = TAI_KHOAN[phien["email"]]
    ghi_log(request, "lấy lại csrf_token")
    return {"csrf_token": phien["csrf"], "role": tk["role"],
            "must_change_password": tk["must_change_password"]}


@app.post("/api/v1/auth/password")
async def doi_mat_khau(request: Request):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    if sai_csrf(request, phien):
        return loi(403, "CSRF_FAILED", "CSRF token missing or invalid")
    du_lieu = await request.json()
    tk = TAI_KHOAN[phien["email"]]
    cu = str(du_lieu.get("current_password", ""))
    moi = str(du_lieu.get("new_password", ""))
    if not secrets.compare_digest(tk["mat_khau"], cu):
        return loi(401, "INVALID_CREDENTIALS", "Current password is incorrect")
    if moi == cu:
        return loi(409, "PASSWORD_UNCHANGED", "New password must differ")
    if not 10 <= len(moi) <= 128:
        return loi(422, "VALIDATION_FAILED", "Password length 10-128")
    tk["mat_khau"] = moi
    tk["must_change_password"] = False
    ghi_log(request, f"đổi mật khẩu {phien['email']}")
    return Response(status_code=204)


@app.post("/api/v1/auth/logout")
def dang_xuat(request: Request):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    if sai_csrf(request, phien):
        ghi_log(request, "logout bị từ chối: sai csrf")
        return loi(403, "CSRF_FAILED", "CSRF token missing or invalid")
    ghi_log(request, f"logout {phien['email']}")
    del cac_phien[ma]
    tra_ve = Response(status_code=204)
    tra_ve.delete_cookie("ogk_session", path="/api")
    return tra_ve


@app.get("/api/v1/parents/me")
def thong_tin_phu_huynh(request: Request):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    tk = TAI_KHOAN[phien["email"]]
    if tk["must_change_password"]:
        return loi(403, "PASSWORD_CHANGE_REQUIRED", "Password change required")
    return {"id": tk["id"], "email": phien["email"], "display_name": tk["display_name"]}


# ---- Đường dẫn chỉ để test, server thật KHÔNG có ----

@app.get("/test/het-phien")
def test_het_phien():
    so = len(cac_phien)
    cac_phien.clear()
    return {"da_xoa_phien": so}


@app.get("/test/doi-csrf")
def test_doi_csrf():
    # Đổi csrf_token của mọi phiên: Dashboard đang giữ token cũ sẽ nhận 403 CSRF_FAILED
    for phien in cac_phien.values():
        phien["csrf"] = secrets.token_urlsafe(32)
    return {"da_doi_csrf": len(cac_phien)}


@app.get("/test/bat-doi-mat-khau")
def test_bat_doi_mat_khau():
    # Giả lập admin cấp lại mật khẩu tạm: phụ huynh Test phải đổi mật khẩu
    TAI_KHOAN["phuhuynh@test.vn"]["must_change_password"] = True
    return {"phuhuynh@test.vn": "phải đổi mật khẩu"}


if __name__ == "__main__":
    uvicorn.run(app, host=DIA_CHI, port=CONG)