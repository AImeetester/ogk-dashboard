# API giả của ogk-server - CHỈ dùng khi phát triển Dashboard, không nộp như server thật
# Người viết: Nguyễn Ngọc Phương Vy
# Mô phỏng vài đường dẫn của Sang theo tài liệu API (05/12/2026).
# Tên trường và định dạng lỗi cần kiểm lại khi có openapi.yaml.
#
# Chạy: python fake_api.py   (cổng 8002)
# Tài khoản thử: phuhuynh@test.vn / matkhau-thu-123

import secrets
import time

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

DIA_CHI = "127.0.0.1"
CONG = 8002
HET_HAN_GIAY = 30 * 60    # phiên hết hạn sau 30 phút không dùng

TAI_KHOAN = {
    "phuhuynh@test.vn": {
        "mat_khau": "matkhau-thu-123",
        "id": "p_001",
        "display_name": "Phụ huynh Test",
        "role": "PARENT",
    }
}

# ma_phien -> {"email", "csrf", "lan_cuoi"}
cac_phien = {}

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def loi(status, code, message):
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message,
                           "request_id": secrets.token_hex(4)}},
    )


def ghi_log(request, viec):
    # Để thấy Dashboard có gửi kèm IP của phụ huynh hay không (F4)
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
    phien["lan_cuoi"] = time.monotonic()
    return ma, phien


@app.post("/api/v1/auth/login")
async def dang_nhap(request: Request):
    du_lieu = await request.json()
    email = str(du_lieu.get("email", "")).strip().lower()
    mat_khau = str(du_lieu.get("password", ""))
    ghi_log(request, f"login {email}")

    tk = TAI_KHOAN.get(email)
    # Sai email hay sai mật khẩu đều trả cùng một lỗi (chống dò tài khoản)
    if tk is None or not secrets.compare_digest(tk["mat_khau"], mat_khau):
        return loi(401, "INVALID_CREDENTIALS", "Invalid email or password")

    ma = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    cac_phien[ma] = {"email": email, "csrf": csrf, "lan_cuoi": time.monotonic()}

    tra_ve = JSONResponse({
        "csrf_token": csrf,
        "role": tk["role"],
        "must_change_password": False,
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
    return {"csrf_token": phien["csrf"], "role": tk["role"], "must_change_password": False}


@app.post("/api/v1/auth/logout")
def dang_xuat(request: Request):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    if not secrets.compare_digest(request.headers.get("x-csrf-token", ""), phien["csrf"]):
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
    return {"id": tk["id"], "email": phien["email"], "display_name": tk["display_name"]}


# ---- Đường dẫn chỉ để test, server thật KHÔNG có ----

@app.get("/test/het-phien")
def test_het_phien():
    so = len(cac_phien)
    cac_phien.clear()
    return {"da_xoa_phien": so}


if __name__ == "__main__":
    uvicorn.run(app, host=DIA_CHI, port=CONG)
