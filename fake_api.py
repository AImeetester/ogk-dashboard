# API giả của ogk-server - CHỈ dùng khi phát triển Dashboard, không nộp như server thật
# Người viết: Nguyễn Ngọc Phương Vy
# Mô phỏng vài đường dẫn của Sang theo Tài liệu tích hợp API v2 và openapi.yaml (v1.3.8).
#
# Chạy: python fake_api.py   (cổng 8002)
# Tài khoản thử:
#   phuhuynh@test.vn / matkhau-thu-123     phụ huynh bình thường
#   moi@test.vn      / matkhau-tam-123     phụ huynh mới, phải đổi mật khẩu
#   admin@test.vn    / matkhau-admin-123   quản trị viên

import base64
import hashlib
import re
import json
import secrets
import time
import uuid
from datetime import date, datetime, timedelta, timezone

import uvicorn
from fastapi import Body, FastAPI, Request
from fastapi.responses import JSONResponse, Response

DIA_CHI = "127.0.0.1"
CONG = 8002
HET_HAN_GIAY = 30 * 60      # phiên hết hạn sau 30 phút không dùng
SAI_TOI_DA = 5              # sai 5 lần liên tiếp thì khóa TÀI KHOẢN...
KHOA_TK_GIAY = 60           # ...server thật khóa 15 phút; API giả để 60 giây cho dễ test
IP_TOI_DA = 20              # mỗi IP tối đa 20 lần đăng nhập / 15 phút, vượt thì 429
IP_CUA_SO_GIAY = 15 * 60

TAI_KHOAN = {
    "phuhuynh@test.vn": {"mat_khau": "matkhau-thu-123", "id": str(uuid.uuid4()),
                         "display_name": "Phụ huynh Test", "role": "PARENT",
                         "must_change_password": False},
    "moi@test.vn": {"mat_khau": "matkhau-tam-123", "id": str(uuid.uuid4()),
                    "display_name": "Phụ huynh Mới", "role": "PARENT",
                    "must_change_password": True},
    "admin@test.vn": {"mat_khau": "matkhau-admin-123", "id": str(uuid.uuid4()),
                      "display_name": "Quản trị", "role": "ADMIN",
                      "must_change_password": False},
}

KICH_THUOC_TRANG = 3    # nhỏ để dễ thấy phân trang khi test (server thật lớn hơn)
NHOM_TUOI = {"UNDER_6", "AGE_6_11", "AGE_12_14", "AGE_15_17"}
# Server thật kiểm tra đủ danh sách múi giờ IANA; API giả chỉ biết vài múi giờ hay gặp
MUI_GIO = {"Asia/Ho_Chi_Minh", "Asia/Saigon", "Asia/Bangkok", "Asia/Jakarta",
           "Asia/Singapore", "Asia/Kuala_Lumpur", "Asia/Manila", "Asia/Shanghai",
           "Asia/Seoul", "Asia/Tokyo", "Australia/Sydney", "Europe/London",
           "Europe/Berlin", "America/New_York", "America/Los_Angeles", "UTC"}

