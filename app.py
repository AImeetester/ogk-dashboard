# OGK Dashboard - trang web dành cho phụ huynh của OpenGuard Kids
# Người viết: Nguyễn Ngọc Phương Vy
# Bước B2a: khung app (FastAPI + Jinja2) và trang đăng nhập. Chưa gọi API thật.

from pathlib import Path

import uvicorn
from fastapi import FastAPI, Form, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

DIA_CHI = "127.0.0.1"   # chỉ máy này mở được; lên VPS thì nginx đứng trước
CONG = 8001
THU_MUC = Path(__file__).parent

# Tắt trang /docs: đây là trang web cho phụ huynh, không phải API công khai
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=THU_MUC / "static"), name="static")
templates = Jinja2Templates(directory=THU_MUC / "templates")


@app.get("/")
def trang_chu():
    # Chưa có phiên đăng nhập (B2b) nên luôn chuyển về trang đăng nhập
    return RedirectResponse("/login", status_code=303)


@app.get("/login")
def xem_trang_dang_nhap(request: Request):
    return templates.TemplateResponse(
        request, "login.html", {"thong_bao": None, "email": ""}
    )


@app.post("/login")
def nhan_form_dang_nhap(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
):
    # B2a: chỉ kiểm tra form đi được từ trình duyệt tới app.
    # B2b mới gửi email + mật khẩu sang API của Sang.
    # Không bao giờ in mật khẩu ra log hay đưa lại vào trang.
    email = email.strip()
    if not email or not password:
        thong_bao = "Vui lòng nhập email và mật khẩu."
    else:
        thong_bao = f"Đã nhận form của {email}. Bước B2b mới gửi sang API."
    return templates.TemplateResponse(
        request, "login.html", {"thong_bao": thong_bao, "email": email}
    )


if __name__ == "__main__":
    uvicorn.run(app, host=DIA_CHI, port=CONG)
