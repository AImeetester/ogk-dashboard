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

import base64
import json
import secrets
import time

import uvicorn
from fastapi import Body, FastAPI, Request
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

KICH_THUOC_TRANG = 3    # nhỏ để dễ thấy phân trang khi test (server thật lớn hơn)
NHOM_TUOI = {"UNDER_6", "AGE_6_11", "AGE_12_14", "AGE_15_17"}
# Server thật kiểm tra đủ danh sách múi giờ IANA; API giả chỉ biết vài múi giờ hay gặp
MUI_GIO = {"Asia/Ho_Chi_Minh", "Asia/Saigon", "Asia/Bangkok", "Asia/Singapore",
           "Asia/Tokyo", "Europe/London", "America/New_York", "UTC"}

# Hồ sơ trẻ theo từng phụ huynh. Bé Dũng cố ý không có device_count (để test).
cac_con = {
    "phuhuynh@test.vn": [
        {"id": "c_001", "name": "An", "age_group": "AGE_6_11",
         "timezone": "Asia/Ho_Chi_Minh", "version": 1, "device_count": 1},
        {"id": "c_002", "name": "Bình", "age_group": "AGE_12_14",
         "timezone": "Asia/Ho_Chi_Minh", "version": 1, "device_count": 2},
        {"id": "c_003", "name": "Chi", "age_group": "UNDER_6",
         "timezone": "Asia/Ho_Chi_Minh", "version": 1, "device_count": 0},
        {"id": "c_004", "name": "Dũng", "age_group": "AGE_15_17",
         "timezone": "Asia/Ho_Chi_Minh", "version": 1},
    ],
}
khoa_da_dung = {}   # (email, Idempotency-Key) -> {"than": ..., "tra_ve": ...}
cham_lan_sau = False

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


@app.patch("/api/v1/parents/me")
def sua_phu_huynh(request: Request, du_lieu: dict = Body(...)):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    if sai_csrf(request, phien):
        return loi(403, "CSRF_FAILED", "CSRF token missing or invalid")
    ten = str(du_lieu.get("display_name", "")).strip()
    if not 1 <= len(ten) <= 64:
        return loi_422([{"field": "display_name", "issue": "length 1-64"}])
    tk = TAI_KHOAN[phien["email"]]
    tk["display_name"] = ten
    return {"id": tk["id"], "email": phien["email"], "display_name": ten}


def loi_422(chi_tiet):
    tra_ve = loi(422, "VALIDATION_FAILED", "Validation failed")
    noi_dung = json.loads(tra_ve.body)
    noi_dung["error"]["details"] = chi_tiet
    return JSONResponse(status_code=422, content=noi_dung)


@app.get("/api/v1/children")
def danh_sach_con(request: Request, cursor: str = ""):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    tat_ca = cac_con.get(phien["email"], [])
    try:
        bat_dau = int(base64.urlsafe_b64decode(cursor.encode()).decode()) if cursor else 0
    except ValueError:
        return loi(400, "INVALID_CURSOR", "Invalid cursor")
    trang = tat_ca[bat_dau:bat_dau + KICH_THUOC_TRANG]
    ke_tiep = bat_dau + KICH_THUOC_TRANG
    # cursor là chuỗi "mờ": Dashboard không cần biết bên trong là gì
    next_cursor = (base64.urlsafe_b64encode(str(ke_tiep).encode()).decode()
                   if ke_tiep < len(tat_ca) else None)
    return {"items": trang, "next_cursor": next_cursor}


@app.post("/api/v1/children")
def tao_con(request: Request, du_lieu: dict = Body(...)):
    global cham_lan_sau
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    if sai_csrf(request, phien):
        return loi(403, "CSRF_FAILED", "CSRF token missing or invalid")
    khoa = request.headers.get("idempotency-key")
    if not khoa:
        return loi(400, "IDEMPOTENCY_KEY_REQUIRED", "Idempotency-Key header required")

    # Cùng khóa đã dùng: trả lại đúng kết quả cũ, KHÔNG tạo thêm
    da_dung = khoa_da_dung.get((phien["email"], khoa))
    if da_dung is not None:
        if da_dung["than"] != du_lieu:
            return loi(409, "IDEMPOTENCY_KEY_REUSED", "Key reused with different body")
        ghi_log(request, f"Idempotency-Key {khoa[:8]}… đã dùng: trả lại kết quả cũ, không tạo trùng")
        return JSONResponse(status_code=201, content=da_dung["tra_ve"])

    ten = str(du_lieu.get("name", "")).strip()
    chi_tiet = []
    if not 1 <= len(ten) <= 64:
        chi_tiet.append({"field": "name", "issue": "length 1-64"})
    if du_lieu.get("age_group") not in NHOM_TUOI:
        chi_tiet.append({"field": "age_group", "issue": "invalid enum"})
    if du_lieu.get("timezone") not in MUI_GIO:
        chi_tiet.append({"field": "timezone", "issue": "unknown IANA timezone"})
    if chi_tiet:
        return loi_422(chi_tiet)

    danh_sach = cac_con.setdefault(phien["email"], [])
    con = {"id": f"c_{secrets.token_hex(3)}", "name": ten,
           "age_group": du_lieu["age_group"], "timezone": du_lieu["timezone"],
           "version": 1, "device_count": 0}
    danh_sach.append(con)
    khoa_da_dung[(phien["email"], khoa)] = {"than": du_lieu, "tra_ve": con}
    ghi_log(request, f"tạo hồ sơ {ten} (Idempotency-Key {khoa[:8]}…)")

    if cham_lan_sau:
        # Giả lập: server đã tạo xong nhưng câu trả lời bị chậm/mất trên đường về
        cham_lan_sau = False
        time.sleep(12)
    return JSONResponse(status_code=201, content=con)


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


@app.get("/test/cham-lan-sau")
def test_cham_lan_sau():
    # Lần tạo hồ sơ kế tiếp: server vẫn tạo, nhưng trả lời sau 12 giây (Dashboard chờ tối đa 10)
    global cham_lan_sau
    cham_lan_sau = True
    return {"lan_tao_ke_tiep": "trả lời chậm 12 giây"}


if __name__ == "__main__":
    uvicorn.run(app, host=DIA_CHI, port=CONG)