def bay_gio():
    """Thời gian RFC 3339, giờ UTC (đúng định dạng của server)."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def tao_ho_so(ten, nhom_tuoi, so_thiet_bi=0):
    con = {"id": str(uuid.uuid4()), "display_name": ten, "age_band": nhom_tuoi,
           "time_zone": "Asia/Ho_Chi_Minh", "version": 1, "created_at": bay_gio()}
    if so_thiet_bi is not None:
        con["device_count"] = so_thiet_bi
    return con


# Hồ sơ trẻ theo từng phụ huynh. Bé Dũng cố ý không có device_count (để test).
cac_con = {
    "phuhuynh@test.vn": [
        tao_ho_so("An", "AGE_6_11", 1),
        tao_ho_so("Bình", "AGE_12_14", 2),
        tao_ho_so("Chi", "UNDER_6", 0),
        tao_ho_so("Dũng", "AGE_15_17", None),
    ],
}
def tao_thiet_bi(child_id, ten, trang_thai="ACTIVE", online=False, da_dung_phut=None):
    """Thiết bị theo đúng schema Device của server. online=True: giả lập máy đang gửi heartbeat."""
    return {
        "id": str(uuid.uuid4()), "child_id": child_id, "name": ten, "status": trang_thai,
        "agent_version": "1.0.0", "os_version": "Windows 11", "enrolled_at": bay_gio(),
        "consent": {"given_at": bay_gio(), "text_version": "v1"}, "version": 1,
        "_online": online, "_da_dung_phut": da_dung_phut,   # 2 trường nội bộ, không gửi ra
    }


# Thiết bị mẫu: An có 2 máy (1 online, 1 offline chưa có số liệu); Bình có 1 máy đã thu hồi, 1 máy đã gỡ
_an, _binh = cac_con["phuhuynh@test.vn"][0]["id"], cac_con["phuhuynh@test.vn"][1]["id"]
cac_thiet_bi = [
    tao_thiet_bi(_an, "Laptop học tập", online=True, da_dung_phut=45),
    tao_thiet_bi(_an, "Máy bàn phòng khách"),
    tao_thiet_bi(_binh, "Laptop cũ", trang_thai="REVOKED"),
    tao_thiet_bi(_binh, "Máy tính bảng Windows", trang_thai="REMOVED"),
]

khoa_da_dung = {}   # (email, Idempotency-Key) -> {"than": ..., "tra_ve": ...}

HAN_MA_GIAY = 10 * 60                   # mã ghép có hạn 10 phút
MA_TOI_DA = 3                           # mỗi phụ huynh giữ tối đa 3 mã chưa dùng, còn hạn
BANG_CHU_MA = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"   # không có I, L, O, U cho khỏi nhầm
cac_ma = {}         # email -> [{"code", "het_han", "child_id"}]
cham_lan_sau = False

cac_phien = {}      # ma_phien -> {"email", "csrf", "lan_cuoi"}
dem_sai = {}        # email -> {"so_lan", "khoa_den"}   (khóa theo tài khoản)
lan_thu_ip = {}     # IP -> [thời điểm các lần thử]      (giới hạn theo IP)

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

    # 1. Giới hạn theo IP: 20 lần / 15 phút, tính cả lần đúng -> 429 + Retry-After
    bay_gio_giay = time.monotonic()
    cac_lan = [t for t in lan_thu_ip.get(ip, []) if bay_gio_giay - t < IP_CUA_SO_GIAY]
    if len(cac_lan) >= IP_TOI_DA:
        lan_thu_ip[ip] = cac_lan
        cho = int(IP_CUA_SO_GIAY - (bay_gio_giay - cac_lan[0])) + 1
        return loi(429, "RATE_LIMITED", "Too many attempts", headers={"Retry-After": str(cho)})
    cac_lan.append(bay_gio_giay)
    lan_thu_ip[ip] = cac_lan

    # 2. Khóa theo tài khoản: sai 5 lần liên tiếp -> khóa, kể cả khi sau đó nhập đúng.
    #    Vẫn trả CÙNG lỗi 401 INVALID_CREDENTIALS (không lộ là tài khoản đang bị khóa).
    tk = TAI_KHOAN.get(email)
    dem = dem_sai.setdefault(email, {"so_lan": 0, "khoa_den": 0})
    if dem["khoa_den"] > bay_gio_giay:
        return loi(401, "INVALID_CREDENTIALS", "Invalid email or password")

    # Sai email hay sai mật khẩu đều trả cùng một lỗi (chống dò tài khoản)
    if tk is None or not secrets.compare_digest(tk["mat_khau"], mat_khau):
        dem["so_lan"] += 1
        if dem["so_lan"] >= SAI_TOI_DA:
            dem["so_lan"] = 0
            dem["khoa_den"] = bay_gio_giay + KHOA_TK_GIAY
            ghi_log(request, f"khóa tài khoản {email} {KHOA_TK_GIAY} giây")
        return loi(401, "INVALID_CREDENTIALS", "Invalid email or password")

    dem["so_lan"] = 0
    ma = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    cac_phien[ma] = {"email": email, "csrf": csrf, "lan_cuoi": time.monotonic()}

    het_han = datetime.now(timezone.utc) + timedelta(hours=12)
    tra_ve = JSONResponse({
        "user_id": tk["id"],
        "role": tk["role"],
        "csrf_token": csrf,
        "expires_at": het_han.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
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
    # Route này cấp lại csrf_token mới
    phien["csrf"] = secrets.token_urlsafe(32)
    return {"user_id": tk["id"], "role": tk["role"], "csrf_token": phien["csrf"],
            "expires_at": bay_gio(), "must_change_password": tk["must_change_password"]}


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
        return loi(422, "PASSWORD_UNCHANGED", "New password must differ")
    if not 10 <= len(moi) <= 128 or moi.lower() == phien["email"]:
        return loi_422([{"field": "new_password", "issue": "INVALID_PASSWORD"}])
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
            return loi(422, "IDEMPOTENCY_KEY_REUSED", "Key reused with different body")
        ghi_log(request, f"Idempotency-Key {khoa[:8]}… đã dùng: trả lại kết quả cũ, không tạo trùng")
        return JSONResponse(status_code=200, content=da_dung["tra_ve"],
                            headers={"Idempotent-Replayed": "true"})

    # ChildCreate chỉ có đúng 3 trường; thừa trường nào là 422
    chi_tiet = [{"field": k, "issue": "UNKNOWN_FIELD"} for k in du_lieu
                if k not in ("display_name", "age_band", "time_zone")]
    ten = str(du_lieu.get("display_name", "")).strip()
    if not 1 <= len(ten) <= 64:
        chi_tiet.append({"field": "display_name", "issue": "LENGTH"})
    if du_lieu.get("age_band") not in NHOM_TUOI:
        chi_tiet.append({"field": "age_band", "issue": "INVALID_ENUM"})
    if du_lieu.get("time_zone") not in MUI_GIO:
        chi_tiet.append({"field": "time_zone", "issue": "UNKNOWN_TIME_ZONE"})
    if chi_tiet:
        return loi_422(chi_tiet)

    danh_sach = cac_con.setdefault(phien["email"], [])
    con = tao_ho_so(ten, du_lieu["age_band"], None)   # US1: có thể chưa có device_count
    con["time_zone"] = du_lieu["time_zone"]
    danh_sach.append(con)
    khoa_da_dung[(phien["email"], khoa)] = {"than": du_lieu, "tra_ve": con}
    ghi_log(request, f"tạo hồ sơ {ten} (Idempotency-Key {khoa[:8]}…)")

    if cham_lan_sau:
        # Giả lập: server đã tạo xong nhưng câu trả lời bị chậm/mất trên đường về
        cham_lan_sau = False
        time.sleep(12)
    return JSONResponse(status_code=201, content=con)


def tim_con(email, child_id):
    for con in cac_con.get(email, []):
        if con["id"] == child_id:
            return con
    return None


@app.get("/api/v1/children/{child_id}")
def xem_con(request: Request, child_id: str):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    con = tim_con(phien["email"], child_id)
    if con is None:
        # Không có hoặc thuộc hộ khác: trả 404 giống hệt nhau
        return loi(404, "NOT_FOUND", "Resource not found")
    return con


@app.patch("/api/v1/children/{child_id}")
def sua_con(request: Request, child_id: str, du_lieu: dict = Body(...)):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    if sai_csrf(request, phien):
        return loi(403, "CSRF_FAILED", "CSRF token missing or invalid")
    con = tim_con(phien["email"], child_id)
    if con is None:
        return loi(404, "NOT_FOUND", "Resource not found")

    chi_tiet = [{"field": k, "issue": "UNKNOWN_FIELD"} for k in du_lieu
                if k not in ("display_name", "age_band", "time_zone", "version")]
    if "version" not in du_lieu:
        chi_tiet.append({"field": "version", "issue": "REQUIRED"})
    if "display_name" in du_lieu and not 1 <= len(str(du_lieu["display_name"]).strip()) <= 64:
        chi_tiet.append({"field": "display_name", "issue": "LENGTH"})
    if "age_band" in du_lieu and du_lieu["age_band"] not in NHOM_TUOI:
        chi_tiet.append({"field": "age_band", "issue": "INVALID_ENUM"})
    if "time_zone" in du_lieu and du_lieu["time_zone"] not in MUI_GIO:
        chi_tiet.append({"field": "time_zone", "issue": "UNKNOWN_TIME_ZONE"})
    if chi_tiet:
        return loi_422(chi_tiet)

    if du_lieu["version"] != con["version"]:
        ghi_log(request, f"sửa {con['display_name']}: version {du_lieu['version']} cũ "
                         f"(hiện tại {con['version']}) -> 409, không đổi gì")
        tra_ve = loi(409, "VERSION_CONFLICT", "Resource was modified")
        noi_dung = json.loads(tra_ve.body)
        noi_dung["error"]["details"] = [{"field": "version",
                                         "context": {"current_version": con["version"]}}]
        return JSONResponse(status_code=409, content=noi_dung)

    for k in ("display_name", "age_band", "time_zone"):
        if k in du_lieu:
            con[k] = str(du_lieu[k]).strip() if k == "display_name" else du_lieu[k]
    con["version"] += 1
    ghi_log(request, f"sửa {con['display_name']} -> version {con['version']}")
    return con


@app.post("/api/v1/children/{child_id}/enrollment-codes")
def tao_ma_ghep(request: Request, child_id: str, du_lieu: dict = Body(...)):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    if sai_csrf(request, phien):
        return loi(403, "CSRF_FAILED", "CSRF token missing or invalid")
    if tim_con(phien["email"], child_id) is None:
        return loi(404, "NOT_FOUND", "Resource not found")

    # Ghi nhận sự đồng ý: phải đúng true và đúng phiên bản văn bản hiện hành
    chi_tiet = []
    if du_lieu.get("consent_acknowledged") is not True:
        chi_tiet.append({"field": "consent_acknowledged", "issue": "MUST_BE_TRUE"})
    if du_lieu.get("consent_text_version") != "v1":
        chi_tiet.append({"field": "consent_text_version", "issue": "NOT_CURRENT"})
    if chi_tiet:
        return loi_422(chi_tiet)

    bay_gio_giay = time.time()
    con_han = [m for m in cac_ma.get(phien["email"], []) if m["het_han"] > bay_gio_giay]
    cac_ma[phien["email"]] = con_han
    if len(con_han) >= MA_TOI_DA:
        return loi(409, "ENROLLMENT_CODE_LIMIT_REACHED", "Too many unused codes")

    chu = "".join(secrets.choice(BANG_CHU_MA) for _ in range(8))
    code = f"{chu[:4]}-{chu[4:]}"
    het_han = bay_gio_giay + HAN_MA_GIAY
    con_han.append({"code": code, "het_han": het_han, "child_id": child_id})
    ghi_log(request, f"tạo mã ghép {code} (đồng ý v1), còn {MA_TOI_DA - len(con_han)} lượt")
    het_han_iso = (datetime.fromtimestamp(het_han, timezone.utc)
                   .isoformat(timespec="milliseconds").replace("+00:00", "Z"))
    return JSONResponse(status_code=201,
                        content={"code": code, "expires_at": het_han_iso, "child_id": child_id})


def xuat_thiet_bi(tb):
    """Đổi thiết bị nội bộ sang đúng dạng server trả (thêm connectivity)."""
    online = tb["_online"] and tb["status"] == "ACTIVE"
    ra = {k: v for k, v in tb.items() if not k.startswith("_")}
    da_dung = tb["_da_dung_phut"]
    ra["connectivity"] = {
        "online": online, "stale": not online,
        "last_heartbeat_at": bay_gio() if online else None,
        "reported_state": None, "applied_effective_revision": 1 if online else None,
        "latest_effective_revision": 1,
        "used_today_sec": da_dung * 60 if da_dung is not None else None,
        "remaining_today_sec": max(0, 120 - da_dung) * 60 if da_dung is not None else None,
    }
    return ra


def tim_thiet_bi(email, device_id):
    """Chỉ tìm trong thiết bị của trẻ thuộc hộ này (khác hộ = coi như không có)."""
    cua_ho = {c["id"] for c in cac_con.get(email, [])}
    for tb in cac_thiet_bi:
        if tb["id"] == device_id and tb["child_id"] in cua_ho:
            return tb
    return None


@app.get("/api/v1/children/{child_id}/devices")
def ds_thiet_bi(request: Request, child_id: str, status: str = ""):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    if tim_con(phien["email"], child_id) is None:
        return loi(404, "NOT_FOUND", "Resource not found")
    if status and status not in ("ACTIVE", "REVOKED", "REMOVED"):
        return loi_422([{"field": "status", "issue": "INVALID_ENUM"}])
    if request.headers.get("x-ogk-background") == "1":
        ghi_log(request, "làm mới danh sách thiết bị (chạy nền, không gia hạn phiên)")
    muon = {status} if status else {"ACTIVE", "REVOKED"}
    # Mảng, không phân trang, cũ nhất trước
    return [xuat_thiet_bi(tb) for tb in cac_thiet_bi
            if tb["child_id"] == child_id and tb["status"] in muon]


@app.get("/api/v1/devices/{device_id}")
def xem_thiet_bi(request: Request, device_id: str):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    tb = tim_thiet_bi(phien["email"], device_id)
    if tb is None:
        return loi(404, "NOT_FOUND", "Resource not found")
    return xuat_thiet_bi(tb)


@app.patch("/api/v1/devices/{device_id}")
def doi_ten_thiet_bi(request: Request, device_id: str, du_lieu: dict = Body(...)):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    if sai_csrf(request, phien):
        return loi(403, "CSRF_FAILED", "CSRF token missing or invalid")
    tb = tim_thiet_bi(phien["email"], device_id)
    if tb is None:
        return loi(404, "NOT_FOUND", "Resource not found")
    thua = [k for k in du_lieu if k not in ("name", "version")]
    ten = str(du_lieu.get("name", "")).strip()
    if thua or "version" not in du_lieu or not 1 <= len(ten) <= 64:
        return loi_422([{"field": "name", "issue": "LENGTH"}] if not thua else
                       [{"field": k, "issue": "UNKNOWN_FIELD"} for k in thua])
    if tb["status"] == "REMOVED":
        return loi(409, "CONFLICT", "Device was removed")
    if du_lieu["version"] != tb["version"]:
        return loi(409, "VERSION_CONFLICT", "Resource was modified")
    tb["name"] = ten
    tb["version"] += 1
    ghi_log(request, f"đổi tên thiết bị thành {ten}")
    return xuat_thiet_bi(tb)


@app.post("/api/v1/devices/{device_id}/revoke")
def thu_hoi_thiet_bi(request: Request, device_id: str):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    if sai_csrf(request, phien):
        return loi(403, "CSRF_FAILED", "CSRF token missing or invalid")
    tb = tim_thiet_bi(phien["email"], device_id)
    if tb is None:
        return loi(404, "NOT_FOUND", "Resource not found")
    if tb["status"] != "ACTIVE":
        return loi(409, "CONFLICT", "Device is not active")
    tb["status"] = "REVOKED"
    tb["version"] += 1
    ghi_log(request, f"thu hồi thiết bị {tb['name']}")
    return xuat_thiet_bi(tb)


@app.delete("/api/v1/devices/{device_id}")
def go_thiet_bi(request: Request, device_id: str):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    if sai_csrf(request, phien):
        return loi(403, "CSRF_FAILED", "CSRF token missing or invalid")
    tb = tim_thiet_bi(phien["email"], device_id)
    if tb is None or tb["status"] == "REMOVED":
        return loi(404, "NOT_FOUND", "Resource not found")   # gỡ lần hai cũng 404
    tb["status"] = "REMOVED"
    tb["version"] += 1
    ghi_log(request, f"gỡ thiết bị {tb['name']} (rút lại đồng ý)")
    return Response(status_code=204)


dang_bao_tri = False


# ---- Lệnh khẩn (contract: Command): LOCK, UNLOCK, GRANT_EXTRA_TIME ----

cac_lenh = []       # mới nhất ở cuối


def tao_lenh(device_id, loai, nguon="PARENT", child_request_id=None):
    bay_gio_ = datetime.now(timezone.utc)
    het_han = bay_gio_ + (timedelta(minutes=10) if loai in ("LOCK", "UNLOCK") else timedelta(hours=12))
    lenh = {"id": str(uuid.uuid4()), "device_id": device_id, "type": loai,
            "grant_minutes": 15 if loai == "GRANT_EXTRA_TIME" else None,
            "seq": len(cac_lenh) + 1, "status": "PENDING", "origin": nguon,
            "child_request_id": child_request_id, "created_at": bay_gio(),
            "expires_at": het_han.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "delivered_at": None, "acknowledged_at": None, "completed_at": None, "failure_code": None}
    # Lệnh LOCK/UNLOCK mới thay thế lệnh LOCK/UNLOCK cũ chưa xong
    if loai in ("LOCK", "UNLOCK"):
        for cu in cac_lenh:
            if (cu["device_id"] == device_id and cu["type"] in ("LOCK", "UNLOCK")
                    and cu["status"] in ("PENDING", "DELIVERED", "ACKNOWLEDGED")):
                cu["status"] = "SUPERSEDED"
    cac_lenh.append(lenh)
    return lenh


@app.post("/api/v1/devices/{device_id}/commands")
def gui_lenh(request: Request, device_id: str, du_lieu: dict = Body(...)):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    if sai_csrf(request, phien):
        return loi(403, "CSRF_FAILED", "CSRF token missing or invalid")
    tb = tim_thiet_bi(phien["email"], device_id)
    if tb is None:
        return loi(404, "NOT_FOUND", "Resource not found")
    khoa = request.headers.get("idempotency-key")
    if not khoa:
        return loi(400, "IDEMPOTENCY_KEY_REQUIRED", "Idempotency-Key header required")
    da_dung = khoa_da_dung.get((phien["email"], khoa))
    if da_dung is not None:
        ghi_log(request, f"lệnh {du_lieu.get('type')}: Idempotency-Key đã dùng, không gửi trùng")
        return JSONResponse(status_code=200, content=da_dung["tra_ve"],
                            headers={"Idempotent-Replayed": "true"})
    if set(du_lieu) != {"type"} or du_lieu["type"] not in ("LOCK", "UNLOCK", "GRANT_EXTRA_TIME"):
        return loi_422([{"field": "type", "issue": "INVALID_ENUM"}])
    if tb["status"] != "ACTIVE":
        return loi(409, "CONFLICT", "Device is not active")
    lenh = tao_lenh(device_id, du_lieu["type"])
    khoa_da_dung[(phien["email"], khoa)] = {"than": du_lieu, "tra_ve": lenh}
    ghi_log(request, f"lệnh {lenh['type']} cho {tb['name']} (seq {lenh['seq']})")
    return JSONResponse(status_code=201, content=lenh)


@app.get("/api/v1/devices/{device_id}/commands")
def ds_lenh(request: Request, device_id: str, limit: int = 20):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    if tim_thiet_bi(phien["email"], device_id) is None:
        return loi(404, "NOT_FOUND", "Resource not found")
    ds = [l for l in reversed(cac_lenh) if l["device_id"] == device_id][:max(1, min(limit, 100))]
    return {"items": ds, "next_cursor": None}


# ---- Yêu cầu của trẻ (contract: ChildRequest) ----
# Contract chỉ có 2 loại: ADDITIONAL_TIME (luôn 15 phút) và BLOCKED_SITE (kèm tên miền).

def tao_yeu_cau(child_id, device_id, loai, ten_mien=None, trang_thai="PENDING", phut_truoc=0):
    luc = datetime.now(timezone.utc) - timedelta(minutes=phut_truoc)
    return {"id": str(uuid.uuid4()), "child_id": child_id, "device_id": device_id, "type": loai,
            "domain": ten_mien, "status": trang_thai,
            "created_at": luc.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "decided_at": None, "decision_note": None, "grant_command": None}


_may_an = cac_thiet_bi[0]["id"]
cac_yeu_cau = [
    tao_yeu_cau(_an, _may_an, "ADDITIONAL_TIME", phut_truoc=3),
    tao_yeu_cau(_an, _may_an, "BLOCKED_SITE", "vi.wikipedia.org", phut_truoc=20),
    tao_yeu_cau(_an, _may_an, "ADDITIONAL_TIME", trang_thai="REJECTED", phut_truoc=300),
]
cac_yeu_cau[2].update(decided_at=bay_gio(), decision_note="Hôm nay con dùng nhiều rồi")


def tim_yeu_cau(email, request_id):
    cua_ho = {c["id"] for c in cac_con.get(email, [])}
    for yc in cac_yeu_cau:
        if yc["id"] == request_id and yc["child_id"] in cua_ho:
            return yc
    return None


@app.get("/api/v1/children/{child_id}/requests")
def ds_yeu_cau(request: Request, child_id: str, status: str = "", cursor: str = ""):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    if tim_con(phien["email"], child_id) is None:
        return loi(404, "NOT_FOUND", "Resource not found")
    if status and status not in ("PENDING", "APPROVED", "REJECTED", "EXPIRED"):
        return loi_422([{"field": "status", "issue": "INVALID_ENUM"}])
    if request.headers.get("x-ogk-background") == "1":
        ghi_log(request, "làm mới danh sách yêu cầu (chạy nền)")
    ds = [yc for yc in reversed(cac_yeu_cau)                      # mới nhất trước
          if yc["child_id"] == child_id and (not status or yc["status"] == status)]
    return {"items": ds, "next_cursor": None}


def quyet_dinh(request, request_id, dong_y, du_lieu):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    if sai_csrf(request, phien):
        return loi(403, "CSRF_FAILED", "CSRF token missing or invalid")
    yc = tim_yeu_cau(phien["email"], request_id)
    if yc is None:
        return loi(404, "NOT_FOUND", "Resource not found")
    ghi_chu = (du_lieu or {}).get("note")
    if ghi_chu is not None and (not isinstance(ghi_chu, str) or len(ghi_chu) > 200):
        return loi_422([{"field": "note", "issue": "LENGTH"}])
    if yc["status"] == "EXPIRED":
        return loi(409, "REQUEST_EXPIRED", "Request expired")
    if yc["status"] != "PENDING":
        return loi(409, "REQUEST_ALREADY_RESOLVED", "Request already resolved")
    if dong_y and yc["type"] == "ADDITIONAL_TIME":
        tb = next((t for t in cac_thiet_bi if t["id"] == yc["device_id"]), None)
        if tb is None or tb["status"] != "ACTIVE":
            return loi(409, "TARGET_DEVICE_INACTIVE", "Target device is not active")
        # Đồng ý xin thêm giờ = tạo đúng một lệnh GRANT_EXTRA_TIME 15 phút
        lenh = tao_lenh(yc["device_id"], "GRANT_EXTRA_TIME", "CHILD_REQUEST", yc["id"])
        yc["grant_command"] = {"command_id": lenh["id"], "status": lenh["status"]}
    yc.update(status="APPROVED" if dong_y else "REJECTED", decided_at=bay_gio(),
              decision_note=ghi_chu or None)
    ghi_log(request, f"{'đồng ý' if dong_y else 'từ chối'} yêu cầu {yc['type']}"
                     f"{' ' + yc['domain'] if yc['domain'] else ''}")
    return yc


@app.post("/api/v1/child-requests/{request_id}/approve")
def dong_y_yeu_cau(request: Request, request_id: str, du_lieu: dict = Body(None)):
    return quyet_dinh(request, request_id, True, du_lieu)


@app.post("/api/v1/child-requests/{request_id}/reject")
def tu_choi_yeu_cau(request: Request, request_id: str, du_lieu: dict = Body(None)):
    return quyet_dinh(request, request_id, False, du_lieu)


# ---- Chính sách giờ dùng máy (US3) ----

def chinh_sach_mac_dinh():
    """Phiên bản 1 mặc định theo tài liệu API: 120 phút ngày thường, 180 phút cuối tuần,
    không dùng máy 22:00–06:00, chặn nhóm không phù hợp lứa tuổi, bật SafeSearch."""
    mot_ngay = "0" * 12 + "1" * 32 + "0" * 4      # ô 12 (06:00) đến ô 43 (21:30) được dùng
    return {
        "weekday_quota_min": 120, "weekend_quota_min": 180,
        "schedule_slots": mot_ngay * 7, "safesearch_enabled": True,
        "categories": {"EDUCATION": "ALLOW", "ENTERTAINMENT": "ALLOW",
                       "SOCIAL_NETWORKING": "ALLOW", "GAMING": "ALLOW",
                       "AGE_INAPPROPRIATE": "BLOCK", "UNCLASSIFIED": "ALLOW"},
        "applications": [], "domains": [],
    }


cac_chinh_sach = {}     # child_id -> {"policy_id", "version", "content", "created_at"}
nhat_ky_cs = []         # bản ghi PolicyAuditRecord (B9f), cũ nhất trước


def ghi_nhat_ky_cs(child_id, cs, action, vai_tro, ip, cu, moi, email=None):
    nhat_ky_cs.append({
        "_child_id": child_id, "id": str(uuid.uuid4()), "action": action,
        "policy_id": cs["policy_id"], "device_id": None, "policy_version": cs["version"],
        "actor_user_id": TAI_KHOAN[email]["id"] if email else None,
        "actor_role": vai_tro, "occurred_at": bay_gio(), "source_ip": ip,
        "previous_value": cu, "new_value": moi,
    })

# Tài nguyên luôn được miễn chặn (giống server thật, cũng là tên miền giữ chỗ)
MIEN_CHAN = [
    {"id": str(uuid.uuid4()), "kind": "DOMAIN", "value": "education.example", "include_subdomains": True,
     "purpose": "EDUCATION", "label": "School learning portal (placeholder)"},
    {"id": str(uuid.uuid4()), "kind": "DOMAIN", "value": "emergency.example", "include_subdomains": True,
     "purpose": "EMERGENCY", "label": "Emergency services (placeholder)"},
    {"id": str(uuid.uuid4()), "kind": "DOMAIN", "value": "helpline.example", "include_subdomains": True,
     "purpose": "EMERGENCY", "label": "Child helpline (placeholder)"},
    {"id": str(uuid.uuid4()), "kind": "DOMAIN", "value": "library.example", "include_subdomains": True,
     "purpose": "EDUCATION", "label": "Digital library (placeholder)"},
]
NHOM = ["EDUCATION", "ENTERTAINMENT", "SOCIAL_NETWORKING", "GAMING", "AGE_INAPPROPRIATE", "UNCLASSIFIED"]
MAU_TEN_MIEN = re.compile(r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}$")
MAU_EXE = re.compile(r"^[a-z0-9 ._()-]{1,124}\.exe$")


def lay_chinh_sach(child_id):
    if child_id not in cac_chinh_sach:
        cac_chinh_sach[child_id] = {"policy_id": str(uuid.uuid4()), "version": 1,
                                    "content": chinh_sach_mac_dinh(), "created_at": bay_gio()}
        # Chính sách mặc định do HỆ THỐNG tạo, không có IP (giống server thật)
        ghi_nhat_ky_cs(child_id, cac_chinh_sach[child_id], "POLICY_CREATED", "SYSTEM", None,
                       None, cac_chinh_sach[child_id]["content"])
    return cac_chinh_sach[child_id]


def xuat_chinh_sach(cs):
    return {"policy_id": cs["policy_id"], "scope": "CHILD", "version": cs["version"],
            "content": cs["content"], "warning_thresholds_min": [10, 5, 1],
            "grace_period_sec": 60, "exemptions": MIEN_CHAN, "created_at": cs["created_at"]}


def kiem_tra_noi_dung(nd):
    """Kiểm tra PolicyContent (rút gọn). details[].field là đường dẫn JSON như server."""
    if not isinstance(nd, dict):
        return [{"field": "content", "issue": "REQUIRED"}]
    can = ["weekday_quota_min", "weekend_quota_min", "schedule_slots", "safesearch_enabled",
           "categories", "applications", "domains"]
    loi_ = [{"field": f"content.{k}", "issue": "REQUIRED"} for k in can if k not in nd]
    loi_ += [{"field": f"content.{k}", "issue": "UNKNOWN_FIELD"} for k in nd if k not in can]
    for k in ("weekday_quota_min", "weekend_quota_min"):
        v = nd.get(k)
        if k in nd and (not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= 1440):
            loi_.append({"field": f"content.{k}", "issue": "OUT_OF_RANGE"})
    lich = nd.get("schedule_slots")
    if "schedule_slots" in nd and (not isinstance(lich, str) or len(lich) != 336
                                   or set(lich) - {"0", "1"}):
        loi_.append({"field": "content.schedule_slots", "issue": "INVALID_FORMAT"})
    nhom = nd.get("categories", {})
    if not isinstance(nhom, dict) or set(nhom) != set(NHOM) or set(nhom.values()) - {"ALLOW", "BLOCK"}:
        loi_.append({"field": "content.categories", "issue": "INVALID_FORMAT"})

    # Luật ứng dụng: tên .exe viết thường, không trùng, lý do 1–200 ký tự, không emoji
    da_co = set()
    for i, lu in enumerate(nd.get("applications", [])):
        duong = f"content.applications[{i}]"
        if lu.get("match_type") == "EXE_NAME" and not MAU_EXE.match(str(lu.get("value", ""))):
            loi_.append({"field": f"{duong}.value", "issue": "INVALID_EXE_NAME"})
        khoa = (lu.get("match_type"), lu.get("value"))
        if khoa in da_co:
            loi_.append({"field": f"{duong}.value", "issue": "DUPLICATE"})
        da_co.add(khoa)
        loi_ += kiem_tra_ly_do(lu.get("reason"), duong)

    # Luật tên miền: đúng dạng, không trùng (kể cả vừa cho phép vừa chặn)
    da_co = set()
    for i, lu in enumerate(nd.get("domains", [])):
        duong = f"content.domains[{i}]"
        ten = str(lu.get("domain", ""))
        if not MAU_TEN_MIEN.match(ten) or ten.split(".")[-1].isdigit():
            loi_.append({"field": f"{duong}.domain", "issue": "INVALID_HOSTNAME"})
        if ten in da_co:
            loi_.append({"field": f"{duong}.domain", "issue": "DUPLICATE"})
        da_co.add(ten)
        loi_ += kiem_tra_ly_do(lu.get("reason"), duong)
    return loi_


def kiem_tra_ly_do(ly_do, duong):
    ly_do = str(ly_do or "")
    if not 1 <= len(ly_do) <= 200:
        return [{"field": f"{duong}.reason", "issue": "LENGTH"}]
    if any(ord(c) > 0xFFFF for c in ly_do):       # emoji nằm ngoài BMP
        return [{"field": f"{duong}.reason", "issue": "UNSUPPORTED_CHARACTER"}]
    return []


def so_voi_mien_chan(nd):
    """Chặn ĐÚNG một tài nguyên miễn chặn -> lỗi; chặn rộng bao trùm nó -> chỉ cảnh báo."""
    loi_, canh_bao = [], []
    for i, lu in enumerate(nd.get("domains", [])):
        if lu.get("action") != "BLOCK":
            continue
        for mc in MIEN_CHAN:
            if lu["domain"] == mc["value"]:
                loi_.append({"field": f"content.domains[{i}].domain", "issue": "EXEMPTION_CONFLICT"})
            elif lu.get("include_subdomains") and mc["value"].endswith("." + lu["domain"]):
                canh_bao.append({"code": "EXEMPTION_PRESERVED", "field": f"content.domains[{i}]",
                                 "exemption_label": mc["label"]})
    return loi_, canh_bao


@app.get("/api/v1/children/{child_id}/policy")
def xem_chinh_sach(request: Request, child_id: str):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    if tim_con(phien["email"], child_id) is None:
        return loi(404, "NOT_FOUND", "Resource not found")
    return xuat_chinh_sach(lay_chinh_sach(child_id))


@app.post("/api/v1/children/{child_id}/policy/versions")
def luu_chinh_sach(request: Request, child_id: str, du_lieu: dict = Body(...)):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    if sai_csrf(request, phien):
        return loi(403, "CSRF_FAILED", "CSRF token missing or invalid")
    if tim_con(phien["email"], child_id) is None:
        return loi(404, "NOT_FOUND", "Resource not found")
    thua = [k for k in du_lieu if k not in ("expected_version", "content")]
    chi_tiet = [{"field": k, "issue": "UNKNOWN_FIELD"} for k in thua]
    if "expected_version" not in du_lieu:
        chi_tiet.append({"field": "expected_version", "issue": "REQUIRED"})
    chi_tiet += kiem_tra_noi_dung(du_lieu.get("content"))
    if chi_tiet:
        return loi_422(chi_tiet)

    xung_dot, canh_bao = so_voi_mien_chan(du_lieu["content"])
    if xung_dot:
        tra_ve = loi(422, "EXEMPTION_CONFLICT", "Rule blocks an exempted resource")
        noi_dung = json.loads(tra_ve.body)
        noi_dung["error"]["details"] = xung_dot
        return JSONResponse(status_code=422, content=noi_dung)

    cs = lay_chinh_sach(child_id)
    if du_lieu["expected_version"] != cs["version"]:
        ghi_log(request, f"lưu chính sách: version {du_lieu['expected_version']} cũ "
                         f"(hiện tại {cs['version']}) -> 409")
        tra_ve = loi(409, "VERSION_CONFLICT", "Resource was modified")
        noi_dung = json.loads(tra_ve.body)
        noi_dung["error"]["details"] = [{"field": "expected_version",
                                         "context": {"current_version": cs["version"]}}]
        return JSONResponse(status_code=409, content=noi_dung)

    noi_dung_cu = cs["content"]
    cs.update(version=cs["version"] + 1, content=du_lieu["content"], created_at=bay_gio())
    # Nhật ký: ai (phụ huynh), lúc nào, IP nào, giá trị cũ và mới (đề F4)
    ghi_nhat_ky_cs(child_id, cs, "POLICY_PUBLISHED", "PARENT", ip_nguoi_dung(request),
                   noi_dung_cu, cs["content"], phien["email"])
    nd = cs["content"]
    ghi_log(request, f"lưu chính sách phiên bản {cs['version']}: ngày thường "
                     f"{nd['weekday_quota_min']} phút, cuối tuần {nd['weekend_quota_min']} phút, "
                     f"{nd['schedule_slots'].count('1')}/336 ô được dùng, "
                     f"{len(nd['applications'])} luật ứng dụng, {len(nd['domains'])} luật tên miền")
    return JSONResponse(status_code=201, content={
        "policy": xuat_chinh_sach(cs), "warnings": canh_bao,
        "affected_devices": [{"device_id": tb["id"], "effective_revision": cs["version"]}
                             for tb in cac_thiet_bi if tb["child_id"] == child_id
                             and tb["status"] == "ACTIVE"],
    })


@app.get("/api/v1/children/{child_id}/policy-history")
def lich_su_chinh_sach(request: Request, child_id: str, limit: int = 50, cursor: str = ""):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    if tim_con(phien["email"], child_id) is None:
        return loi(404, "NOT_FOUND", "Resource not found")
    if not 1 <= limit <= 100:
        return loi_422([{"field": "limit", "issue": "OUT_OF_RANGE"}])
    lay_chinh_sach(child_id)          # trẻ chưa có chính sách thì tạo mặc định (có bản ghi POLICY_CREATED)
    try:
        bat_dau = int(base64.urlsafe_b64decode(cursor.encode()).decode()) if cursor else 0
    except ValueError:
        return loi(400, "INVALID_CURSOR", "Invalid cursor")
    ds = [{k: v for k, v in r.items() if not k.startswith("_")}
          for r in reversed(nhat_ky_cs) if r["_child_id"] == child_id]     # mới nhất trước
    trang = ds[bat_dau:bat_dau + limit]
    ke_tiep = bat_dau + limit
    return {"items": trang, "next_cursor": base64.urlsafe_b64encode(str(ke_tiep).encode()).decode()
            if ke_tiep < len(ds) else None}


# ==== Báo cáo (B9e, F3): số liệu GIẢ nhưng cố định theo (trẻ, ngày) để tải lại vẫn ra cùng số ====

UNG_DUNG_MAU = ["chrome.exe", "minecraft.exe", "word.exe", "scratch.exe", "zoom.exe", "roblox.exe",
                "msedge.exe", "excel.exe", "teams.exe", "spotify.exe", "geogebra.exe", "notepad.exe",
                # giống máy thật: agent ghi cả Tray (ogktray.exe) và vài tiến trình nền, driver
                "ogktray.exe", "rtkauduservice64.exe", "brlogrx.exe"]
TEN_MIEN_MAU = ["youtube.com", "google.com", "wikipedia.org", "olm.vn", "scratch.mit.edu",
                "facebook.com", "hocmai.vn", "tiktok.com", "zing.vn", "khanacademy.org", "roblox.com",
                "github.com"]


def so_gia(*khoa):
    """Số 0..1 cố định cho cùng một bộ khóa (thay cho random, để mỗi lần tải lại không đổi)."""
    h = hashlib.sha256("|".join(map(str, khoa)).encode()).digest()
    return int.from_bytes(h[:4], "big") / 2**32


def doc_ngay_bao_cao(request, can_period=False):
    """Kiểm tra from/to (và period). Trả (from, to, period, None) hoặc (.., .., .., trả_về_lỗi)."""
    q = request.query_params
    chi_tiet = []
    ngay = {}
    for ten in ("from", "to"):
        try:
            ngay[ten] = date.fromisoformat(q.get(ten, ""))
        except ValueError:
            chi_tiet.append({"field": ten, "issue": "REQUIRED" if not q.get(ten) else "INVALID_FORMAT"})
    period = q.get("period")
    if can_period and period not in ("daily", "weekly"):
        chi_tiet.append({"field": "period", "issue": "INVALID_ENUM"})
    if not chi_tiet:
        if ngay["to"] < ngay["from"]:
            chi_tiet.append({"field": "to", "issue": "BEFORE_FROM"})
        elif (ngay["to"] - ngay["from"]).days + 1 > 92:
            chi_tiet.append({"field": "to", "issue": "RANGE_TOO_LONG"})
    if chi_tiet:
        return None, None, None, loi_422(chi_tiet)
    return ngay["from"], ngay["to"], period, None


def mo_bao_cao(request, child_id, can_period=False):
    """Phần chung của 4 route báo cáo: đăng nhập, quyền, ngày. Trả (con, tu, den, period, lỗi)."""
    ma, phien = lay_phien(request)
    if ma is None:
        return None, None, None, None, loi(401, phien, "Not authenticated")
    con = tim_con(phien["email"], child_id)
    if con is None:
        return None, None, None, None, loi(404, "NOT_FOUND", "Resource not found")
    tu, den, period, loi_ngay = doc_ngay_bao_cao(request, can_period)
    return con, tu, den, period, loi_ngay


def cac_ngay(tu, den):
    return [tu + timedelta(days=i) for i in range((den - tu).days + 1)]


def may_cua_con(child_id):
    """Máy có số liệu: đang hoạt động hoặc đã thu hồi (máy thu hồi vẫn còn số liệu cũ)."""
    return [tb for tb in cac_thiet_bi if tb["child_id"] == child_id
            and tb["status"] in ("ACTIVE", "REVOKED")]


def phut_dung(child_id, device_id, ngay):
    """Số giây máy đã dùng trong ngày (giả). Ngày tương lai hoặc đã bị xóa dữ liệu thì 0."""
    if ngay > date.today() or da_xoa(child_id, ngay):
        return 0
    # Máy chính (đang online) 0..150 phút; máy phụ dùng ít hơn, 0..40 phút
    toi_da = 150 if any(tb["id"] == device_id and tb["_online"] for tb in cac_thiet_bi) else 40
    return int(so_gia("dung", device_id, ngay) * toi_da) * 60


@app.get("/api/v1/children/{child_id}/reports/screen-time")
def bao_cao_thoi_luong(request: Request, child_id: str):
    con, tu, den, period, loi_ = mo_bao_cao(request, child_id, can_period=True)
    if loi_:
        return loi_
    may = may_cua_con(child_id)
    nd = lay_chinh_sach(child_id)["content"]
    rows = []
    if period == "daily":
        for ngay in cac_ngay(tu, den):
            # giống server: chỉ hôm nay có quota_sec (server không lưu lịch sử hạn mức)
            han = ((nd["weekend_quota_min"] if ngay.weekday() >= 5 else nd["weekday_quota_min"]) * 60
                   if ngay == date.today() else None)
            per = [{"device_id": tb["id"], "used_sec": phut_dung(child_id, tb["id"], ngay),
                    "quota_sec": han} for tb in may]
            ly_do = ly_do_khong_co(child_id, ngay)
            tong = sum(p["used_sec"] for p in per)
            rows.append({"bucket_start": ngay.isoformat(), "per_device": per, "sum_of_devices_sec": tong,
                         "status": "UNAVAILABLE" if ly_do else ("DATA" if tong else "EMPTY"),
                         "unavailable_reason": ly_do, "days_in_range": 1})
    else:   # weekly: mỗi dòng bắt đầu từ thứ Hai, chỉ cộng các ngày nằm trong [from, to]
        dau = tu - timedelta(days=tu.weekday())
        while dau <= den:
            ngay_tuan = [d for d in cac_ngay(dau, dau + timedelta(days=6)) if tu <= d <= den]
            per = [{"device_id": tb["id"],
                    "used_sec": sum(phut_dung(child_id, tb["id"], d) for d in ngay_tuan),
                    "quota_sec": None} for tb in may]
            ly_do = [ly_do_khong_co(child_id, d) for d in ngay_tuan]
            tong = sum(p["used_sec"] for p in per)
            mat_het = all(ly_do)
            rows.append({"bucket_start": dau.isoformat(), "per_device": per, "sum_of_devices_sec": tong,
                         "status": "UNAVAILABLE" if mat_het else ("DATA" if tong else "EMPTY"),
                         "unavailable_reason": ("RETENTION" if "RETENTION" in ly_do else "DELETED") if mat_het else None,
                         "days_in_range": len(ngay_tuan)})
            dau += timedelta(days=7)
    return {"child_id": child_id, "period": period, "from": tu.isoformat(), "to": den.isoformat(),
            "time_zone": con["time_zone"], "rows": rows,
            "notes": ["SUM_COUNTS_SIMULTANEOUS_USE_TWICE"] if len(may) > 1 else [],
            "unavailable_days": ngay_khong_co(child_id, tu, den)}


def cong_theo_ten(child_id, tu, den, danh_sach, loai, he_so):
    """Cộng số liệu giả của từng tên trong khoảng ngày, bỏ ngày đã xóa dữ liệu, lấy top 10."""
    if not may_cua_con(child_id):
        return []
    tong = {}
    for ngay in cac_ngay(tu, min(den, date.today())):
        if da_xoa(child_id, ngay):
            continue
        for ten in danh_sach:
            tong[ten] = tong.get(ten, 0) + int(so_gia(loai, child_id, ten, ngay) ** 2 * he_so)
    return sorted([(ten, so) for ten, so in tong.items() if so > 0], key=lambda x: -x[1])[:10]


@app.get("/api/v1/children/{child_id}/reports/top-applications")
def bao_cao_ung_dung(request: Request, child_id: str):
    con, tu, den, _, loi_ = mo_bao_cao(request, child_id)
    if loi_:
        return loi_
    top = cong_theo_ten(child_id, tu, den, UNG_DUNG_MAU, "app", 3600)
    return {"metric": "APPLICATION_RUNNING_TIME_SEC",
            "items": [{"application": ten, "running_time_sec": so,
                       "launches": max(1, so // 1500)} for ten, so in top],
            "unavailable_days": ngay_khong_co(child_id, tu, den)}


@app.get("/api/v1/children/{child_id}/reports/top-domains")
def bao_cao_ten_mien(request: Request, child_id: str):
    con, tu, den, _, loi_ = mo_bao_cao(request, child_id)
    if loi_:
        return loi_
    top = cong_theo_ten(child_id, tu, den, TEN_MIEN_MAU, "dns", 60)
    return {"metric": "DNS_LOOKUP_COUNT",
            "items": [{"domain": ten, "lookups": so} for ten, so in top],
            "unavailable_days": ngay_khong_co(child_id, tu, den)}


@app.get("/api/v1/children/{child_id}/reports/blocked-counts")
def bao_cao_bi_chan(request: Request, child_id: str):
    con, tu, den, _, loi_ = mo_bao_cao(request, child_id)
    if loi_:
        return loi_
    co_may = bool(may_cua_con(child_id))
    rows = []
    for ngay in cac_ngay(tu, den):
        ly_do = ly_do_khong_co(child_id, ngay)
        co_so = co_may and ngay <= date.today() and not ly_do
        a = int(so_gia("ca", child_id, ngay) * 5) if co_so else 0
        b = int(so_gia("cd", child_id, ngay) * 9) if co_so else 0
        rows.append({"date": ngay.isoformat(), "blocked_app_events": a, "blocked_domain_events": b,
                     "status": "UNAVAILABLE" if ly_do else ("DATA" if a or b else "EMPTY"),
                     "unavailable_reason": ly_do})
    return {"rows": rows, "unavailable_days": ngay_khong_co(child_id, tu, den), "totals": {
        "blocked_app_events": sum(r["blocked_app_events"] for r in rows),
        "blocked_domain_events": sum(r["blocked_domain_events"] for r in rows)}}


def ly_do_khong_co(child_id, ngay):
    """Giống server (Contract Pack v1.9.0): 'RETENTION' nếu quá 90 ngày, 'DELETED' nếu đã xóa, None nếu còn."""
    if ngay < date.today() - timedelta(days=90):
        return "RETENTION"
    return "DELETED" if da_xoa(child_id, ngay) else None


def ngay_khong_co(child_id, tu, den):
    return [{"date": d.isoformat(), "reason": ly_do_khong_co(child_id, d)}
            for d in cac_ngay(tu, den) if ly_do_khong_co(child_id, d)]


def da_xoa(child_id, ngay):
    """Ngày này của trẻ đã bị phụ huynh xóa dữ liệu chưa: có yêu cầu xóa nào phủ ngày đó."""
    for yc in cac_yeu_cau_xoa:
        if yc["child_id"] != child_id:
            continue
        tu = date.fromisoformat(yc["range_start"][:10]) if yc["range_start"] else date.min
        den = date.fromisoformat(yc["range_end"][:10]) if yc["range_end"] else \
            date.fromisoformat(yc["created_at"][:10])
        if tu <= ngay <= den:
            return True
    return False


# ==== Xóa dữ liệu hoạt động của trẻ (B9g, F3): xóa trên server + gửi lệnh xóa bộ đệm tới từng máy ====

cac_yeu_cau_xoa = []     # DeletionRequest, cũ nhất trước


def doc_thoi_diem(chuoi):
    try:
        return datetime.fromisoformat(chuoi.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None


@app.post("/api/v1/children/{child_id}/activity-deletions")
def tao_yeu_cau_xoa(request: Request, child_id: str, du_lieu: dict = Body(default={})):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    if sai_csrf(request, phien):
        return loi(403, "CSRF_FAILED", "CSRF token missing or invalid")
    if tim_con(phien["email"], child_id) is None:
        return loi(404, "NOT_FOUND", "Resource not found")
    khoa = request.headers.get("idempotency-key")
    if not khoa:
        return loi(400, "IDEMPOTENCY_KEY_REQUIRED", "Idempotency-Key header required")
    da_dung = khoa_da_dung.get((phien["email"], khoa))
    if da_dung is not None:
        if da_dung["than"] != du_lieu:
            return loi(422, "IDEMPOTENCY_KEY_REUSED", "Key reused with different body")
        ghi_log(request, f"Idempotency-Key {khoa[:8]}… đã dùng: trả lại yêu cầu xóa cũ, không xóa lần nữa")
        return JSONResponse(status_code=200, content=da_dung["tra_ve"],
                            headers={"Idempotent-Replayed": "true"})

    # Giống server (DeletionRequestCreate): không gửi gì = xóa toàn bộ; chỉ range_end = từ đầu tới mốc đó;
    # chỉ range_start = từ mốc đó tới bây giờ; range_end được sớm hơn đồng hồ server tối đa 5 phút
    chi_tiet = [{"field": k, "issue": "UNKNOWN_FIELD"} for k in du_lieu
                if k not in ("range_start", "range_end")]
    tu, den = du_lieu.get("range_start"), du_lieu.get("range_end")
    bay_gio_utc = datetime.now(timezone.utc)
    t1 = doc_thoi_diem(tu) if tu is not None else None
    t2 = doc_thoi_diem(den) if den is not None else None
    if (tu is not None and t1 is None) or (den is not None and t2 is None):
        chi_tiet.append({"field": "range_start" if t1 is None and tu is not None else "range_end",
                         "issue": "INVALID_FORMAT"})
    elif t2 is not None and t2 > bay_gio_utc + timedelta(minutes=5):
        chi_tiet.append({"field": "range_end", "issue": "IN_FUTURE"})
    elif t1 is not None and t1 >= (t2 or bay_gio_utc):
        chi_tiet.append({"field": "range_start", "issue": "INVALID_RANGE"})
    if chi_tiet:
        return loi_422(chi_tiet)

    yc = {"id": str(uuid.uuid4()), "child_id": child_id, "range_start": tu, "range_end": den,
          "server_status": "COMPLETED", "server_completed_at": bay_gio(),   # API giả xóa xong ngay
          "devices": [{"device_id": tb["id"], "status": "PENDING", "confirmed_at": None}
                      for tb in cac_thiet_bi if tb["child_id"] == child_id and tb["status"] == "ACTIVE"],
          "created_at": bay_gio()}
    cac_yeu_cau_xoa.append(yc)
    khoa_da_dung[(phien["email"], khoa)] = {"than": du_lieu, "tra_ve": yc}
    ghi_log(request, f"yêu cầu xóa dữ liệu của trẻ {child_id[:8]}… ({'toàn bộ' if tu is None else 'một khoảng'}), "
                     f"{len(yc['devices'])} máy cần xác nhận")
    return JSONResponse(status_code=202, content=yc)


@app.get("/api/v1/children/{child_id}/activity-deletions")
def ds_yeu_cau_xoa(request: Request, child_id: str, limit: int = 50, cursor: str = ""):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    if tim_con(phien["email"], child_id) is None:
        return loi(404, "NOT_FOUND", "Resource not found")
    ds = [yc for yc in reversed(cac_yeu_cau_xoa) if yc["child_id"] == child_id]   # mới nhất trước
    return {"items": ds[:limit], "next_cursor": None}


@app.get("/api/v1/activity-deletions/{deletion_id}")
def xem_yeu_cau_xoa(request: Request, deletion_id: str):
    ma, phien = lay_phien(request)
    if ma is None:
        return loi(401, phien, "Not authenticated")
    for yc in cac_yeu_cau_xoa:
        if yc["id"] == deletion_id and tim_con(phien["email"], yc["child_id"]) is not None:
            return yc
    return loi(404, "NOT_FOUND", "Resource not found")


@app.get("/api/v1/health/ready")
def san_sang():
    if dang_bao_tri:
        return JSONResponse(status_code=503, content={"status": "unavailable"})
    return {"status": "ok"}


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


@app.get("/test/tao-yeu-cau")
def test_tao_yeu_cau(loai: str = "ADDITIONAL_TIME", ten_mien: str = "scratch.mit.edu"):
    # Giả lập bé An gửi yêu cầu từ Tray: ?loai=BLOCKED_SITE&ten_mien=... để báo chặn nhầm
    yc = tao_yeu_cau(_an, _may_an, loai, ten_mien if loai == "BLOCKED_SITE" else None)
    cac_yeu_cau.append(yc)
    return yc


@app.get("/test/lenh-xong")
def test_lenh_xong():
    # Giả lập máy của con đã nhận và làm xong mọi lệnh đang chờ
    so = 0
    for l in cac_lenh:
        if l["status"] in ("PENDING", "DELIVERED", "ACKNOWLEDGED"):
            l.update(status="EXECUTED", delivered_at=bay_gio(), acknowledged_at=bay_gio(),
                     completed_at=bay_gio())
            so += 1
    for yc in cac_yeu_cau:
        if yc["grant_command"]:
            l = next(x for x in cac_lenh if x["id"] == yc["grant_command"]["command_id"])
            yc["grant_command"]["status"] = l["status"]
    return {"da_xong": so}


@app.get("/test/het-han-yeu-cau")
def test_het_han_yeu_cau():
    # Mọi yêu cầu đang chờ chuyển sang hết hạn (thử lỗi 409 REQUEST_EXPIRED)
    so = 0
    for yc in cac_yeu_cau:
        if yc["status"] == "PENDING":
            yc["status"] = "EXPIRED"
            so += 1
    return {"da_het_han": so}


@app.get("/test/bao-tri")
def test_bao_tri():
    # Bật/tắt trạng thái bảo trì: /health/ready trả 503
    global dang_bao_tri
    dang_bao_tri = not dang_bao_tri
    return {"dang_bao_tri": dang_bao_tri}


@app.get("/test/xac-nhan-xoa")
def test_xac_nhan_xoa():
    # Giả lập agent trên các máy đã xóa xong bộ đệm và báo lại (PENDING/DELIVERED -> CONFIRMED)
    so = 0
    for yc in cac_yeu_cau_xoa:
        for m in yc["devices"]:
            if m["status"] in ("PENDING", "DELIVERED"):
                m.update(status="CONFIRMED", confirmed_at=bay_gio())
                so += 1
    return {"so_may_da_xac_nhan": so}


@app.get("/test/doi-online")
def test_doi_online():
    # Đảo online/offline của mọi thiết bị đang ACTIVE (để xem Dashboard tự làm mới)
    for tb in cac_thiet_bi:
        if tb["status"] == "ACTIVE":
            tb["_online"] = not tb["_online"]
    return {tb["name"]: tb["_online"] for tb in cac_thiet_bi if tb["status"] == "ACTIVE"}


@app.get("/test/ma-ngan")
def test_ma_ngan(giay: int = 30):
    # Mã tạo sau lệnh này chỉ có hạn vài giây, để xem đồng hồ đếm về 0
    global HAN_MA_GIAY
    HAN_MA_GIAY = giay
    return {"han_ma_moi_giay": giay}


@app.get("/test/xoa-ma")
def test_xoa_ma():
    # Xóa hết mã chưa dùng (để thử lại sau khi chạm giới hạn 3 mã)
    cac_ma.clear()
    return {"da_xoa_ma": True}


@app.get("/test/gioi-han-ip")
def test_gioi_han_ip():
    # Giả lập đã thử 20 lần trong 15 phút: lần đăng nhập kế tiếp nhận 429
    lan_thu_ip["127.0.0.1"] = [time.monotonic() - IP_CUA_SO_GIAY + 30] * IP_TOI_DA
    return {"127.0.0.1": "bị giới hạn khoảng 30 giây"}


@app.get("/test/cham-lan-sau")
def test_cham_lan_sau():
    # Lần tạo hồ sơ kế tiếp: server vẫn tạo, nhưng trả lời sau 12 giây (Dashboard chờ tối đa 10)
    global cham_lan_sau
    cham_lan_sau = True
    return {"lan_tao_ke_tiep": "trả lời chậm 12 giây"}


if __name__ == "__main__":
    uvicorn.run(app, host=DIA_CHI, port=CONG)