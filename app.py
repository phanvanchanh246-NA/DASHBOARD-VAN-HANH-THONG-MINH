"""
TRUNG TÂM VẬN HÀNH - KINH DOANH — GHN
Dashboard Streamlit: Vận hành · Kinh doanh · Năng suất & Lương · KPI · AI cố vấn

Chạy local:
    pip install -r requirements.txt
    streamlit run app.py

Chạy trên Render:
    streamlit run app.py --server.port $PORT --server.address 0.0.0.0 --server.headless true

Biến môi trường (KHÔNG fix cứng key vào code):
    ANTHROPIC_API_KEY   — khóa Claude (Anthropic). Có khóa này thì app ưu tiên dùng Claude
    ANTHROPIC_MODEL     — mô hình Claude (mặc định claude-opus-5-5; đổi sang claude-sonnet-5-5 để rẻ hơn)
    AI_PROVIDER         — auto (mặc định) | claude | gemini: AI nào được ưu tiên; lỗi thì tự chuyển sang AI còn lại
    GEMINI_API_KEY      — khóa Google Gemini (dự phòng hoặc dùng riêng)
    TELEGRAM_TOKEN      — token bot Telegram (tùy chọn)
    TELEGRAM_CHAT_ID    — id nhóm nhận báo cáo (tùy chọn)
    TELEGRAM_API_BASE   — máy chủ Telegram API (mặc định https://api.telegram.org; chỉ đổi khi test)
    GTALK_OA_TOKEN      — "username:password" của OA GTalk (tùy chọn)
    GTALK_CHANNELS      — các nhóm GTalk nhận tin, JSON {"Tên nhóm": "channelId"} hoặc "Tên=channelId;Tên2=id2"
    GTALK_API_BASE      — mặc định https://mbff.ghn.vn (thật); thử trước ở https://test-api.mbff.ghn.tech
    ADMIN_ID            — tên đăng nhập tài khoản quản trị (mặc định: 3032156)
    AUTH_SECRET         — khóa ký cookie ghi nhớ đăng nhập (nên đặt; nếu không thì suy ra từ ADMIN_PASS/USER_PASS)
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html as html_lib
import io
import json
import os
import re
import threading
import time
import unicodedata
from collections import Counter
import warnings
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from functools import lru_cache

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import plotly.io as pio
import requests
from PIL import Image, ImageDraw, ImageFont
from streamlit.runtime.scriptrunner import add_script_run_ctx, get_script_run_ctx
import streamlit as st
from plotly.subplots import make_subplots

try:
    import anthropic
    ANTHROPIC_AVAILABLE = True
except ImportError:
    ANTHROPIC_AVAILABLE = False

try:
    from google import genai
    from google.genai import types as genai_types
    GENAI_AVAILABLE = True
except ImportError:
    GENAI_AVAILABLE = False


# ═══════════════════════════════════════════════════════════════════════
# 0. CẤU HÌNH TRANG
# ═══════════════════════════════════════════════════════════════════════
_APP_ICON = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "icon-192.png")
st.set_page_config(
    page_title="Trung Tâm Vận Hành - Kinh Doanh — GHN",
    page_icon=_APP_ICON if os.path.exists(_APP_ICON) else "🚀",
    layout="wide",
    initial_sidebar_state="auto",   # máy tính: mở menu bên trái; điện thoại: thu gọn
)

# ── Bảng màu chuẩn theo yêu cầu ────────────────────────────────────────
PRIMARY = "#0077B6"   # Xanh da trời đậm — tiêu đề
ACCENT = "#FF8C00"    # Cam — nút bấm, số liệu nổi bật
SUCCESS = "#28A745"   # Xanh lá — tăng trưởng, vượt KPI
DANGER = "#DC3545"    # Đỏ — giảm, không đạt KPI
BG = "#FFFFFF"        # Trắng — nền
TEXT = "#212529"
MUTED = "#6C757D"
LINE = "#E9ECEF"
PRIMARY_SOFT = "#CFE8F5"

# ── Màu chuỗi dữ liệu (nhóm / danh mục) ─────────────────────────────────
# Thứ tự cố định, không xoay vòng. Đã chạy bộ kiểm tra màu (validate_palette): 6 màu cạnh nhau tách rõ kể cả với
# người mù màu (ΔE CVD thấp nhất 12,6; mắt thường 26,3). Xanh lá / đỏ / cam trạng thái (SUCCESS,
# DANGER, ACCENT) dành cho đạt / không đạt / cảnh báo, không dùng làm màu chuỗi.
CAT = ["#257DE0", "#F47230", "#00B894", "#6A4CE2", "#F2A600", "#E24D8B"]   # xanh dương · cam · ngọc · tím · vàng · hồng
# Mỗi bưu cục một màu CỐ ĐỊNH ở mọi biểu đồ (lọc bưu cục khác cũng không đổi màu): 3 màu đầu của CAT.
BC_COLOR: dict[str, str] = {}


def mau_bc(name) -> str | None:
    """Màu cố định của bưu cục có trong `name` (vd. '(QBI) Phong Nha', '(QBI) Phong Nha (dự báo)'); None nếu
    không phải tên bưu cục."""
    n = norm(str(name or ""))
    if not n or not BC_COLOR:
        return None
    if n in BC_COLOR:
        return BC_COLOR[n]
    for k, c in sorted(BC_COLOR.items(), key=lambda kv: -len(kv[0])):
        ten = re.sub(r"^qbi ", "", k)           # tên không kèm mã vùng: 'Phong Nha (thực)'
        if k in n or re.search(rf"(^| ){re.escape(ten)}( |$)", n):
            return c
    return None


def _to_mau_bc(fig) -> None:
    """Tô lại theo màu cố định mọi đường / cột mang tên bưu cục (đường, điểm, chữ cùng màu)."""
    for tr in fig.data:
        if tr.type not in ("scatter", "bar"):
            continue
        c = mau_bc(tr.name) or mau_bc(getattr(tr, "legendgroup", None))
        if not c:
            continue
        if tr.type == "scatter":
            tr.line.color = c
        mk = tr.marker.color
        if mk is None or isinstance(mk, str):
            tr.marker.color = c
        tf = tr.textfont.color if tr.textfont else None
        if isinstance(tf, str):
            tr.textfont.color = c

# ── Khóa API lấy từ biến môi trường ────────────────────────────────────
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "").strip()
CLAUDE_MODEL = os.environ.get("ANTHROPIC_MODEL", "").strip() or "claude-opus-5-5"
CLAUDE_EFFORT = (os.environ.get("ANTHROPIC_EFFORT", "").strip().lower()
                 if os.environ.get("ANTHROPIC_EFFORT", "").strip().lower() in ("low", "medium", "high", "xhigh", "max")
                 else "medium")
AI_PROVIDER = os.environ.get("AI_PROVIDER", "auto").strip().lower()
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
TELEGRAM_API_BASE = os.environ.get("TELEGRAM_API_BASE", "https://api.telegram.org").strip().rstrip("/")
GTALK_OA_TOKEN = os.environ.get("GTALK_OA_TOKEN", "").strip()
GTALK_API_BASE = os.environ.get("GTALK_API_BASE", "https://mbff.ghn.vn").strip().rstrip("/")
GTALK_CHANNELS_RAW = os.environ.get("GTALK_CHANNELS", "").strip()
ADMIN_ID = os.environ.get("ADMIN_ID", "3032156").strip().upper()
ADMIN_PASS = os.environ.get("ADMIN_PASS", "ghn@admin").strip()
USER_PASS = os.environ.get("USER_PASS", "ghn@user").strip()

GEMINI_MODEL = "gemini-3.6-flash"
# Mô hình dự phòng khi mô hình chính quá tải/hết quota (để trống để tắt). Có thể đổi bằng biến môi trường.
GEMINI_FALLBACK_MODEL = os.environ.get("GEMINI_FALLBACK_MODEL", "gemini-2.5-flash").strip()
CACHE_TTL = 300
# Bỏ các nút của Plotly (zoom, kéo, chụp ảnh...), chỉ giữ nút phóng to toàn màn hình của Streamlit
# (nút này nằm chung thanh công cụ nên không tắt hẳn thanh được).
PLOTLY_CONFIG = {"displaylogo": False, "modeBarButtonsToRemove": [
    "zoom2d", "pan2d", "select2d", "lasso2d", "zoomIn2d", "zoomOut2d", "autoScale2d", "resetScale2d",
    "toImage", "hoverClosestCartesian", "hoverCompareCartesian", "toggleSpikelines",
    "hoverClosestPie", "hoverClosestGl2d", "resetViews", "toggleHover", "sendDataToCloud"],
    # Chạm/kéo/cuộn/bấm đúp vào biểu đồ không làm đổi khung nhìn (trục cố định ở template "ghn").
    "scrollZoom": False, "doubleClick": False, "showAxisDragHandles": False}


def fmt_ky(a, b) -> str:
    """Khoảng thời gian ngắn gọn: '05/11/2026' hoặc '01/11 – 05/11/2026'."""
    a, b = pd.to_datetime(a), pd.to_datetime(b)
    if a.normalize() == b.normalize():
        return f"Ngày {b:%d/%m/%Y}"
    return f"{a:%d/%m}{'' if a.year == b.year else f'/{a.year}'} – {b:%d/%m/%Y}"


def _fig_dates(fig):
    """Ngày nhỏ nhất, lớn nhất trên trục ngày của biểu đồ (None nếu biểu đồ không theo ngày)."""
    lo = hi = None
    for tr in fig.data:
        for vals in (getattr(tr, "x", None), getattr(tr, "y", None)):
            if vals is None or len(vals) == 0:
                continue
            arr = np.asarray(vals)
            if arr.dtype.kind != "M" and not (arr.dtype.kind == "O" and isinstance(arr[0], (pd.Timestamp, datetime))):
                continue
            d = pd.to_datetime(pd.Series(arr), errors="coerce").dropna()
            if not d.empty:
                lo = d.min() if lo is None else min(lo, d.min())
                hi = d.max() if hi is None else max(hi, d.max())
    return (lo, hi) if lo is not None else None


def _x_is_date(fig) -> bool:
    """Trục ngang là trục ngày (có ít nhất một đường/cột vẽ theo ngày trên trục x)."""
    for tr in fig.data:
        x = getattr(tr, "x", None)
        if x is not None and len(x) and getattr(tr, "orientation", None) != "h":
            arr = np.asarray(x)
            if arr.dtype.kind == "M" or (arr.dtype.kind == "O" and isinstance(arr[0], (pd.Timestamp, datetime))):
                return True
    return False


def _data_dates(fig) -> list:
    """Các ngày THỰC SỰ có số liệu trên trục ngang (bỏ đường tham chiếu như KPI/ngưỡng: hoverinfo='skip',
    và bỏ điểm trống). Dùng làm nhãn trục: ngày không có dữ liệu thì không ghi nhãn."""
    out = set()
    for tr in fig.data:
        x = getattr(tr, "x", None)
        if x is None or not len(x) or getattr(tr, "orientation", None) == "h" or getattr(tr, "hoverinfo", None) == "skip":
            continue
        xs = pd.to_datetime(pd.Series(np.asarray(x)), errors="coerce")
        y = getattr(tr, "y", None)
        ys = pd.to_numeric(pd.Series(np.asarray(y) if y is not None else [np.nan] * len(xs)), errors="coerce")
        if len(ys) != len(xs):
            continue
        out |= set(xs[ys.notna().values & xs.notna().values].dt.normalize())
    return sorted(out)


def _zoom_lines(fig) -> None:
    """Biểu đồ CHỈ có đường (không có cột) và chưa đặt khung trục: trục tung phóng theo dữ liệu (kèm đường
    KPI / ngưỡng), không ép từ 0. Biểu đồ cột vẫn giữ trục từ 0 (template)."""
    if not fig.data or any(t.type != "scatter" for t in fig.data):
        return
    if fig.layout.yaxis.range is not None or "yaxis2" in fig.layout.to_plotly_json():
        return      # đã đặt khung trục, hoặc biểu đồ nhiều ô (tự đặt khung từng ô)
    ys = []
    for t in fig.data:
        if t.y is not None:
            ys += list(t.y)
    for sh in fig.layout.shapes or []:
        if sh.y0 is not None and sh.yref in (None, "y"):
            ys.append(sh.y0)
    pct = (fig.layout.yaxis.ticksuffix or "") == "%"
    r = zoom_range(ys, pct)
    if r:
        fig.update_yaxes(range=r)


def _tach_nhan(fig) -> None:
    """Xếp nhãn số của biểu đồ ĐƯỜNG cho khỏi đè lên nhau (áp dụng chung khi vẽ mọi biểu đồ đường có nhãn).
    Mỗi nhãn chọn ghi PHÍA TRÊN hay PHÍA DƯỚI điểm của nó:
    - ưu tiên: cùng ngày có nhiều đường thì đường cao nhất ghi trên, thấp nhất ghi dưới, đường giữa ghi về phía
      còn chỗ; một đường thì điểm đỉnh ghi trên, điểm đáy ghi dưới;
    - nếu phía ưu tiên chạm nhãn đã đặt (của bất kỳ đường nào, kể cả nhãn cách vài ngày) thì sang phía kia;
      cả hai phía đều chạm thì bỏ nhãn đó (vẫn xem được số khi rê chuột).
    Biểu đồ nhiều ngày thì chữ nhãn nhỏ lại một cỡ. Chỉ xếp đường có nhãn đặt mặc định "top center";
    nhãn đã đặt chỗ riêng (vạch KPI, cột...) giữ nguyên."""
    lay = fig.layout
    cao = (lay.height or 450) - (lay.margin.t if lay.margin.t is not None else 90) - \
        (lay.margin.b if lay.margin.b is not None else 70)
    nhom: dict[tuple[str, str], list[int]] = {}
    for i, t in enumerate(fig.data):
        if (t.type != "scatter" or "text" not in (t.mode or "") or t.text is None or t.y is None
                or isinstance(t.text, str) or len(t.text) != len(t.y)
                or not (t.textposition is None or t.textposition == "top center")
                or sum(1 for x in t.text if x) < 2):
            continue
        nhom.setdefault((t.xaxis or "x", t.yaxis or "y"), []).append(i)
    for (xa, ya), ids in nhom.items():
        ax_y = lay[("yaxis" + ya[1:]) if len(ya) > 1 else "yaxis"]
        ax_x = lay[("xaxis" + xa[1:]) if len(xa) > 1 else "xaxis"]
        diem = []        # (x số, y, trace, chỉ số điểm)
        xs_goc = [x for i in ids for x in fig.data[i].x]
        # trục ngày -> số ngày; trục số giữ nguyên; trục chữ (tên bưu cục...) -> thứ tự xuất hiện
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            ngay_x = (pd.to_datetime(pd.Series(xs_goc, dtype=object), errors="coerce") if xs_goc
                      else pd.Series(dtype=object))
        la_ngay = len(xs_goc) > 0 and ngay_x.notna().all() and not all(
            isinstance(x, (int, float, np.integer, np.floating)) for x in xs_goc)
        thu_tu = {x: n for n, x in enumerate(dict.fromkeys(map(str, xs_goc)))}

        def so_x(x):
            if la_ngay:
                return pd.Timestamp(x).value / 86_400e9
            if isinstance(x, (int, float, np.integer, np.floating)):
                return float(x)
            return float(thu_tu[str(x)])
        for i in ids:
            t = fig.data[i]
            for k, (x, y, tx) in enumerate(zip(t.x, t.y, t.text)):
                if tx and y is not None and pd.notna(y):
                    diem.append((so_x(x), float(y), i, k))
        if not diem:
            continue
        ys = [d[1] for d in diem]
        lo, hi = (ax_y.range if ax_y.range is not None else (min(ys), max(ys)))
        dom_y = ax_y.domain if ax_y.domain is not None else (0, 1)
        dom_x = ax_x.domain if ax_x.domain is not None else (0, 1)
        px_y = max(cao * (dom_y[1] - dom_y[0]), 60) / max(float(hi) - float(lo), 1e-9)
        x_min, x_max = min(d[0] for d in diem), max(d[0] for d in diem)
        # Bề ngang ước tính (px), cố ý thiên về HẸP (biểu đồ hay nằm trong cột): nhãn liền ngày tự xen kẽ
        # trên / dưới; màn rộng thì thừa chỗ chứ không đè.
        rong = 560.0 * (dom_x[1] - dom_x[0])
        px_x = rong / max(x_max - x_min, 1e-9)
        nho = max(len(fig.data[i].y) for i in ids) > 20
        cao_chu = 12.0 if nho else 13.5               # chiều cao 1 nhãn (px)
        rong_chu = 5.6 if nho else 6.2                # bề ngang 1 ký tự (px)
        # ưu tiên trên/dưới
        uu_tien: dict[tuple[int, int], list[str]] = {}
        theo_x: dict[float, list] = {}
        for d in diem:
            theo_x.setdefault(d[0], []).append(d)
        for x, ds in theo_x.items():
            ds.sort(key=lambda d: -d[1])
            for r, (_, y, i, k) in enumerate(ds):
                if len(ds) == 1:          # một đường tại ngày này: đỉnh ghi trên, đáy ghi dưới
                    t = fig.data[i]
                    ben = [float(t.y[j]) for j in (k - 1, k + 1)
                           if 0 <= j < len(t.y) and t.y[j] is not None and pd.notna(t.y[j])]
                    tren = not ben or y >= sum(ben) / len(ben)
                elif r == 0:
                    tren = True
                elif r == len(ds) - 1:
                    tren = False
                else:
                    tren = (ds[r - 1][1] - y) >= (y - ds[r + 1][1])
                uu_tien[(i, k)] = ["top center", "bottom center"] if tren else ["bottom center", "top center"]
        # đặt nhãn lần lượt theo ngày; mỗi nhãn tránh mọi nhãn đã đặt (và chính các điểm của đường khác)
        hop: list[tuple[float, float, float]] = []     # (tâm x px, tâm y px, nửa bề ngang)
        chon: dict[tuple[int, int], str | None] = {}
        # chấm điểm của mọi đường: nhãn cũng tránh đè lên chấm của đường khác
        cham_diem = [((x - x_min) * px_x, (y - float(lo)) * px_y, i) for x, y, i, _ in diem]
        for x, y, i, k in sorted(diem, key=lambda d: (d[0], -d[1])):
            cx, cy = (x - x_min) * px_x, (y - float(lo)) * px_y
            nua = rong_chu * len(str(fig.data[i].text[k])) / 2
            dat = None
            for vt in uu_tien[(i, k)]:
                ty = cy + (cao_chu * 0.8 if vt == "top center" else -cao_chu * 0.8)
                cham = (any(abs(cx - hx) < nua + hn + 2 and abs(ty - hy) < cao_chu for hx, hy, hn in hop)
                        or any(j != i and abs(cx - mx) < nua + 3 and abs(ty - my) < cao_chu / 2 + 4
                               for mx, my, j in cham_diem))
                if not cham:
                    dat = vt
                    hop.append((cx, ty, nua))
                    break
            chon[(i, k)] = dat
        for i in ids:
            t = fig.data[i]
            vt = [chon.get((i, k), "top center") for k in range(len(t.text))]
            t.update(text=[tx if vt[k] is not None else "" for k, tx in enumerate(t.text)],
                     textposition=[v or "top center" for v in vt])
            if nho:
                t.update(textfont_size=min(t.textfont.size or 11, 10))


def plot_chart(fig, ky: str | None = None, **kw):
    """Vẽ biểu đồ, kèm dòng thời gian dưới tiêu đề để người xem biết số liệu của khoảng nào.
    Biểu đồ theo ngày tự lấy khoảng từ dữ liệu; biểu đồ theo bưu cục / nhân viên phải truyền `ky`.
    `ky=""` để không ghi (vd. biểu đồ không phụ thuộc thời gian)."""
    rng = _fig_dates(fig)
    if ky is None:
        ky = fmt_ky(*rng) if rng else ""
    fig = go.Figure(fig)        # biểu đồ có thể lấy từ bộ nhớ đệm dùng chung: không sửa bản gốc
    _zoom_lines(fig)
    _to_mau_bc(fig)
    try:
        _tach_nhan(fig)
    except Exception:  # noqa: BLE001  (xếp nhãn chỉ để dễ đọc; lỗi thì vẽ như cũ)
        pass
    ngay = _data_dates(fig) if rng and _x_is_date(fig) else []
    if ngay:
        # Trục ngày ghi nhãn ĐÚNG những ngày có số liệu: đủ từng ngày có dữ liệu, KHÔNG ghi ngày trống
        # (ngày nghỉ, ngày sheet chưa có số). Khung trục vừa khít ngày đầu – ngày cuối có dữ liệu.
        n = len(ngay)
        # chừa lề hai bên đủ cho nửa nhãn số của điểm đầu / cuối (nhãn "72.0%" không bị cắt mép phải)
        pad = max(timedelta(hours=12), (ngay[-1] - ngay[0]) * 0.035)
        fig.update_xaxes(tickmode="array", tickvals=ngay, ticktext=[f"{d:%d/%m}" for d in ngay],
                         autorange=False, range=[ngay[0] - pad, ngay[-1] + pad],
                         tickangle=0 if n <= 14 else (-45 if n <= 40 else -90),
                         tickfont=dict(size=12 if n <= 40 else 10))
    title = fig.layout.title.text if fig.layout.title and fig.layout.title.text else ""
    if title:
        # Tiêu đề đặt cách mép trên 16px (không theo % chiều cao): biểu đồ thấp (~300px) đặt y=0.97 thì
        # chỉ còn ~9px, dấu tiếng Việt (Số, thâm, trên) bị cắt mất phần trên.
        h = fig.layout.height or 450
        fig.update_layout(title_y=1 - 16 / h, title_yanchor="top")
    if ky and title and "<br><span class='ky'>" not in title:
        fig.update_layout(title_text=f"{title}<br><span class='ky' style='font-size:12px;color:{MUTED}'>"
                                     f"{esc(ky)}</span>")
        if (fig.layout.margin.t or 0) < 84:
            fig.update_layout(margin_t=84)
    return st.plotly_chart(fig, config=PLOTLY_CONFIG, **kw)


# ── 12 nguồn dữ liệu Google Sheets ─────────────────────────────────────
SHEET_LINKS: dict[str, str] = {
    # Vận hành
    "gtc_tong": "https://docs.google.com/spreadsheets/d/1lJt4ZXVjIPoUYZF73nsPmVfziJSBXBISUWU1ldSxWH4/edit?gid=1806026577",
    "sl_theo_ca": "https://docs.google.com/spreadsheets/d/1lJt4ZXVjIPoUYZF73nsPmVfziJSBXBISUWU1ldSxWH4/edit?gid=2040493559",
    "tra_hang": "https://docs.google.com/spreadsheets/d/1lJt4ZXVjIPoUYZF73nsPmVfziJSBXBISUWU1ldSxWH4/edit?gid=452321599",
    "gtb_thu_tien": "https://docs.google.com/spreadsheets/d/1lJt4ZXVjIPoUYZF73nsPmVfziJSBXBISUWU1ldSxWH4/edit?gid=454179383",
    "gtc_tts": "https://docs.google.com/spreadsheets/d/1lJt4ZXVjIPoUYZF73nsPmVfziJSBXBISUWU1ldSxWH4/edit?gid=1164899523",
    "odr_tts": "https://docs.google.com/spreadsheets/d/1lJt4ZXVjIPoUYZF73nsPmVfziJSBXBISUWU1ldSxWH4/edit?gid=1013193026",
    "opr_tts": "https://docs.google.com/spreadsheets/d/1lJt4ZXVjIPoUYZF73nsPmVfziJSBXBISUWU1ldSxWH4/edit?gid=505537577",
    # KPI
    "kpi": "https://docs.google.com/spreadsheets/d/1lJt4ZXVjIPoUYZF73nsPmVfziJSBXBISUWU1ldSxWH4/edit?gid=1344197558",
    # KPI công ty theo kho, mỗi tháng một nhóm cột: Tên kho | KPI %GTC Sameday - T11 | KPI Lost Rate - T11 |
    # KPI %FD (tỷ lệ trả hàng) - T11 | KPI thâm niên NVPTTT >3T - T11 (số người)
    "kpi_cty": "https://docs.google.com/spreadsheets/d/1lJt4ZXVjIPoUYZF73nsPmVfziJSBXBISUWU1ldSxWH4/edit?gid=1516751459",
    # Kinh doanh
    "doanh_thu": "https://docs.google.com/spreadsheets/d/1dEC78RcXYcA7e2SVFmjhOfuP-DY57_FXkOCpRpln4vY/edit?gid=339323317",
    "kh_moi": "https://docs.google.com/spreadsheets/d/1dEC78RcXYcA7e2SVFmjhOfuP-DY57_FXkOCpRpln4vY/edit?gid=949412123",
    "pheu_kh": "https://docs.google.com/spreadsheets/d/1dEC78RcXYcA7e2SVFmjhOfuP-DY57_FXkOCpRpln4vY/edit?gid=151781423",
    # Năng suất & Lương
    "ns_luong": "https://docs.google.com/spreadsheets/d/1OemA7cIZM-5AAvsnQuQphNArKw43de27W75Z-Ri6BcQ/edit?gid=2000227799",
    "ns_gtc": "https://docs.google.com/spreadsheets/d/1OemA7cIZM-5AAvsnQuQphNArKw43de27W75Z-Ri6BcQ/edit?gid=1695228663",
    # Năng suất nhân viên theo ca: Bưu cục | Nhân viên | Ca (CA1/CA2) | Ngày | Tổng đơn | Tổng đơn GTC | % GTC | LT | Chuyến đi
    "ns_ca": "https://docs.google.com/spreadsheets/d/1lJt4ZXVjIPoUYZF73nsPmVfziJSBXBISUWU1ldSxWH4/edit?gid=1428607068",
    # Lương theo ngày từng nhân viên: Nhân viên | Bưu cục | Thâm niên | Thời gian | Số đơn gán Giao/Lấy |
    # Đơn giao/lấy tính lương | Số ngày đi làm | Lương HH/ ngày | Tổng lương | Lương đảm bảo
    "luong": "https://docs.google.com/spreadsheets/d/1OemA7cIZM-5AAvsnQuQphNArKw43de27W75Z-Ri6BcQ/edit?gid=1747603664",
    # Truy thu: Ngày kết luận truy thu | Mã truy thu | Nhân viên | Chức vụ | Nơi vi phạm | Mã đơn hàng |
    # Loại truy thu | Hình thức truy thu | Số tiền ban đầu | Điều chỉnh (+|-) | Đã truy thu | Cần truy thu thêm | Cần hoàn
    "truy_thu": "https://docs.google.com/spreadsheets/d/1OemA7cIZM-5AAvsnQuQphNArKw43de27W75Z-Ri6BcQ/edit?gid=254567767",
}

# Chốt chặn: mọi nguồn có nhãn thì phải có link, và ngược lại.
# Lần trước thêm nguồn "ns_thang_truoc" mà lệnh chèn link thất bại, chỉ có nhãn được thêm,
# nên app âm thầm trả bảng rỗng và tab Thi đua hiện 0.00% suốt nhiều lượt sửa.
def _kiem_tra_nguon() -> list[str]:
    thieu_link = [k for k in SHEET_LABELS if k not in SHEET_LINKS]
    thieu_nhan = [k for k in SHEET_LINKS if k not in SHEET_LABELS]
    loi = []
    if thieu_link:
        loi.append(f"Thiếu link trong SHEET_LINKS cho: {', '.join(thieu_link)}")
    if thieu_nhan:
        loi.append(f"Thiếu nhãn trong SHEET_LABELS cho: {', '.join(thieu_nhan)}")
    for k, v in SHEET_LINKS.items():
        if "/edit?gid=" not in v and "/export?format=csv" not in v:
            loi.append(f"Link nguồn '{k}' không đúng mẫu, không đổi sang CSV được")
    return loi


SALARY_PARTS = {
    "LHH LTC": "Lương hoa hồng lấy thành công",
    "LHH GTC": "Lương hoa hồng giao thành công",
    "LHH GTBTT": "Lương hoa hồng giao thất bại thu tiền",
}


# ═══════════════════════════════════════════════════════════════════════
# 1. GIAO DIỆN — CSS TÙY CHỈNH
# ═══════════════════════════════════════════════════════════════════════
pio.templates["ghn"] = go.layout.Template(layout=dict(
    # Số trên trục và khi di chuột theo kiểu Việt Nam: thập phân dấu phẩy, nghìn dấu chấm (1.234.567 · 76,5%)
    separators=",.",
    font=dict(family="Montserrat, sans-serif", size=13, color=TEXT),
    plot_bgcolor=BG, paper_bgcolor=BG, hovermode="x unified",
    # Không cho kéo/thu phóng: chạm nhầm vào biểu đồ trên điện thoại không làm đổi khung nhìn.
    dragmode=False,
    # Màu chuỗi dữ liệu: bảng CAT đã kiểm tra độ tách màu (xem khai báo CAT)
    colorway=CAT,
    # t=90 chừa chỗ cho tiêu đề; b=120 chừa chỗ cho legend nằm dưới.
    margin=dict(l=70, r=30, t=90, b=120),
    title=dict(x=0, xanchor="left", y=0.97, yanchor="top",
               font=dict(family="Montserrat, sans-serif", size=15, color=PRIMARY)),
    # rangemode="tozero": trục số LUÔN bắt đầu từ 0 (trục ngày, trục chữ không bị ảnh hưởng).
    # Trục tự co về 60–80% sẽ phóng đại chênh lệch: 65% và 75% trông như gấp đôi nhau.
    xaxis=dict(showgrid=False, linecolor=LINE, linewidth=1,
               ticks="outside", tickcolor=LINE, tickfont=dict(size=12),
               automargin=True, fixedrange=True, rangemode="tozero"),
    yaxis=dict(showgrid=True, gridcolor="#F1F3F5", zeroline=False, tickfont=dict(size=12),
               automargin=True, fixedrange=True, rangemode="tozero"),
    # Legend nằm DƯỚI biểu đồ. Trước đây đặt y=1.02 (phía trên) nên đè lên tiêu đề.
    # orientation="h" giúp legend tự xuống dòng khi màn hình hẹp, không tràn chữ.
    legend=dict(orientation="h", yanchor="top", y=-0.22, xanchor="left", x=0,
                font=dict(size=12), itemwidth=30,
                itemclick=False, itemdoubleclick=False),   # bấm vào chú thích không ẩn/hiện đường
    hoverlabel=dict(bgcolor=PRIMARY, bordercolor=PRIMARY,
                    font=dict(family="Montserrat, sans-serif", size=13, color="#FFFFFF")),
))
pio.templates.default = "ghn"

st.markdown(f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Montserrat:wght@400;600;700;800;900&display=swap');

/* ── CỠ CHỮ ───────────────────────────────────────────────────────────
   Streamlit dùng rem cho phần lớn thành phần của nó (ô chọn, nút, bảng, chat...), nên cỡ chữ gốc
   quyết định cỡ của tất cả. 16px là cỡ chuẩn của các trang web; các khối tự dựng nhân thêm --fs. */
html {{ font-size: 16px; }}
/* Hệ số cỡ chữ cho các khối tự dựng; đổi theo độ rộng màn hình ở cuối khối CSS. */
:root {{ --fs: 0.85; }}

html, body, [class*="css"], .stApp {{
    font-family: 'Montserrat', sans-serif !important;
    background-color: {BG};
    color: {TEXT};
}}
/* Trải rộng hết chiều ngang màn hình. Streamlit mặc định bó nội dung vào giữa;
   ghi đè max-width và thu hẹp lề hai bên. Không đụng tới cỡ chữ. */
.block-container {{
    padding-top: 1.2rem;
    padding-bottom: 3rem;
    padding-left: 1.6rem;
    padding-right: 1.6rem;
    max-width: 100% !important;
    width: 100% !important;
}}
[data-testid="stAppViewContainer"] > .main {{ max-width: 100% !important; }}
[data-testid="stMainBlockContainer"] {{ max-width: 100% !important; }}
#MainMenu {{ visibility: hidden; }}
footer {{ visibility: hidden; }}

h1, h2, h3, h4 {{
    font-family: 'Montserrat', sans-serif !important;
    font-weight: 900 !important;
    color: {PRIMARY} !important;
    letter-spacing: -0.01em;
}}

/* ── Banner đầu trang ───────────────────────────────────────────────── */
.ghn-banner {{
    background: linear-gradient(120deg, {PRIMARY} 0%, #0096C7 55%, #00B4D8 100%);
    border-bottom: 5px solid {ACCENT};
    border-radius: 10px; padding: 14px 22px; margin-bottom: 18px;
    box-shadow: 0 4px 14px rgba(0,119,182,0.25);
}}
.ghn-banner h1 {{
    color: #FFFFFF !important; font-size: calc(38.25px * var(--fs)); font-weight: 900 !important;
    margin: 0 0 4px 0; text-transform: uppercase; letter-spacing: 0.5px;
}}
.ghn-banner p {{ color: rgba(255,255,255,0.92); font-size: calc(17.75px * var(--fs)); font-weight: 600; margin: 0; }}
.ghn-banner .ghn-slogan {{
    color: #FFD166; font-size: calc(15.5px * var(--fs)); font-weight: 800; letter-spacing: 2px;
    margin: 0; text-transform: uppercase;
}}
/* Hàng dưới tiêu đề: khẩu hiệu + nhãn trạng thái dữ liệu (dữ liệu cũ từ 2 ngày thì nhãn chuyển cam) */
.ghn-sub {{ display: flex; align-items: center; gap: 8px 16px; flex-wrap: wrap; margin-top: 6px; }}
.ghn-status {{
    flex: 0 0 auto; white-space: nowrap;
    background: rgba(255,255,255,0.16); border: 1px solid rgba(255,255,255,0.4);
    color: #FFFFFF; border-radius: 999px; padding: 5px 12px;
    font-size: calc(13.5px * var(--fs)); font-weight: 700;
}}
.ghn-status.stale {{ background: {ACCENT}; border-color: {ACCENT}; }}
.ghn-banner-row {{ display: flex; align-items: center; gap: 20px; flex-wrap: wrap; }}
.ghn-banner-text {{ flex: 1 1 auto; }}
.ghn-logo-plate {{
    background: #FFFFFF; border-radius: 10px; padding: 7px 14px; flex: 0 0 auto;
    box-shadow: 0 2px 10px rgba(0,0,0,0.18);
}}
.ghn-logo-plate {{ max-width: 100%; box-sizing: border-box; }}
.ghn-logo-plate img {{ height: 40px; width: auto; max-width: 100%; object-fit: contain; display: block; }}
.ghn-banner-row h1 {{ font-size: calc(28px * var(--fs)); margin: 0; padding: 0 !important; line-height: 1.15;
                      white-space: nowrap; }}
.ghn-login-logo {{ text-align: center; margin: 40px 0 20px 0; }}
.ghn-login-logo img {{ width: min(360px, 85%); height: auto; }}
@media (max-width: 640px) {{
    .block-container {{ padding-top: 3.2rem; }}
    .ghn-banner {{ padding: 12px 14px; }}
    .ghn-banner-row {{ gap: 10px; }}
    .ghn-banner-row h1 {{ white-space: normal; }}
    .ghn-status {{ white-space: normal; font-size: calc(12.5px * var(--fs)); padding: 4px 10px; }}
    .ghn-banner-row h1 {{ font-size: calc(22px * var(--fs)); }}
    .ghn-banner p {{ font-size: calc(13.5px * var(--fs)); }}
    .ghn-logo-plate {{ width: 100%; padding: 8px 12px; }}
    .ghn-logo-plate img {{ height: auto; width: 100%; max-width: 260px; margin: 0 auto; }}
}}

/* ── Ô/cảnh báo bấm được (link_box): nút trong suốt phủ kín, bấm là sang trang chi tiết ── */
[class*="st-key-lnk_"] {{ position: relative; }}
[class*="st-key-lnkbtn_"] {{ position: absolute !important; inset: 0; z-index: 3; margin: 0 !important; }}
[class*="st-key-lnkbtn_"] button {{
    position: absolute !important; inset: 0; width: 100% !important; height: 100% !important;
    opacity: 0; cursor: pointer;
}}
[class*="st-key-lnk_"]:hover .metric-card, [class*="st-key-lnk_"]:hover .ghn-alert {{
    box-shadow: 0 6px 18px rgba(0,119,182,0.22); transform: translateY(-1px);
    transition: box-shadow .15s, transform .15s;
}}

/* ── Ô số liệu cùng hàng cao bằng nhau (màn hình rộng; điện thoại các ô xếp dòng nên để tự nhiên): cột chỉ chứa
   ô số liệu (không có biểu đồ / bảng) thì mọi lớp bọc của Streamlit giãn hết chiều cao cột, ô lấp đầy phần còn lại. */
@media (min-width: 641px) {{
    [data-testid="stColumn"]:has(.metric-card):not(:has(.stPlotlyChart, [data-testid="stDataFrame"])) :is(
        [data-testid="stVerticalBlock"], [data-testid="stLayoutWrapper"],
        [data-testid="stElementContainer"]:has(.metric-card), [data-testid="stMarkdown"],
        [data-testid="stMarkdown"] > div, [data-testid="stMarkdownContainer"]) {{
        flex: 1 1 auto; display: flex; flex-direction: column;
    }}
    [data-testid="stColumn"]:has(.metric-card):not(:has(.stPlotlyChart, [data-testid="stDataFrame"])) > [data-testid="stVerticalBlock"] {{
        height: 100%;
    }}
    [data-testid="stColumn"]:has(.metric-card):not(:has(.stPlotlyChart, [data-testid="stDataFrame"])) .metric-card {{
        flex: 1 1 auto; height: auto;
    }}
}}

/* ── Metric Card: nền trắng, đổ bóng, bo góc, viền trái xanh ────────── */
.metric-card {{
    background: {BG};
    border-radius: 8px;
    border-left: 5px solid {PRIMARY};
    box-shadow: 0 2px 8px rgba(0,0,0,0.10);
    padding: 16px 18px;
    margin-bottom: 14px;
    height: 100%;
}}
.metric-card .m-title {{
    font-size: calc(16px * var(--fs)); font-weight: 700; color: {MUTED};
    text-transform: uppercase; letter-spacing: 0.4px; margin-bottom: 6px;
}}
.kpi-box {{
    background: #FFFFFF; border-radius: 8px; border-left: 5px solid {MUTED}; padding: 10px 16px;
    box-shadow: 0 2px 8px rgba(0,0,0,0.08);
}}
.kpi-box.ok {{ border-left-color: {SUCCESS}; }}
.kpi-box.bad {{ border-left-color: {DANGER}; }}
.kpi-name {{ font-size: calc(15px * var(--fs)); font-weight: 800; color: {MUTED}; text-transform: uppercase; }}
.kpi-val {{ font-size: calc(32px * var(--fs)); font-weight: 900; line-height: 1.15; font-variant-numeric: tabular-nums; }}
.kpi-val.ok {{ color: {SUCCESS}; }}
.kpi-val.bad {{ color: {DANGER}; }}
.kpi-val.muted {{ color: {MUTED}; }}
.kpi-target {{ font-size: calc(15px * var(--fs)); font-weight: 700; color: {TEXT}; margin: 2px 0 6px; }}
.kpi-chip {{ display: inline-block; font-size: calc(13px * var(--fs)); font-weight: 800; padding: 2px 10px;
            border-radius: 12px; background: #F1F3F5; color: {MUTED}; }}
.kpi-chip.ok {{ background: #E8F6EC; color: {SUCCESS}; }}
.metric-card .m-ss {{ font-size: calc(12.5px * var(--fs)); font-weight: 600; color: {TEXT}; line-height: 1.55;
                     margin-top: 8px; padding-top: 6px; border-top: 1px dashed {LINE}; }}
.kpi-dich {{ font-size: calc(13px * var(--fs)); font-weight: 700; color: {PRIMARY}; margin-top: 8px; line-height: 1.35; }}
.kpi-chip.bad {{ background: #FDECEE; color: {DANGER}; }}
.metric-card .m-spark {{ display: block; width: 100%; height: 36px; margin-top: 8px; overflow: visible; }}
.card-group {{
    font-size: calc(13px * var(--fs)); font-weight: 800; color: {MUTED}; text-transform: uppercase;
    letter-spacing: 1px; margin: 6px 0 4px; border-bottom: 1px solid {LINE}; padding-bottom: 3px;
}}
.metric-card .m-ky {{
    display: inline-block; font-size: calc(13px * var(--fs)); font-weight: 600; color: {PRIMARY};
    background: {PRIMARY_SOFT}; border-radius: 10px; padding: 1px 9px; margin-bottom: 6px;
}}
.metric-card .m-value {{
    font-size: calc(35.75px * var(--fs)); font-weight: 900; color: {PRIMARY};
    line-height: 1.1; font-variant-numeric: tabular-nums;
}}
.metric-card .m-value.accent {{ color: {PRIMARY}; }}
/* số dài (vd. 152.612.466 đ) trong hàng 5 ô: nhỏ lại một chút cho khỏi xuống dòng */
.metric-card .m-value.dai {{ font-size: calc(28px * var(--fs)); white-space: nowrap; }}
.metric-card .m-value.ok {{ color: {SUCCESS}; }}
.metric-card .m-value.bad {{ color: {DANGER}; }}
.metric-card .m-kpi {{ font-size: calc(14px * var(--fs)); font-weight: 800; margin-top: 4px; }}
.metric-card .m-kpi.ok {{ color: {SUCCESS}; }}
.metric-card .m-kpi.bad {{ color: {DANGER}; }}
.metric-card .m-delta {{ font-size: calc(16px * var(--fs)); font-weight: 700; margin-top: 6px; }}
.metric-card .m-delta.up {{ color: {SUCCESS}; }}
.metric-card .m-delta.down {{ color: {DANGER}; }}
.metric-card .m-delta.flat {{ color: {MUTED}; }}
.metric-card.ok {{ border-left-color: {SUCCESS}; }}
.metric-card.bad {{ border-left-color: {DANGER}; }}
.metric-card.accent {{ border-left-color: {PRIMARY}; background: #F5FAFD; }}

/* ── Thanh Tabs: tab đang chọn viền dưới cam, chữ in đậm ───────────── */
.stTabs [data-baseweb="tab-list"] {{
    gap: 6px; border-bottom: 2px solid {LINE};
}}
.stTabs [data-baseweb="tab"] {{
    height: 52px; padding: 0 20px; background: transparent;
    border-radius: 6px 6px 0 0;
}}
.stTabs [data-baseweb="tab"] p {{
    font-family: 'Montserrat', sans-serif !important;
    font-size: calc(19px * var(--fs)) !important; font-weight: 700 !important; color: {MUTED} !important;
}}
.stTabs [aria-selected="true"] {{
    background: #FFF6EC !important;
    border-bottom: 4px solid {ACCENT} !important;
}}
.stTabs [aria-selected="true"] p {{
    color: {ACCENT} !important; font-weight: 900 !important;
}}

/* ── Dataframe: dòng tiêu đề nền xanh, chữ trắng in đậm ─────────────── */
div[data-testid="stDataFrame"] {{
    border: 1px solid {LINE}; border-radius: 8px; overflow: hidden;
    box-shadow: 0 2px 6px rgba(0,0,0,0.06);
}}
div[data-testid="stDataFrame"] thead tr th {{
    background-color: {PRIMARY} !important;
    color: #FFFFFF !important;
    font-weight: 800 !important;
    font-family: 'Montserrat', sans-serif !important;
    text-transform: uppercase; font-size: calc(15.25px * var(--fs)) !important;
}}
div[data-testid="stDataFrame"] [role="columnheader"] {{
    background-color: {PRIMARY} !important; color: #FFFFFF !important; font-weight: 800 !important;
}}

/* ── Bảng HTML tự dựng ──────────────────────────────────────────────── */
table.ghn-table {{ width: 100%; border-collapse: collapse; margin: 10px 0 16px; font-size: calc(17.25px * var(--fs)); }}
table.ghn-table thead th {{
    background: {PRIMARY}; color: #FFFFFF; font-weight: 800; text-transform: uppercase;
    font-size: calc(15.25px * var(--fs)); padding: 10px 12px; text-align: right; letter-spacing: 0.3px;
}}
table.ghn-table thead th:first-child, table.ghn-table td:first-child {{ text-align: left; }}
table.ghn-table td {{
    padding: 10px 12px; text-align: right; border-bottom: 1px solid {LINE};
    font-variant-numeric: tabular-nums; font-weight: 600;
}}
table.ghn-table tbody tr:nth-child(even) {{ background: #F8FBFD; }}
table.ghn-table td.up {{ color: {SUCCESS}; font-weight: 800; }}
table.ghn-table td.down {{ color: {DANGER}; font-weight: 800; }}
table.ghn-table td span.up {{ color: {SUCCESS}; font-weight: 800; }}
table.ghn-table td span.down {{ color: {DANGER}; font-weight: 800; }}

/* ── Nút bấm màu cam ────────────────────────────────────────────────── */
.stButton > button {{
    background: {ACCENT}; color: #FFFFFF; border: none; border-radius: 6px;
    font-family: 'Montserrat', sans-serif; font-weight: 800; font-size: calc(16.5px * var(--fs));
    text-transform: uppercase; letter-spacing: 0.4px; padding: 0.4rem 1.4rem;
    min-height: 48px;   /* bằng chiều cao ô chọn/ô nhập để đứng cạnh nhau thì thẳng hàng */
    box-shadow: 0 2px 6px rgba(255,140,0,0.35);
}}
.stButton > button:hover {{ background: #E67E00; color: #FFFFFF; }}
/* Thanh bên: nút phụ, không tranh chú ý với nội dung chính. Làm mới = viền xanh; Đăng xuất = dạng chữ. */
.st-key-sb_refresh button {{
    background: #FFFFFF !important; color: {PRIMARY} !important; border: 1.5px solid {PRIMARY} !important;
    box-shadow: none !important; min-height: 40px !important;
}}
.st-key-sb_refresh button:hover {{ background: {PRIMARY_SOFT} !important; }}
.st-key-sb_logout button {{
    background: transparent !important; color: {MUTED} !important; border: none !important;
    box-shadow: none !important; min-height: 34px !important; text-decoration: underline;
}}
.st-key-sb_logout button:hover {{ color: {DANGER} !important; background: transparent !important; }}
.stDownloadButton > button {{
    background: {BG}; color: {PRIMARY}; border: 2px solid {PRIMARY}; border-radius: 6px;
    font-weight: 800; font-size: calc(15.25px * var(--fs)); text-transform: uppercase;
    padding: 0.4rem 1.4rem; min-height: 48px;
}}
.stDownloadButton > button:hover {{ background: {PRIMARY}; color: #FFFFFF; }}

/* ── Nhãn ô nhập ────────────────────────────────────────────────────── */
label, .stSelectbox label, .stDateInput label, .stMultiSelect label, .stTextArea label {{
    font-family: 'Montserrat', sans-serif !important;
    font-weight: 700 !important; font-size: calc(15.25px * var(--fs)) !important;
    color: {PRIMARY} !important; text-transform: uppercase; letter-spacing: 0.3px;
}}

/* ── Khối cảnh báo / AI ─────────────────────────────────────────────── */
.ghn-alert {{
    background: #FFF; border-left: 5px solid {ACCENT}; border-radius: 8px;
    padding: 16px 20px; margin-bottom: 12px; box-shadow: 0 2px 8px rgba(0,0,0,0.08);
    font-size: calc(17.75px * var(--fs)); line-height: 1.7;
}}
.ghn-alert.danger {{ border-left-color: {DANGER}; }}
.ghn-alert.ok {{ border-left-color: {SUCCESS}; }}
.ghn-alert .a-tag {{
    display: inline-block; font-size: calc(14px * var(--fs)); font-weight: 800; text-transform: uppercase;
    padding: 2px 10px; border-radius: 12px; margin-right: 8px;
}}
.tag-danger {{ background: #FDECEE; color: {DANGER}; }}
.tag-warn {{ background: #FFF4E5; color: #B36200; }}
.tag-ok {{ background: #E8F6EC; color: {SUCCESS}; }}

/* ── Trạng thái đang xử lý ──────────────────────────────────────────── */
[data-testid="stStatusWidget"] {{
    position: fixed !important;
    top: 12px !important;
    right: 18px !important;
    z-index: 999999 !important;

    /* Ép thành hình chữ nhật, chữ căn giữa cả ngang lẫn dọc */
    display: flex !important;
    align-items: center !important;
    justify-content: center !important;
    width: 130px !important;
    height: 38px !important;
    min-height: 0 !important;
    padding: 0 !important;
    overflow: hidden !important;
    line-height: 1 !important;

    background: #FFF4E5 !important;
    border: 1px solid {ACCENT} !important;
    border-radius: 8px !important;
    box-shadow: none !important;
}}

/* Ẩn TẤT CẢ phần tử con. Trước đây chỉ ẩn button/svg/label nên các thẻ bọc
   vẫn chiếm chiều cao, làm khung bị cao và chữ bị đẩy xuống đáy. */
[data-testid="stStatusWidget"] * {{
    display: none !important;
}}

[data-testid="stStatusWidget"]::after {{
    content: "Loading…";
    display: block !important;
    font-family: 'Montserrat', sans-serif;
    font-weight: 700;
    font-size: calc(11px * var(--fs));
    color: #B36200;
    letter-spacing: 0.3px;
    line-height: 1;
    white-space: nowrap;
}}

.section-title {{
    font-size: calc(21.75px * var(--fs)); font-weight: 900; color: {PRIMARY};
    text-transform: uppercase; letter-spacing: 0.3px;
    border-left: 5px solid {ACCENT}; padding-left: 12px; margin: 26px 0 12px;
}}
.note-box {{
    background: #F8FBFD; border: 1px dashed {PRIMARY_SOFT}; border-radius: 8px;
    padding: 18px; text-align: center; color: {MUTED}; font-size: calc(16.5px * var(--fs)); font-weight: 600;
    margin: 10px 0;
}}
/* ── Menu bên trái (radio trong sidebar trình bày như menu) ─────────── */
section[data-testid="stSidebar"] {{ background: #FAFBFC; border-right: 1px solid {LINE}; }}
.nav-head {{ font-size: calc(12px * var(--fs)); font-weight: 800; color: {MUTED}; letter-spacing: 1px;
             margin: 4px 0 6px 6px; }}
section[data-testid="stSidebar"] [data-testid="stRadioGroup"] {{ gap: 2px; width: 100%; }}
section[data-testid="stSidebar"] [data-testid="stRadioGroup"] > div {{ width: 100%; }}
section[data-testid="stSidebar"] [data-testid="stRadioOption"] {{
    display: flex !important; width: 100%; box-sizing: border-box; margin: 0; padding: 10px 12px;
    border-radius: 10px; cursor: pointer; transition: background .15s; text-transform: none !important;
}}
section[data-testid="stSidebar"] [data-testid="stRadioOption"]:hover {{ background: #EEF4F8; }}
/* ẩn nút tròn của radio, chỉ giữ chữ + biểu tượng */
section[data-testid="stSidebar"] [data-testid="stRadioOption"] > div > div:first-child {{ display: none; }}
section[data-testid="stSidebar"] [data-testid="stRadioOption"] p {{
    font-size: calc(17px * var(--fs)) !important; font-weight: 700; color: {TEXT} !important;
    text-transform: none !important; letter-spacing: 0;
}}
section[data-testid="stSidebar"] [data-testid="stRadioOption"] p span[role="img"] {{
    margin-right: 8px; color: {MUTED};
}}
section[data-testid="stSidebar"] [data-testid="stRadioOption"][data-selected="true"] {{ background: #FFF1E3; }}
section[data-testid="stSidebar"] [data-testid="stRadioOption"][data-selected="true"] p,
section[data-testid="stSidebar"] [data-testid="stRadioOption"][data-selected="true"] p span[role="img"] {{
    color: {ACCENT} !important; font-weight: 800;
}}
/* ── Thanh trên cùng: nút ☰ MENU thay cho mũi tên ">>", bớt khoảng trắng ── */
header[data-testid="stHeader"] {{
    background: transparent !important; height: 3rem !important; min-height: 3rem !important;
    pointer-events: none;
}}
header[data-testid="stHeader"] button {{ pointer-events: auto; }}
[data-testid="stAppDeployButton"] {{ display: none !important; }}
[data-testid="stExpandSidebarButton"] {{
    background: {ACCENT} !important; border-radius: 18px !important; border: none !important;
    padding: 6px 16px !important; width: auto !important; height: auto !important; min-height: 0 !important;
    box-shadow: 0 2px 6px rgba(255,140,0,0.35);
}}
[data-testid="stExpandSidebarButton"] > * {{ display: none !important; }}
[data-testid="stExpandSidebarButton"]::before {{
    content: "☰  MENU"; white-space: pre; font-family: 'Montserrat', sans-serif;
    font-weight: 800; font-size: 14px; letter-spacing: .5px; color: #FFFFFF;
}}
/* Menu đóng: chừa một hàng cho nút MENU. Menu mở: không cần hàng đó, kéo nội dung lên sát trên. */
.block-container {{ padding-top: 3rem !important; }}
.stApp:has(section[data-testid="stSidebar"][aria-expanded="true"]) .block-container,
.stApp:has(section[data-testid="stSidebar"][data-collapsed="false"]) .block-container {{
    padding-top: 1rem !important;
}}
/* Thanh bên: bớt khoảng trắng phía trên chữ MENU */
[data-testid="stSidebarHeader"] {{ height: 2.4rem !important; min-height: 0 !important; padding: 0.4rem 0.8rem 0 !important; }}
[data-testid="stSidebarUserContent"] {{ padding-top: 0 !important; }}
/* Các khối chỉ chứa CSS / script ẩn vẫn chiếm một khoảng cách trong bố cục: bỏ đi */
[data-testid="stElementContainer"]:has(> [data-testid="stMarkdown"] style:only-child),
[data-testid="stElementContainer"]:has(> [data-testid="stHtml"] > script:only-child) {{
    display: none !important;
}}
.ghn-hero-title {{
    color: #FFFFFF; margin: 0; font-size: calc(28px * var(--fs)); font-weight: 900; line-height: 1.2;
    text-transform: uppercase; letter-spacing: 0.5px; text-shadow: 0 1px 3px rgba(0,0,0,0.28);
    font-family: 'Montserrat', sans-serif;
}}

/* ── TỰ CO GIÃN THEO MÀN HÌNH ──────────────────────────────────────────
   Màn lớn (≥1800px): phóng chữ và ô nhập cho dễ đọc từ xa.
   Máy tính bảng / laptop nhỏ (≤1100px): thanh tab xuống dòng để thấy đủ các tab,
   các cột hẹp tự xuống hàng thay vì bị bóp.
   Điện thoại (≤640px): thu gọn banner, lề, cỡ chữ. Streamlit tự xếp cột thành một cột. */
@media (min-width: 1800px) {{
    html {{ font-size: 17px; }}
    :root {{ --fs: 0.92; }}
    .ghn-logo-plate img {{ height: 46px; }}
}}
@media (min-width: 2400px) {{
    html {{ font-size: 18px; }}
    :root {{ --fs: 1; }}
    .block-container {{ padding-left: 2.4rem; padding-right: 2.4rem; }}
    .ghn-logo-plate img {{ height: 52px; }}
}}
@media (max-width: 1100px) {{
    :root {{ --fs: 0.82; }}
    /* thanh tab cuộn ngang thay vì xuống dòng (tab cuối không rơi xuống hàng 2) */
    .stTabs [role="tablist"] {{ flex-wrap: nowrap; overflow-x: auto; scrollbar-width: thin; }}
    .stTabs [role="tab"] {{ flex: 0 0 auto; }}
    .stTabs [role="tab"] {{ padding: 0 12px; }}
    [data-testid="stHorizontalBlock"] {{ flex-wrap: wrap; }}
    [data-testid="stColumn"] {{ min-width: min(230px, 100%); }}
}}
/* Màn hình vừa (máy tính bảng, laptop nhỏ có thanh menu): thu nhỏ logo và tiêu đề để nhãn ngày
   vẫn nằm cùng hàng, banner không cao thêm. */
@media (max-width: 1440px) {{
    .ghn-logo-plate img {{ height: 34px; }}
    .ghn-banner-row h1 {{ font-size: calc(23px * var(--fs)); }}
}}
@media (max-width: 640px) {{
    html {{ font-size: 15px; }}
    :root {{ --fs: 0.76; }}
    .block-container {{ padding-left: 0.8rem; padding-right: 0.8rem; }}
    .stTabs [role="tab"] {{ padding: 0 7px; height: 36px; min-height: 0; }}
    .stTabs [role="tab"] p {{ font-size: 13.5px !important; }}
    .ghn-banner {{ margin-bottom: 14px; }}
    .ghn-banner-row h1 {{ font-size: calc(22px * var(--fs)); }}
    .ghn-alert {{ padding: 12px 14px; line-height: 1.55; }}
    .metric-card {{ padding: 12px 14px; }}
    .section-title {{ margin: 20px 0 10px; }}
    table.ghn-table th, table.ghn-table td {{ padding: 8px 6px; }}
    .ghn-hero {{ padding: 14px 16px !important; }}
    /* Ô số liệu: 2 ô mỗi hàng (không phải 1 ô một hàng, trang dài gấp đôi), bỏ đường xu hướng, số nhỏ hơn */
    [data-testid="stHorizontalBlock"]:has(.metric-card) {{ flex-wrap: wrap !important; gap: 8px !important; }}
    [data-testid="stHorizontalBlock"]:has(.metric-card) > [data-testid="stColumn"] {{
        flex: 1 1 calc(50% - 8px) !important; min-width: calc(50% - 8px) !important;
        width: calc(50% - 8px) !important;
    }}
    .metric-card .m-spark {{ display: none; }}
    .metric-card .m-value {{ font-size: 22px; }}
    .metric-card .m-value.dai {{ font-size: 20px; }}
    .metric-card .m-title {{ font-size: 11px; }}
    .metric-card .m-ky {{ font-size: 10px; }}
    /* Tổng quan: khối Cảnh báo lên trước khối ô số — quản lý cần thấy cảnh báo đầu tiên */
    /* khối có key nằm trong stLayoutWrapper: phải đặt order cho lớp bọc ngoài */
    [data-testid="stLayoutWrapper"]:has(> .st-key-ov_alerts) {{ order: -1; }}
}}
</style>
""", unsafe_allow_html=True)


# ── Cài dashboard thành app trên điện thoại (PWA) ───────────────────────
# Gắn manifest + biểu tượng vào <head> để "Thêm vào màn hình chính" ra app có logo GHN, mở toàn màn hình.
# File nằm trong static/, được phục vụ tại /app/static/ (bật enableStaticServing ở .streamlit/config.toml).
st.html("""<script>
(function () {
  var h = document.head;
  if (h.querySelector('link[rel="manifest"]')) return;
  function add(tag, attrs) {
    var e = document.createElement(tag);
    for (var k in attrs) e.setAttribute(k, attrs[k]);
    h.appendChild(e);
  }
  add('link', {rel: 'manifest', href: '/app/static/manifest.json'});
  add('link', {rel: 'apple-touch-icon', href: '/app/static/apple-touch-icon.png'});
  add('meta', {name: 'apple-mobile-web-app-capable', content: 'yes'});
  add('meta', {name: 'mobile-web-app-capable', content: 'yes'});
  add('meta', {name: 'apple-mobile-web-app-title', content: 'GHN Dashboard'});
  add('meta', {name: 'apple-mobile-web-app-status-bar-style', content: 'default'});
  add('meta', {name: 'theme-color', content: '#0077B6'});
})();
</script>""", unsafe_allow_javascript=True)

def _in_app() -> bool:
    """Đang mở bằng app Android GHN Dashboard (WebView thêm 'GHNDashboardApp' vào User-Agent)."""
    try:
        return "GHNDashboardApp" in (st.context.headers.get("User-Agent") or "")
    except Exception:  # noqa: BLE001
        return False


IN_APP = _in_app()

APP_INSTALL_GUIDE = """
**iPhone (Safari)**
1. Mở dashboard bằng **Safari**.
2. Bấm nút **Chia sẻ** (ô vuông có mũi tên lên) ở thanh dưới.
3. Chọn **Thêm vào MH chính** → **Thêm**.

**Android (Chrome)**
1. Mở dashboard bằng **Chrome**.
2. Bấm **⋮** góc trên bên phải.
3. Chọn **Cài đặt ứng dụng** hoặc **Thêm vào màn hình chính** → **Cài đặt**.

Biểu tượng **GHN Dashboard** sẽ nằm trên màn hình chính, mở ra toàn màn hình như một ứng dụng.
Dashboard tự cập nhật khi có bản mới, không cần cài lại.
"""


# ═══════════════════════════════════════════════════════════════════════
# 2. TIỆN ÍCH CHUNG
# ═══════════════════════════════════════════════════════════════════════
def esc(x) -> str:
    return html_lib.escape(str(x))


@lru_cache(maxsize=8192)
def strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFD", str(text))
    out = "".join(c for c in nfkd if unicodedata.category(c) != "Mn")
    return out.replace("đ", "d").replace("Đ", "D")


@lru_cache(maxsize=8192)
def norm(text: str) -> str:
    s = strip_accents(text).lower().replace("\xa0", " ")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9% ]+", " ", s)).strip()


def make_csv_url(url: str) -> str:
    """Đổi link /edit?gid=... thành link /export?format=csv&gid=... để pandas đọc được."""
    clean = url.split("#")[0]
    if "/edit?gid=" in clean:
        return clean.replace("/edit?gid=", "/export?format=csv&gid=")
    if "/edit#gid=" in clean:
        return clean.replace("/edit#gid=", "/export?format=csv&gid=")
    if clean.endswith("/edit"):
        return clean.replace("/edit", "/export?format=csv")
    if "/export?format=csv" in clean:
        return clean
    return clean


def parse_num(val):
    """Đọc số kiểu Việt Nam: '83,61%' -> 83.61 ; '1.234.567' -> 1234567."""
    if pd.isna(val):
        return np.nan
    s = str(val)
    for junk in ["%", "đ", "₫", "VNĐ", "vnd", " ", "\xa0"]:
        s = s.replace(junk, "")
    s = s.strip()
    if s in ("", "-", "nan", "None", "null", "#N/A", "#DIV/0!", "#REF!"):
        return np.nan
    neg = s.startswith("(") and s.endswith(")")
    if neg:
        s = s[1:-1]
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    elif "." in s:
        parts = s.split(".")
        if len(parts) > 2:
            s = s.replace(".", "")
        elif len(parts[1]) == 3 and parts[0].lstrip("-") not in ("0", ""):
            s = s.replace(".", "")
    try:
        v = float(s)
        return -v if neg else v
    except ValueError:
        return np.nan


def pick_col(df: pd.DataFrame, groups, exclude=()):
    """Dò tên cột theo từ khóa đã bỏ dấu, không cần đặt tên cột cố định trong sheet.

    Sheet của GHN đặt tên cột không nhất quán: có chỗ ghi 'Bưu cục' (có dấu cách),
    có chỗ ghi 'BưuCục' và 'NhânViên' (viết liền). Vì vậy phải so khớp cả bản
    KHÔNG có dấu cách, nếu không cột tên nhân viên sẽ bị bỏ sót rồi bị ép thành số.
    """
    if df is None or df.empty:
        return None
    cols = {c: norm(c) for c in df.columns}
    for group in groups:
        keys = [norm(k) for k in ([group] if isinstance(group, str) else group)]
        for col, nc in cols.items():
            nc_tight = nc.replace(" ", "")
            hit = all((k in nc) or (k.replace(" ", "") in nc_tight) for k in keys)
            if not hit:
                continue
            skipped = any((norm(e) in nc) or (norm(e).replace(" ", "") in nc_tight)
                          for e in exclude)
            if not skipped:
                return col
    return None


def is_total_row(name) -> bool:
    """Sheet GHN có dòng tổng, tên không thống nhất giữa các tab:
    'Grand Total' ở File1/File3/TTS nhưng 'Tổng số' ở sheet Trả hàng."""
    return norm(name) in ("grand total", "tong so", "tong cong", "total", "tong")


def _as_series(x) -> pd.Series:
    """Nếu lỡ nhận vào DataFrame (do cột trùng tên) thì lấy cột đầu tiên."""
    if isinstance(x, pd.DataFrame):
        return x.iloc[:, 0]
    return x


def wavg(values, weights) -> float:
    """Trung bình CÓ TRỌNG SỐ. Bắt buộc dùng cho mọi tỷ lệ phần trăm.
    Cộng dồn hoặc lấy trung bình cộng các cột % đều cho kết quả sai."""
    v = pd.to_numeric(_as_series(values), errors="coerce")
    w = pd.to_numeric(_as_series(weights), errors="coerce").fillna(0)
    m = v.notna() & (w > 0)
    total_w = float(w[m].sum())
    if total_w > 0:
        return float((v[m] * w[m]).sum() / total_w)
    return float(v.mean()) if v.notna().any() else 0.0


def month_end(ts: pd.Timestamp) -> pd.Timestamp:
    nxt = ts.replace(day=28) + timedelta(days=4)
    return nxt - timedelta(days=nxt.day)


def fmt_int(v: float) -> str:
    """Số nguyên kiểu Việt Nam, dấu chấm ngăn hàng nghìn (giống cách ghi tiền): 2.930."""
    return f"{v:,.0f}".replace(",", ".")


def fmt_money(v: float, full: bool = True) -> str:
    """Định dạng tiền. Mặc định hiển thị ĐẦY ĐỦ số đồng, không rút gọn về 'triệu'
    và không làm tròn — vì rút gọn 1.846.505 thành '1,8 tr đ' làm mất số liệu thật."""
    if full:
        return f"{v:,.0f} đ".replace(",", ".")
    # Rút gọn kiểu Việt Nam: thập phân dấu phẩy, nghìn dấu chấm ("3,4 tr đ", "450.000 đ")
    if abs(v) >= 1_000_000:
        return f"{v/1_000_000:,.1f}".replace(",", " ").replace(".", ",").replace(" ", ".") + " tr đ"
    return f"{v:,.0f} đ".replace(",", ".")


# ═══════════════════════════════════════════════════════════════════════
# 3. TẢI DỮ LIỆU TỪ 12 GOOGLE SHEETS
# ═══════════════════════════════════════════════════════════════════════
DATE_KEYS = [["ngay"], ["thoi gian"], ["date"]]
# Các cột CÓ chữ "ngày" nhưng KHÔNG phải ngày phát sinh dữ liệu.
# Sheet năng suất có cả "Ngày vào làm" đứng TRƯỚC cột "Thời gian"; nếu không loại trừ,
# app sẽ lấy ngày vào làm (2018, 2020, 2022...) làm mốc thời gian và mọi so sánh
# theo tháng đều sai.
DATE_EXCLUDE = ["vao lam", "sinh", "nghi viec", "thu viec", "ky hop dong",
                "bat dau", "ket thuc", "cap nhat", "tao",
                # sheet Lương: "Giao TB/ngày", "Số ngày đi làm", "Lương HH/ ngày" không phải cột ngày
                "tb ngay", "di lam", "luong"]
# Sheet doanh thu dùng cột "Vùng" (giá trị TTB) thay vì "Bưu cục" — đã kiểm chứng
# trực tiếp trong sheet. Thiếu từ khóa này thì mọi dòng bị gán "Chưa phân loại"
# và lọc theo bưu cục sẽ luôn trả về 0.
BC_KEYS = [["buu cuc"], ["buu"], ["khu vuc"], ["vung"], ["tram"], ["station"], ["cum"]]
VOL_KEYS = [["san luong"], ["volume"], ["tong don"], ["so don"], ["don"]]
TEXT_HINTS = ("loai hang", "ca", "nhan vien", "trang thai", "ten", "ma", "tuyen", "cap quan ly", "tham nien",
              # sheet Truy thu
              "loai truy thu", "hinh thuc", "chuc vu", "noi vi pham", "ma don hang", "ma ticket", "nghi viec",
              # "Ngày vào làm" ('4 thg 9, 2025'): giữ dạng chữ để tính thâm niên, không ép thành số
              "vao lam")


def parse_dates(raw: pd.Series) -> pd.Series:
    """Đọc cột ngày mà KHÔNG cố định dayfirst.

    NGUYÊN NHÂN GỐC của lỗi 'dữ liệu dừng ở ngày 12': Google Sheets xuất CSV theo
    locale của bảng tính. Nếu bảng đang để locale Mỹ thì ngày ra dạng M/D/YYYY.
    Khi ép dayfirst=True, chuỗi '8/13/2026' trở thành 'ngày 8 tháng 13' — không hợp lệ
    nên pandas trả NaT, rồi dropna() xoá luôn dòng đó. Kết quả: mọi ngày có số > 12
    biến mất, dashboard trông như bị dừng ở ngày 12.

    Cách sửa: thử nhiều kiểu, chọn kiểu đọc được NHIỀU dòng hơn.

    Bổ sung: sheet "Năng Suất Tháng 07" ghi ngày dạng '26-07-03' (YY-MM-DD, năm 2 chữ số).
    Kiểu này nếu đọc thường sẽ thành ngày 26 tháng 7 hoặc năm 2003, nên phải thử riêng
    format %y-%m-%d trước.
    """
    s = raw.astype(str).str.strip().replace({"": None, "nan": None, "None": None})
    # Kiểu Google Sheets tiếng Việt: '00:00:00 31 thg 10, 2026' -> '2026-10-31'
    vn = s.str.extract(r"(\d{1,2}) thg (\d{1,2}), (\d{4})")
    if vn[0].notna().any():
        s = (vn[2] + "-" + vn[1].str.zfill(2) + "-" + vn[0].str.zfill(2)).where(vn[0].notna(), s)

    target = int(s.notna().sum())
    # Kiểu nào đọc được TOÀN BỘ dòng có giá trị thì dừng ngay (kết quả y hệt việc
    # thử hết rồi chọn kiểu tốt nhất), tránh đường đọc từng ô chậm của dateutil.
    attempts = (
        lambda: pd.to_datetime(s, format="%y-%m-%d", errors="coerce"),   # 26-07-03 = 03/07/2026
        lambda: pd.to_datetime(s, format="%Y-%m-%d", errors="coerce"),   # ISO chuẩn
        lambda: pd.to_datetime(s, errors="coerce", dayfirst=False),
        lambda: pd.to_datetime(s, errors="coerce", dayfirst=True),
    )
    best = None
    for attempt in attempts:
        try:
            with warnings.catch_warnings():
                # Cảnh báo "Could not infer format" là bình thường với sheet ghi ngày lẫn kiểu.
                warnings.simplefilter("ignore", UserWarning)
                c = attempt()
        except Exception:  # noqa: BLE001
            continue
        if best is None or c.notna().sum() > best.notna().sum():
            best = c
        if best.notna().sum() >= target:
            break
    return best if best is not None else pd.Series(pd.NaT, index=raw.index)


def _parse_num_col(col: pd.Series) -> pd.Series:
    """parse_num cho cả cột, chỉ parse mỗi giá trị khác nhau một lần."""
    lookup = {u: parse_num(u) for u in col.dropna().unique()}
    return col.map(lookup).astype(float)


@st.cache_resource
def _sheet_store() -> dict:
    """Kho dùng chung cho cả máy chủ. Phải nằm trong st.cache_resource: Streamlit chạy lại toàn bộ app.py
    sau mỗi lần bấm nên biến toàn cục thường bị tạo mới, bộ nhớ đệm đặt ở đó sẽ mất sau mỗi lần bấm."""
    return {"cache": {}, "refreshing": set(), "lock": threading.Lock()}


_SHEET_CACHE: dict[str, tuple[float, pd.DataFrame]] = _sheet_store()["cache"]
_SHEET_REFRESHING: set[str] = _sheet_store()["refreshing"]
_SHEET_LOCK = _sheet_store()["lock"]


def load_sheet(key: str) -> pd.DataFrame:
    """Bộ nhớ đệm dùng chung cho mọi người xem. Dữ liệu quá CACHE_TTL giây thì vẫn trả ngay bản đang có
    và tải bản mới ở luồng nền (lần sau đã có số mới), nên không ai phải chờ tải lại 14 sheet.
    Chưa có bản nào thì tải trực tiếp. Tải nền lỗi thì giữ bản cũ."""
    hit = _SHEET_CACHE.get(key)
    if hit is None:
        df = _fetch_sheet(key)
        with _SHEET_LOCK:
            _SHEET_CACHE[key] = (time.time(), df)
        return df.copy()
    t, df = hit
    if time.time() - t > CACHE_TTL:
        with _SHEET_LOCK:
            start = key not in _SHEET_REFRESHING
            if start:
                _SHEET_REFRESHING.add(key)
        if start:
            def _refresh():
                try:
                    new = _fetch_sheet(key)
                    with _SHEET_LOCK:
                        _SHEET_CACHE[key] = (time.time(), new)
                except Exception:  # noqa: BLE001  (giữ bản cũ, lần sau thử lại)
                    pass
                finally:
                    with _SHEET_LOCK:
                        _SHEET_REFRESHING.discard(key)
            threading.Thread(target=_refresh, daemon=True).start()
    return df.copy()


def clear_sheet_cache() -> None:
    with _SHEET_LOCK:
        _SHEET_CACHE.clear()


def _phone_text(v) -> str:
    """Một ô số điện thoại về dạng chữ: bỏ '.0' và dấu cách, thêm số 0 đầu cho số 9 chữ số; ô trống thành ''."""
    if v is None or (not isinstance(v, str) and pd.isna(v)):
        return ""
    t = str(v).strip()
    if re.fullmatch(r"\d+\.0", t):
        t = t[:-2]
    t = re.sub(r"[\s.\-]", "", t)
    return "0" + t if re.fullmatch(r"[1-9]\d{8}", t) else t


def _fetch_sheet(key: str) -> pd.DataFrame:
    """Đọc 1 sheet, chuẩn hóa cột Ngày / Bưu Cục, ép kiểu số cho các cột còn lại.

    Đọc toàn bộ sheet qua export CSV — không giới hạn range hay số dòng, nên khi
    Google Sheet có thêm ngày mới là dashboard tự lấy được, không phải sửa code.
    """
    resp = requests.get(make_csv_url(SHEET_LINKS[key]), timeout=30)
    resp.raise_for_status()
    df = pd.read_csv(io.BytesIO(resp.content))
    df.columns = df.columns.astype(str).str.strip().str.replace("\xa0", " ", regex=False)
    df = df.loc[:, ~df.columns.str.match(r"^Unnamed")]
    # Google Sheet có thể có hai cột cùng tên. Khi đó df["X"] trả về DataFrame chứ
    # không phải Series, làm mọi phép float()/sum() phía sau đổ vỡ. Giữ cột đầu tiên.
    df = df.loc[:, ~df.columns.duplicated(keep="first")]
    if df.empty:
        return df

    dcol = pick_col(df, DATE_KEYS, exclude=DATE_EXCLUDE)
    bcol = pick_col(df, BC_KEYS)
    df["Ngày"] = parse_dates(df[dcol]) if dcol else pd.NaT
    # Sheet Lương ghi kèm mã bưu cục ('21419000 - (QBI) Đồng Thuận'): bỏ mã để khớp tên ở các sheet khác.
    df["Bưu Cục"] = (df[bcol].astype(str).str.strip().str.replace(r"^\d+\s*-\s*", "", regex=True)
                     if bcol else "Chưa phân loại")

    # Số điện thoại: Google Sheet lưu dạng số nên CSV mất số 0 đầu (0945762447 → 945762447) và app từng
    # hiển thị "945,762,447". Giữ dạng chữ và thêm lại số 0 cho số 9 chữ số.
    phone_cols = [c for c in df.columns if norm(c) in {"sdt", "so dien thoai", "dien thoai", "phone", "so dt"}]
    for col in phone_cols:
        df[col] = df[col].map(_phone_text)
    keep_text = {pick_col(df, [[h]]) for h in TEXT_HINTS}
    for col in df.columns:
        if col in {dcol, bcol, "Ngày", "Bưu Cục", *phone_cols} or df[col].dtype.kind in "if":
            continue
        # pick_col chỉ trả cột ĐẦU TIÊN khớp; cột tên đúng bằng từ gợi ý (vd. "Nơi vi phạm" đứng sau
        # "ID Nơi vi phạm") cũng phải giữ dạng chữ.
        if col in keep_text or norm(col) in TEXT_HINTS:
            df[col] = df[col].astype(str).str.strip()
        else:
            df[col] = _parse_num_col(df[col])
    return df


def safe_load(key: str) -> pd.DataFrame:
    """Đọc sheet, nuốt lỗi thành bảng rỗng nhưng GHI LẠI lý do thật.

    Trước đây lỗi bị nuốt hoàn toàn nên một nguồn khai báo thiếu link vẫn chỉ hiện
    'không đọc được', rất khó tìm ra. Nay lý do được lưu để hiển thị ở thanh bên.
    """
    errors = st.session_state.setdefault("load_errors", {})
    if key not in SHEET_LINKS:
        errors[key] = f"Chưa khai báo link cho nguồn '{key}' trong SHEET_LINKS."
        return pd.DataFrame()
    if key in errors:          # prefetch_sheets đã thử và thất bại ở lượt chạy này
        return pd.DataFrame()
    try:
        df = load_sheet(key)
    except Exception as exc:  # noqa: BLE001
        errors[key] = f"{type(exc).__name__}: {exc}"
        return pd.DataFrame()
    if _BC_CANON and not df.empty and "Bưu Cục" in df.columns:
        df = df.assign(**{"Bưu Cục": df["Bưu Cục"].map(lambda v: _BC_CANON.get(norm(v), v))})
    return df


# Tên bưu cục chuẩn: norm(tên) -> cách viết xuất hiện nhiều nhất trên mọi sheet.
# Sheet hay gõ lệch ('(QBI) Đông Thuận' thiếu dấu, '( QBI ) Đồng Thuận' thừa dấu cách),
# nếu không gộp thì bộ lọc hiện hai mục cho cùng một bưu cục.
@st.cache_resource
def _bc_canon_store() -> dict:
    """Giữ bảng tên bưu cục chuẩn giữa các lần chạy lại (app.py chạy lại từ đầu mỗi lần bấm)."""
    return {"map": {}, "ver": None}


_BC_CANON: dict[str, str] = _bc_canon_store()["map"]


def build_bc_canon() -> None:
    # chỉ dựng lại khi có sheet được tải bản mới (trước đây đếm lại tên bưu cục của mọi sheet ở MỖI lần bấm)
    store = _bc_canon_store()
    ver = tuple(sorted((k, v[0]) for k, v in list(_SHEET_CACHE.items()) if isinstance(v, tuple) and v))
    if _BC_CANON and store["ver"] == ver:
        return
    counts: dict[str, Counter] = {}
    for key in SHEET_LINKS:
        try:
            df = load_sheet(key)
        except Exception:  # noqa: BLE001  (lỗi đã ghi ở prefetch_sheets)
            continue
        if df.empty or "Bưu Cục" not in df.columns:
            continue
        for name, n in df["Bưu Cục"].astype(str).str.strip().value_counts().items():
            if name and name.lower() != "nan":
                counts.setdefault(norm(name), Counter())[name] += n
    moi = {k: c.most_common(1)[0][0] for k, c in counts.items() if k}
    # cập nhật tại chỗ (không xóa trước) để người khác đang xem không gặp bảng rỗng giữa chừng
    _BC_CANON.update(moi)
    for k in [k for k in _BC_CANON if k not in moi]:
        _BC_CANON.pop(k, None)
    store["ver"] = ver


def prefetch_sheets() -> None:
    """Tải song song mọi sheet chưa có trong cache (trước đây tải lần lượt từng cái).
    Sheet đã cache thì trả về gần như tức thì; sheet lỗi được ghi vào load_errors."""
    st.session_state["load_errors"] = {}
    keys = [k for k in SHEET_LINKS]
    ctx = get_script_run_ctx()

    def _work(key: str):
        if ctx is not None:
            add_script_run_ctx(threading.current_thread(), ctx)
        try:
            load_sheet(key)
            return key, None
        except Exception as exc:  # noqa: BLE001
            return key, f"{type(exc).__name__}: {exc}"

    with ThreadPoolExecutor(max_workers=min(8, len(keys))) as pool:
        for key, err in pool.map(_work, keys):
            if err:
                st.session_state["load_errors"][key] = err
    build_bc_canon()


def rescale_pct(s) -> pd.Series:
    """Nếu sheet lưu 0.85 thay vì 85 thì nhân 100."""
    s = pd.to_numeric(_as_series(s), errors="coerce")
    v = s[s > 0].dropna()
    return s * 100 if (not v.empty and v.max() <= 1.2) else s


def metric_frame(key: str, value_keys, weight_keys=VOL_KEYS,
                 is_pct=True, extra_dim=None) -> pd.DataFrame:
    """Chuẩn hóa 1 sheet về khung: Ngày | Bưu Cục | Giá Trị | Trọng Số | (Chiều)."""
    df = safe_load(key)
    cols = ["Ngày", "Bưu Cục", "Giá Trị", "Trọng Số"]
    if df.empty:
        return pd.DataFrame(columns=cols)
    vcol = pick_col(df, value_keys)
    if vcol is None:
        return pd.DataFrame(columns=cols)
    wcol = pick_col(df, weight_keys, exclude=[vcol]) if weight_keys else None
    out = pd.DataFrame({
        "Ngày": df["Ngày"],
        "Bưu Cục": df["Bưu Cục"],
        "Giá Trị": rescale_pct(df[vcol]) if is_pct else pd.to_numeric(df[vcol], errors="coerce"),
        "Trọng Số": pd.to_numeric(df[wcol], errors="coerce").fillna(0) if wcol else 1.0,
    })
    if extra_dim:
        ecol = pick_col(df, extra_dim)
        out["Chiều"] = df[ecol].astype(str).str.strip() if ecol else "Chung"
    return out.dropna(subset=["Ngày"])


# ═══════════════════════════════════════════════════════════════════════
# 4. LỌC PHẠM VI & SO SÁNH KỲ
# ═══════════════════════════════════════════════════════════════════════
def scope(df: pd.DataFrame, bc: str) -> pd.DataFrame:
    """Phạm vi 'Tất cả' lấy THẲNG dòng tổng của sheet, không tự cộng các bưu cục.
    Nếu cộng hết mọi dòng thì sản lượng bị đếm gấp đôi vì dòng tổng nằm lẫn trong dữ liệu."""
    if df is None or df.empty or "Bưu Cục" not in df.columns:
        return df if df is not None else pd.DataFrame()
    if bc and bc != "Tất cả":
        return df[df["Bưu Cục"].map(norm) == norm(bc)]
    totals = df[df["Bưu Cục"].map(is_total_row)]
    return totals if not totals.empty else df[~df["Bưu Cục"].map(is_total_row)]


def bc_options(*frames) -> list[str]:
    vals: set[str] = set()
    for f in frames:
        if f is not None and not f.empty and "Bưu Cục" in f.columns:
            vals |= set(f["Bưu Cục"].dropna().astype(str).str.strip())
    vals = {v for v in vals
            if v and v.lower() not in ("nan", "chưa phân loại") and not is_total_row(v)}
    # Gộp các cách viết khác nhau của cùng một bưu cục (khác dấu, khác khoảng trắng).
    by_key: dict[str, str] = {}
    for v in sorted(vals):
        by_key.setdefault(norm(v), _BC_CANON.get(norm(v), v))
    return ["Tất cả"] + sorted(by_key.values())


def sl(df: pd.DataFrame, a, b) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame(columns=df.columns if df is not None else [])
    return df[(df["Ngày"] >= a) & (df["Ngày"] <= b)]


def agg(df: pd.DataFrame, a, b, how: str = "wavg") -> float:
    s = sl(df, a, b)
    if s.empty:
        return 0.0
    if how == "wavg":
        return wavg(s["Giá Trị"], s["Trọng Số"])
    return float(pd.to_numeric(_as_series(s["Giá Trị"]), errors="coerce").sum())


@st.cache_resource
def _memo_store() -> dict:
    return {}


def memo(fn):
    """Nhớ kết quả theo nội dung tham số (DataFrame băm theo giá trị), dùng chung cho mọi người xem.
    Streamlit chạy lại toàn bộ app.py mỗi lần bấm; số liệu không đổi thì dùng lại kết quả cũ thay vì tính lại
    (dựng biểu đồ plotly, gom số liệu theo ngày/tuần/tháng). DataFrame trả về là bản sao; figure plotly
    trả về KHÔNG được sửa tiếp sau khi lấy ra."""
    store = _memo_store()

    def wrapper(*args, **kw):
        h = hashlib.sha1(fn.__name__.encode())
        for a in list(args) + [kw[k] for k in sorted(kw)]:
            if isinstance(a, (pd.DataFrame, pd.Series)):
                h.update(pd.util.hash_pandas_object(a, index=True).values.tobytes())
                h.update(repr(list(a.columns) if isinstance(a, pd.DataFrame) else a.name).encode())
            else:
                h.update(repr(a).encode())
        key = h.hexdigest()
        out = store.get(key)
        if out is None:
            out = fn(*args, **kw)
            if len(store) >= 600:
                store.pop(next(iter(store)))
            store[key] = out
        return out.copy() if isinstance(out, (pd.DataFrame, dict)) else out
    wrapper.__name__ = fn.__name__
    return wrapper


def period_bounds(ref_date) -> dict:
    """Khung ngày của từng kỳ, tính tới ngày `ref`: kỳ trước lấy CÙNG SỐ NGÀY tính từ đầu kỳ."""
    ref = pd.to_datetime(ref_date)
    w_a = ref - timedelta(days=ref.weekday())
    w1_a = w_a - timedelta(days=7)
    m_a = ref.replace(day=1)
    m1_a = (m_a - timedelta(days=1)).replace(day=1)
    return {"n": (ref, ref), "n1": (ref - timedelta(days=1),) * 2,
            "w": (w_a, ref), "w1": (w1_a, w1_a + (ref - w_a)),
            "m": (m_a, ref), "m1": (m1_a, min(m1_a + (ref - m_a), m_a - timedelta(days=1)))}


def period_ky(ref_date, key: str) -> str:
    """Nhãn thời gian của ô so sánh kỳ: 'Ngày 05/11/2026 · so với 04/11'."""
    b = period_bounds(ref_date)
    (a, z), (pa, pz) = b[key], b[key + "1"]
    prev = f"{pa:%d/%m}" if pa == pz else f"{pa:%d/%m}–{pz:%d/%m}"
    return f"{fmt_ky(a, z)} · so với {prev}"


@memo
def get_period_data(df: pd.DataFrame, ref_date, how: str = "wavg") -> dict:
    """So sánh N vs N-1, W vs W-1, M vs M-1.

    Lưu ý quan trọng: kỳ này và kỳ trước dùng KHUNG BẰNG NHAU (cùng số ngày tính từ đầu kỳ).
    Nếu lấy tuần này từ thứ Hai đến hôm nay (ví dụ 3 ngày) rồi so với tuần trước đủ 7 ngày,
    kết quả luôn báo giảm mạnh dù thực tế không giảm.

    Trả về dict có các khóa: n, n1, w, w1, m, m1 kèm cờ has_* cho biết kỳ đó có dữ liệu hay không.
    """
    ref = pd.to_datetime(ref_date)
    empty_result = {k: 0.0 for k in ("n", "n1", "w", "w1", "m", "m1")}
    empty_result.update({k: False for k in ("has_n", "has_w", "has_m", "has_n1", "has_w1", "has_m1")})
    if df is None or df.empty or "Ngày" not in df.columns:
        return empty_result

    # Mỗi kỳ chỉ tính tới ngày `ref` (ngày cuối của bộ lọc), kỳ trước lấy CÙNG SỐ NGÀY tính từ đầu kỳ,
    # để chọn khoảng ngày trong quá khứ thì không lẫn số của các ngày sau đó, và tuần/tháng đang dở
    # không bị so với cả tuần/tháng trước (doanh thu cộng dồn sẽ luôn báo giảm).
    pb = period_bounds(ref)
    (n_a, n_b), (n1_a, n1_b) = pb["n"], pb["n1"]
    (w_a, w_b), (w1_a, w1_b) = pb["w"], pb["w1"]
    (m_a, m_b), (m1_a, m1_b) = pb["m"], pb["m1"]

    return {
        "n": agg(df, n_a, n_b, how), "n1": agg(df, n1_a, n1_b, how),
        "w": agg(df, w_a, w_b, how), "w1": agg(df, w1_a, w1_b, how),
        "m": agg(df, m_a, m_b, how), "m1": agg(df, m1_a, m1_b, how),
        # has_n/has_w/has_m: kỳ đó CÓ dòng dữ liệu hay không. Không có thì phải hiện "chưa có số",
        # không được hiện 0% (bưu cục không có đơn OPR, hoặc sheet chưa cập nhật ngày đó) rồi báo động sai.
        "has_n": not sl(df, n_a, n_b).empty,
        "has_w": not sl(df, w_a, w_b).empty,
        "has_m": not sl(df, m_a, m_b).empty,
        "has_n1": not sl(df, n1_a, n1_b).empty,
        "has_w1": not sl(df, w1_a, w1_b).empty,
        "has_m1": not sl(df, m1_a, m1_b).empty,
    }


@memo
def daily(df: pd.DataFrame, how: str = "wavg") -> pd.DataFrame:
    """Gộp theo ngày. Tỷ lệ % gộp bằng trung bình có trọng số, số lượng thì cộng."""
    if df is None or df.empty:
        return pd.DataFrame(columns=["Ngày", "Giá Trị", "Trọng Số"])
    if how == "sum":
        g = df.groupby("Ngày", as_index=False)["Giá Trị"].sum()
        g["Trọng Số"] = g["Giá Trị"]
        return g.sort_values("Ngày")
    g = (df.assign(_p=df["Giá Trị"].fillna(0) * df["Trọng Số"])
           .groupby("Ngày", as_index=False).agg(_p=("_p", "sum"), _w=("Trọng Số", "sum")))
    g["Giá Trị"] = np.where(g["_w"] > 0, g["_p"] / g["_w"], np.nan)
    g["Trọng Số"] = g["_w"]
    return g[["Ngày", "Giá Trị", "Trọng Số"]].sort_values("Ngày")


# ═══════════════════════════════════════════════════════════════════════
# 5. THÀNH PHẦN GIAO DIỆN
# ═══════════════════════════════════════════════════════════════════════
def section(title: str):
    st.markdown(f"<div class='section-title'>{esc(title)}</div>", unsafe_allow_html=True)


def note(msg: str):
    st.markdown(f"<div class='note-box'>{esc(msg)}</div>", unsafe_allow_html=True)


# ── Hai bộ KPI: đặt tên rõ ràng ở mọi ô số / biểu đồ ───────────────────────────────────────────────
KPI_DINH_NGHIA = {
    "KPI vận hành": "KPI vận hành: mốc từ sheet KPI (theo tháng và bưu cục), so với số của ngày / kỳ đang xem. "
                    "Gồm %GTC tổng, %GTC TikTok, ODR, OPR, tỷ lệ trả hàng, GTB, doanh thu.",
    "KPI công ty": "KPI công ty: mốc công ty chấm theo THÁNG từ sheet KPI công ty, so với lũy kế tháng. "
                   "Gồm %GTC Sameday (hàng mới ca 1 + ca 2), %FD (trả hàng), Lost Rate (3 nhóm đơn lỗi), "
                   "số NV thâm niên trên 3 tháng.",
    "Mục tiêu": "Mục tiêu %GTC của nhân viên: 80% (mốc xếp hạng / thưởng ở tab Năng Suất Nhân viên).",
}
_KPI_TEN = ["KPI vận hành"]      # bộ KPI đang vẽ; tab KPI công ty đổi tạm sang "KPI công ty"


def kpi_ten() -> str:
    return _KPI_TEN[0]


def metric_card(title: str, value: str, delta: float | None = None, unit: str = "%",
                higher_is_better: bool = True, has_prev: bool = True,
                accent: bool = False, sub: str = "", ky: str = "", spark=None,
                target: float | None = None, actual: float | None = None, spark_fmt: str = "%d/%m") -> str:
    """Ô số liệu: nền trắng, đổ bóng, bo góc 8px, viền trái màu.
    `ky`: mốc thời gian của con số (vd. 'Ngày 05/11/2026', '01/11 – 05/11/2026'), hiện thành nhãn nhỏ dưới tên.
    `spark`: chuỗi (ngày, giá trị) của SPARK_DAYS ngày có số liệu gần nhất -> đường xu hướng nhỏ cuối ô.
    `target` + `actual`: ô có KPI -> viền trái và màu con số theo ĐẠT/CHƯA ĐẠT KPI (không theo hướng tăng giảm),
    kèm dòng "KPI ≥ x% · thiếu y%". Dòng ▲▼ vẫn là thay đổi so với kỳ trước. Không có KPI -> viền trung tính."""
    cls, dhtml = "", ""
    if delta is None:
        dhtml = f"<div class='m-delta flat'>{esc(sub)}</div>" if sub else ""
    elif not has_prev:
        dhtml = "<div class='m-delta flat'>chưa có dữ liệu kỳ trước</div>"
    else:
        good = (delta > 0) == higher_is_better
        flat = abs(delta) < 1e-9
        dcls = "flat" if flat else ("up" if good else "down")
        arrow = "" if flat else ("▲" if delta > 0 else "▼")
        if unit == "%":
            txt = f"{arrow} {abs(delta):,.2f}%"
        elif unit == "đ":
            txt = f"{arrow} {fmt_money(abs(delta))}"
        else:
            txt = f"{arrow} {fmt_int(abs(delta))}"
        dhtml = f"<div class='m-delta {dcls}'>{txt} {esc(sub)}</div>"
    vcls, kpihtml = ("accent", "") if accent else ("", "")
    if accent:
        cls = "accent"
    if target is not None and actual is not None and pd.notna(actual):
        dat = actual >= target if higher_is_better else actual <= target
        cls = vcls = "ok" if dat else "bad"
        gap = abs(actual - target)
        if unit == "%":
            gtxt = f"{gap:,.2f}%"
            ktxt = f"{kpi_txt(target)}%"
        elif unit == "đ":
            gtxt, ktxt = fmt_money(gap), fmt_money(target)
        else:
            gtxt, ktxt = fmt_int(gap), fmt_int(target)
        kpihtml = (f"<div class='m-kpi {'ok' if dat else 'bad'}' title='{esc(KPI_DINH_NGHIA[kpi_ten()])}'>"
                   f"{kpi_ten()} ⓘ {'≥' if higher_is_better else '≤'} {ktxt} · "
                   + (f"{'vượt' if higher_is_better else 'thấp hơn'} {gtxt}" if dat else
                      f"{'thiếu' if higher_is_better else 'vượt'} {gtxt}") + "</div>")
    kyhtml = f"<div class='m-ky'>{esc(ky)}</div>" if ky else ""
    return (f"<div class='metric-card {cls}'><div class='m-title'>{esc(title)}</div>{kyhtml}"
            f"<div class='m-value {vcls}{' dai' if len(re.sub(r'<[^>]+>', '', str(value))) >= 12 else ''}'>"
            f"{value}</div>{kpihtml}{dhtml}"
            f"{sparkline_svg(spark, higher_is_better, unit, spark_fmt)}</div>")


SPARK_DAYS = 7     # đường xu hướng nhỏ trong ô số liệu: 7 ngày có số liệu gần nhất


def sparkline_svg(spark, higher_is_better: bool = True, unit: str = "%", dfmt: str = "%d/%m") -> str:
    """Đường xu hướng nhỏ (SVG, không cần thư viện vẽ) cho ô số liệu. `spark`: list (mốc thời gian, giá trị).
    Đường màu trung tính (không tranh màu với trạng thái KPI của ô); chỉ CHẤM CUỐI tô xanh nếu kỳ cuối tốt hơn
    kỳ đầu, đỏ nếu xấu đi. Di chuột xem số từng kỳ."""
    if spark is None:
        return ""
    pts = [(d, float(v)) for d, v in spark if v is not None and pd.notna(v)]
    if len(pts) < 2:
        return ""
    ys = [v for _, v in pts]
    lo, hi = min(ys), max(ys)
    span = (hi - lo) or 1.0
    n = len(pts)
    xy = [(i * 100 / (n - 1), 31 - (v - lo) / span * 26) for i, (_, v) in enumerate(pts)]
    line = " ".join(f"{x:.2f},{y:.2f}" for x, y in xy)
    di = ys[-1] - ys[0]
    dot = PRIMARY if abs(di) < 1e-9 else (SUCCESS if (di > 0) == higher_is_better else DANGER)
    fmt = (lambda v: f"{v:,.2f}%") if unit == "%" else (fmt_money if unit == "đ" else fmt_int)
    tip = " · ".join(f"{pd.Timestamp(d):{dfmt}}: {fmt(v)}" for d, v in pts)
    xe, ye = xy[-1]
    return (f"<svg class='m-spark' viewBox='0 0 100 34' preserveAspectRatio='none' aria-label='{esc(tip)}'>"
            f"<title>{esc(tip)}</title>"
            f"<polyline points='0,34 {line} 100,34' fill='{SPARK_LINE}' fill-opacity='0.08' stroke='none'/>"
            f"<polyline points='{line}' fill='none' stroke='{SPARK_LINE}' stroke-width='2' "
            f"vector-effect='non-scaling-stroke' stroke-linejoin='round' stroke-linecap='round'/>"
            # chấm cuối: đoạn thẳng dài 0 nét tròn -> luôn là chấm tròn dù SVG bị kéo giãn
            f"<polyline points='{xe:.2f},{ye:.2f} {xe:.2f},{ye:.2f}' fill='none' stroke='{dot}' stroke-width='8' "
            f"vector-effect='non-scaling-stroke' stroke-linecap='round'/></svg>")


SPARK_LINE = "#7FA7C2"     # màu đường xu hướng: xanh xám trung tính


def spark_period(frame: pd.DataFrame, end, how: str = "wavg", freq: str = "D"):
    """Chuỗi xu hướng cho ô Ngày / Tuần / Tháng: D = 7 ngày có số liệu gần nhất, W = 8 tuần, M = 6 tháng
    (kỳ cuối là kỳ đang dở, tính tới `end`). Tỷ lệ gộp có trọng số, số lượng thì cộng."""
    if frame is None or frame.empty or "Ngày" not in frame.columns:
        return None
    f = frame[frame["Ngày"] <= pd.to_datetime(end)]
    if f.empty:
        return None
    g = daily(f, how).dropna(subset=["Giá Trị"])
    if freq == "D":
        g = g.tail(SPARK_DAYS)
        return list(zip(g["Ngày"], g["Giá Trị"]))
    so_ky = 8 if freq == "W" else 6
    k = g["Ngày"].dt.to_period("W-SUN" if freq == "W" else "M")
    if how == "sum":
        v = g.groupby(k)["Giá Trị"].sum()
    else:
        p = (g["Giá Trị"] * g["Trọng Số"]).groupby(k).sum()
        w = g["Trọng Số"].groupby(k).sum()
        v = (p / w.where(w > 0)).dropna()
    v = v.tail(so_ky)
    return [(per.start_time, val) for per, val in v.items()]


def spark_of(frame: pd.DataFrame, end, how: str = "wavg"):
    """SPARK_DAYS ngày có số liệu gần nhất (tính tới `end`) của khung Ngày | Giá Trị | Trọng Số."""
    if frame is None or frame.empty or "Ngày" not in frame.columns:
        return None
    f = frame[frame["Ngày"] <= pd.to_datetime(end)]
    if f.empty:
        return None
    g = daily(f, how).dropna(subset=["Giá Trị"]).tail(SPARK_DAYS)
    return list(zip(g["Ngày"], g["Giá Trị"]))


def spark_by_day(s: pd.Series):
    """SPARK_DAYS ngày gần nhất của một chuỗi đã gộp theo ngày (index là ngày)."""
    s = s.dropna().sort_index().tail(SPARK_DAYS)
    return list(zip(s.index, s.values))


_BC_KEY_OF_PAGE = {"van_hanh": "bc_vh", "kinh_doanh": "bc_kd", "van_hanh_event": "bc_ev"}


def _goto(page: str, tab: str | None, bc: str | None) -> None:
    """Chuyển sang trang `page`, mở sẵn tab con `tab`, giữ bưu cục đang xem (gọi trong on_click)."""
    st.session_state["nav_page"] = page
    st.session_state["_nav_changed"] = time.time()
    if tab:
        st.session_state["_goto_tab"] = (page, tab)
    if bc and page in _BC_KEY_OF_PAGE:
        st.session_state[_BC_KEY_OF_PAGE[page]] = bc


def goto_tab(page: str, labels: list[str]) -> str | None:
    """Tab con cần mở sẵn khi vừa bấm link sang `page` (dùng làm default của st.tabs)."""
    want = st.session_state.get("_goto_tab")
    if want and want[0] == page:
        st.session_state.pop("_goto_tab", None)
        return want[1] if want[1] in labels else None
    return None


def link_box(html: str, key: str, page: str, tab: str | None = None, bc: str | None = None) -> None:
    """Hiện một khối HTML (ô số liệu, dòng cảnh báo) bấm được: phủ nút trong suốt lên trên."""
    with st.container(key=f"lnk_{key}"):
        st.markdown(html, unsafe_allow_html=True)
        st.button(f"Xem {tab or page}", key=f"lnkbtn_{key}", on_click=_goto, args=(page, tab, bc),
                  width="stretch")


NO_DATA = "—"     # ô chỉ số khi kỳ đó không có dòng dữ liệu nào (khác với giá trị 0 thật)


def bc_keo_xuong(frame: pd.DataFrame, day, hib: bool, target_of) -> list[dict]:
    """Từng bưu cục trong ngày `day`: giá trị, mốc riêng, sản lượng và mức chỉ số chung tăng thêm nếu
    bưu cục đó đạt mốc riêng. Sắp từ bưu cục kéo chỉ số chung xuống nhiều nhất (xấu nhất) trở đi.
    `target_of(bc)` trả mốc KPI của bưu cục. Sheet không có sản lượng (trọng số = 1) thì không tính mức ảnh hưởng."""
    if frame is None or frame.empty:
        return []
    d = frame[(frame["Ngày"] == pd.to_datetime(day)) & ~frame["Bưu Cục"].map(is_total_row)]
    if d.empty:
        return []
    g = (d.assign(_p=d["Giá Trị"].fillna(0) * d["Trọng Số"])
          .groupby("Bưu Cục").agg(_p=("_p", "sum"), w=("Trọng Số", "sum")))
    g = g[g["w"] > 0]
    if g.empty:
        return []
    co_trong_so = bool((g["w"] > 1).any())
    w_all = float(g["w"].sum())
    out = []
    for bc, r in g.iterrows():
        v, t = float(r["_p"] / r["w"]), float(target_of(bc))
        thieu = (t - v) if hib else (v - t)                       # > 0: chưa đạt mốc riêng
        anh_huong = (float(r["w"]) * thieu / w_all) if co_trong_so and thieu > 0 else None
        out.append({"bc": bc, "v": v, "t": t, "w": float(r["w"]), "thieu": thieu,
                    "anh_huong": anh_huong, "co_trong_so": co_trong_so})
    return sorted(out, key=lambda x: -(x["anh_huong"] if x["anh_huong"] is not None else x["thieu"] / len(g)))


def period_cards(df: pd.DataFrame, ref, unit="%", higher_is_better=True,
                 how="wavg", label="", target: float | None = None):
    """3 ô: Ngày vs N-1, Tuần vs W-1, Tháng vs M-1, tính theo ngày `ref` (ngày cuối của bộ lọc)."""
    p = get_period_data(df, ref, how)
    fmt = (lambda v: f"{v:,.2f}%") if unit == "%" else (
        fmt_money if unit == "đ" else fmt_int)
    don_vi = {"%": "", "đ": " (VNĐ)"}.get(unit, f" ({unit})" if unit else "")
    specs = [("ngày", "n"), ("tuần", "w"), ("tháng", "m")]
    # Ô Ngày: 7 ngày gần nhất; ô Tuần: 8 tuần; ô Tháng: 6 tháng (mỗi ô xu hướng đúng loại kỳ của nó)
    sparks = {"n": spark_period(df, ref, how, "D"), "w": spark_period(df, ref, how, "W"),
              "m": spark_period(df, ref, how, "M")}
    sfmt = {"n": "%d/%m", "w": "tuần %d/%m", "m": "%m/%Y"}
    cols = st.columns(len(specs))
    for col, (t, k) in zip(cols, specs):
        v, d, hp, has = p[k], p[k] - p[k + "1"], p[f"has_{k}1"], p[f"has_{k}"]
        with col:
            st.markdown(metric_card(f"{label}{don_vi} · {t}".strip(" ·"), fmt(v) if has else NO_DATA,
                                    d if has else None, unit, higher_is_better, hp and has,
                                    sub="" if has else "chưa có số liệu kỳ này", ky=period_ky(ref, k),
                                    spark=sparks[k], spark_fmt=sfmt[k], target=target or None,
                                    actual=v if has else None),
                        unsafe_allow_html=True)
    return p


def nguyen_nhan_gtc(bc: str, ngay) -> str:
    """Khi %GTC tổng ngày `ngay` GIẢM so với ngày có số liệu liền trước: HTML liệt kê nguyên nhân —
    sản lượng so với TB 7 ngày trước, ca / loại hàng và 3 nhân viên kéo %GTC xuống nhiều nhất.
    Mức đóng góp (điểm %) = (%GTC hôm nay − mốc so sánh) × tỷ trọng đơn của ca / nhân viên đó trong ngày:
    ca so với chính ca đó ngày trước; nhân viên so với %GTC TB 7 ngày trước của chính người đó.
    Không giảm hoặc thiếu số liệu thì trả ""."""
    ngay = pd.Timestamp(ngay).normalize()
    g = scope(M_GTC, bc)
    if g is None or g.empty:
        return ""
    ngays = sorted(g.loc[g["Ngày"] <= ngay, "Ngày"].unique())
    if len(ngays) < 2 or pd.Timestamp(ngays[-1]) != ngay:
        return ""
    truoc = pd.Timestamp(ngays[-2])
    d0, d1 = g[g["Ngày"] == ngay], g[g["Ngày"] == truoc]
    r0, r1 = wavg(d0["Giá Trị"], d0["Trọng Số"]), wavg(d1["Giá Trị"], d1["Trọng Số"])
    if not (r0 < r1):
        return ""
    dong = []
    # 1. sản lượng so với TB 7 ngày có số liệu trước đó
    tr7 = [pd.Timestamp(x) for x in ngays[-8:-1]]
    vol0 = float(d0["Trọng Số"].sum())
    vol7 = float(g[g["Ngày"].isin(tr7)].groupby("Ngày")["Trọng Số"].sum().mean()) if tr7 else 0.0
    if vol7:
        dong.append(f"Sản lượng <b>{fmt_int(vol0)}</b> đơn, <b>{(vol0 / vol7 - 1) * 100:+.0f}%</b> so với TB 7 ngày "
                    f"trước ({fmt_int(vol7)} đơn/ngày)")
    # 2. ca / loại hàng (sheet Sản lượng theo ca)
    ca = scope(M_CA, bc)
    if ca is not None and not ca.empty and "Chiều" in ca.columns:
        def theo_ca(n):
            x = ca[ca["Ngày"] == n].dropna(subset=["Giá Trị"])
            x = x.assign(_p=x["Giá Trị"] * x["Trọng Số"]).groupby("Chiều").agg(p=("_p", "sum"), w=("Trọng Số", "sum"))
            x = x[x["w"] > 0]
            x["r"] = x["p"] / x["w"]
            return x
        c0, c1 = theo_ca(ngay), theo_ca(truoc)
        if not c0.empty and not c1.empty:
            c = c0.join(c1["r"].rename("r1"), how="inner")
            c["dg"] = (c["r"] - c["r1"]) * c["w"] / c0["w"].sum()
            c = c[c["dg"] < 0].sort_values("dg")
            if not c.empty:
                dong.append("Ca kéo xuống: " + "; ".join(
                    f"<b>{esc(str(k))}</b> {r['r1']:.1f}% → {r['r']:.1f}% (<b>{r['dg']:+.2f}</b> điểm)"
                    for k, r in c.head(3).iterrows()))
    # 3. nhân viên (sheet Năng suất nhân viên): so với %GTC TB 7 ngày trước của chính người đó
    hr = hr_daily(DF_NSGTC)
    if not hr.empty:
        if bc != "Tất cả":
            hr = hr[hr["Bưu cục"].map(norm) == norm(bc)]
        h0 = hr[(hr["Ngày"] == ngay) & (hr["Gán"] > 0)]
        h7 = hr[(hr["Ngày"] < ngay) & (hr["Ngày"] >= ngay - pd.Timedelta(days=7)) & (hr["Gán"] > 0)]
        if not h0.empty and not h7.empty:
            base = h7.groupby("MaNV")[["Gán", "GTC"]].sum()
            base = (base["GTC"] / base["Gán"] * 100).rename("r7")
            x = h0.set_index("MaNV").join(base, how="inner")
            x["r"] = x["GTC"] / x["Gán"] * 100
            x["dg"] = (x["r"] - x["r7"]) * x["Gán"] / h0["Gán"].sum()
            x = x[x["dg"] < 0].sort_values("dg")
            if not x.empty:
                dong.append("Nhân viên kéo xuống: " + "; ".join(
                    f"<b>{esc(str(r['Nhân viên']).split(' · ')[-1])}</b>"
                    + (f" ({esc(str(r['Bưu cục']).replace('(QBI) ', ''))})" if bc == "Tất cả" else "")
                    + f" {r['r7']:.1f}% → {r['r']:.1f}% · {fmt_int(r['Gán'])} đơn gán (<b>{r['dg']:+.2f}</b> điểm)"
                    for _, r in x.head(3).iterrows()))
    if not dong:
        return ""
    return (f"<div class='ghn-alert'><span class='a-tag tag-warn'>VÌ SAO GIẢM</span>"
            f"%GTC ngày {ngay:%d/%m} <b>{r0:.2f}%</b>, giảm <b>{r1 - r0:.2f}</b> điểm so với {truoc:%d/%m} "
            f"({r1:.2f}%)." + "".join(f"<br>• {x}" for x in dong)
            + "<br><span style='font-size:12px;color:#6C757D'>Điểm đóng góp = (%GTC hôm nay − mốc so sánh) × tỷ "
              "trọng đơn trong ngày; ca so với chính ca đó ngày trước, nhân viên so với %GTC TB 7 ngày trước của "
              "chính người đó (sheet Năng suất nhân viên).</span></div>")


def vn_so(df: pd.DataFrame, cols) -> "pd.io.formats.style.Styler":
    """Hiện các cột số `cols` theo kiểu Việt Nam (1.073.500) ở MỌI máy. format="localized" của Streamlit theo
    ngôn ngữ trình duyệt nên máy tiếng Anh ra "1,073,500". Styler chỉ đổi chữ hiển thị, giá trị vẫn là số
    nên bấm tiêu đề cột vẫn sắp xếp đúng. Cột trong column_config không được đặt `format` (sẽ đè lên)."""
    return df.style.format({c: (lambda v: "" if pd.isna(v) else fmt_int(v)) for c in cols if c in df.columns})


def na_dash(df: pd.DataFrame, fmts: dict) -> tuple[pd.DataFrame, dict]:
    """st.dataframe ghi ô trống (NaN/None) thành chữ "None". Với các cột số có ô trống, đổi sẵn thành chữ theo
    `fmts` ({cột: mẫu printf, vd. "%.2f%%"}), ô trống ghi "–", và trả column_config canh phải cho các cột đó."""
    out, cfg = df.copy(), {}
    for c, f in fmts.items():
        if c in out.columns and out[c].isna().any():
            v = pd.to_numeric(out[c], errors="coerce")
            out[c] = ["–" if pd.isna(x) else f % x for x in v]
            cfg[c] = st.column_config.TextColumn(c, alignment="right")
    return out, cfg


def html_table(headers: list[str], rows: list[list[str]], caption: str = "") -> str:
    th = "".join(f"<th>{esc(h)}</th>" for h in headers)
    body = ""
    for r in rows:
        body += "<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>"
    cap = f"<div class='m-title' style='margin-bottom:6px;'>{esc(caption)}</div>" if caption else ""
    return f"{cap}<table class='ghn-table'><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>"


def arrow_span(delta: float, suffix: str, decimals: int = 2, higher_is_better=True) -> str:
    if abs(delta) < 1e-9:
        return f"0{suffix}"
    good = (delta > 0) == higher_is_better
    cls = "up" if good else "down"
    arrow = "▲" if delta > 0 else "▼"
    return f"<span class='{cls}'>{arrow} {abs(delta):,.{decimals}f}{suffix}</span>"


def synced_range_picker(label: str, default_a, default_b, key: str, sync_token=None):
    """Ô chọn khoảng ngày ĐỒNG BỘ với nút 'Chọn nhanh'.

    Streamlit giữ lại giá trị widget theo key, nên nếu chỉ truyền `value` thì đổi
    nút Chọn nhanh sẽ KHÔNG làm ô ngày đổi theo. Cách xử lý: theo dõi lựa chọn
    trước đó, khi người dùng bấm sang lựa chọn khác thì ghi đè thẳng vào
    session_state trước lúc vẽ widget. Nhờ vậy ô ngày luôn khớp nút Chọn nhanh,
    mà người dùng vẫn tự sửa ngày được sau đó.
    """
    da, db = clamp(default_a), clamp(default_b)
    if da > db:
        da = db

    token_key = f"__sync_{key}"
    changed = sync_token is not None and st.session_state.get(token_key) != sync_token
    if changed or key not in st.session_state:
        st.session_state[token_key] = sync_token
        st.session_state[key] = (da.date(), db.date())

    picked = st.date_input(label, min_value=DATA_MIN.date(), max_value=REF_DATE.date(), key=key,
                           format="DD/MM/YYYY")
    if isinstance(picked, (list, tuple)) and len(picked) >= 2:
        return pd.to_datetime(picked[0]), pd.to_datetime(picked[1])
    if isinstance(picked, (list, tuple)) and len(picked) == 1:
        return pd.to_datetime(picked[0]), pd.to_datetime(picked[0])
    return da, db


def date_range_picker(label: str, default_a, default_b, key: str, max_d=None):
    """Ô chọn khoảng ngày. default_a / default_b là giá trị điền sẵn khi mở trang.
    Giá trị luôn được kẹp trong khoảng ngày thực có của dữ liệu. `max_d` cho trang có sheet
    riêng chạy tới ngày muộn hơn REF_DATE (vd. Truy thu ghi ngày kết luận sau ngày số liệu)."""
    hi = max(REF_DATE, pd.to_datetime(max_d)) if max_d is not None else REF_DATE
    da = min(max(pd.to_datetime(default_a), DATA_MIN), hi)
    db = min(max(pd.to_datetime(default_b), DATA_MIN), hi)
    if da > db:
        da = db
    picked = st.date_input(label, [da.date(), db.date()], format="DD/MM/YYYY",
                           min_value=DATA_MIN.date(), max_value=hi.date(), key=key)
    if isinstance(picked, (list, tuple)) and len(picked) >= 2:
        return pd.to_datetime(picked[0]), pd.to_datetime(picked[1])
    if isinstance(picked, (list, tuple)) and len(picked) == 1:
        return pd.to_datetime(picked[0]), pd.to_datetime(picked[0])
    return da, db


def pay_period(ref: pd.Timestamp):
    """Kỳ lương GHN. Kỳ được gọi tên theo THÁNG CHI LƯƠNG, không phải tháng phát sinh.

      Kỳ 20 tháng M : dữ liệu ngày 01–15 tháng M,        chi lương ngày 20 tháng M
      Kỳ 05 tháng M : dữ liệu ngày 16–hết tháng (M-1),   chi lương ngày 05 tháng M

    Ví dụ theo đúng yêu cầu: Kỳ 20 tháng 08 (dữ liệu 01–15/08) so với kỳ liền trước
    là Kỳ 05 tháng 08 — tức dữ liệu từ 16 đến hết tháng 07.
    """
    if ref.day <= 15:
        a = ref.replace(day=1)
        b = ref.replace(day=15)
        name = f"Kỳ 20 · tháng {a:%m/%Y}"          # chi lương 20 tháng này
        prev_b = a - timedelta(days=1)              # ngày cuối tháng trước
        prev_a = prev_b.replace(day=16)             # 16 tháng trước
        # Kỳ này chi lương ngày 05 của THÁNG NÀY, nên gọi theo tháng của `a`.
        prev_name = f"Kỳ 05 · tháng {a:%m/%Y}"
    else:
        a = ref.replace(day=16)
        b = month_end(a)
        pay_month = b + timedelta(days=1)           # chi lương ngày 05 tháng sau
        name = f"Kỳ 05 · tháng {pay_month:%m/%Y}"
        prev_a, prev_b = ref.replace(day=1), ref.replace(day=15)
        prev_name = f"Kỳ 20 · tháng {prev_a:%m/%Y}"
    return a, b, name, prev_a, prev_b, prev_name


LABEL_FONT = dict(size=11)


fig_cache = memo   # biểu đồ plotly: xem memo


def point_labels(values, fmt, max_labels: int = 16, offset: int = 0) -> list[str]:
    """Nhãn dữ liệu cho TỪNG điểm, không bỏ điểm nào (theo yêu cầu: hiển thị nhãn đầy đủ).
    `max_labels`, `offset` giữ lại cho tương thích chỗ gọi cũ, không còn dùng để lược nhãn."""
    return [fmt(v) if v is not None and pd.notna(v) else "" for v in values]


def key_labels(values, fmt, target: float | None = None, hib: bool = True) -> list[str]:
    """Nhãn cho biểu đồ đường: ghi số ở TỪNG ngày (theo yêu cầu hiển thị đầy đủ số liệu các ngày).
    `target`, `hib` giữ cho tương thích chỗ gọi cũ."""
    return [fmt(v) if v is not None and pd.notna(v) else "" for v in values]


def zoom_range(values, pct: bool = True, pad_min: float = 2.0) -> list[float] | None:
    """Khung trục tung cho biểu đồ ĐƯỜNG theo dữ liệu (kèm KPI): min − lề, max + lề.
    Đường không bắt buộc bắt đầu từ 0 như cột; trục từ 0 làm các chỉ số sát 100% (ODR, GTC) thành đường phẳng."""
    v = pd.to_numeric(pd.Series(list(values)), errors="coerce").dropna()
    if v.empty:
        return None
    lo, hi = float(v.min()), float(v.max())
    pad = max((hi - lo) * 0.18, pad_min if pct else (abs(hi) * 0.05 or 1.0))
    lo, hi = lo - pad, hi + pad * 1.4      # lề trên rộng hơn cho nhãn số
    if pct:
        lo, hi = max(lo, 0.0), min(hi, 105.0)
    else:
        lo = max(lo, 0.0) if float(v.min()) >= 0 else lo
    return [lo, hi]


KPI_LINE = dict(color="#495057", width=1.5, dash="dash")    # đường KPI: nét đứt xám đậm (đỏ dành cho "không đạt")
COL_VOL = "#B8C1CC"      # cột sản lượng / đơn gán: xám trung tính, để cột GTC (xanh) nổi rõ bên cạnh
COL_MAIN = CAT[0]        # chuỗi chính của biểu đồ (đường %GTC, cột kỳ này…); PRIMARY giữ cho tiêu đề / giao diện
COL_GTC = COL_MAIN       # cột đơn GTC: xanh dương
COL_PREV = "#B8C1CC"     # kỳ trước / cùng kỳ: xám (kỳ này mang màu)
COL_GAN = CAT[3]         # % gán: tím
COL_LTC = CAT[2]         # đơn LTC: xanh ngọc


def two_row_fig(x, bars: list, lines: list, title: str, target: float | None = None, hib: bool = True,
                line_pct: bool = True, line_title: str = "Tỷ lệ (%)", bar_title: str = "Số đơn",
                barmode: str = "group", line_fmt=None, height: int = 500, target_name: str | None = None,
                x_date: bool = True):
    """`target_name`: tên đường mốc (mặc định là tên KPI vận hành; mốc riêng như "Mục tiêu NV" thì truyền vào).
    Thay biểu đồ hai trục: hàng trên là ĐƯỜNG (tỷ lệ / tiền) với trục được phóng theo dữ liệu và đường KPI,
    hàng dưới là CỘT (số đơn) trục từ 0; hai hàng dùng chung trục ngày.
    bars: [(tên, y, màu)], lines: [(tên, y, màu, ký hiệu)]."""
    fmt = line_fmt or (pct_label if line_pct else money_label)
    x = list(x)
    if x_date and len(x) == 1:
        # Một ngày: trục ngày làm cột mảnh như sợi chỉ (không thấy cột) -> ghi ngày thành chữ, trục dạng nhãn.
        x, x_date = [pd.Timestamp(x[0]).strftime("%d/%m")], False
    hx = "%{x|%d/%m}" if x_date else "%{x}"
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.55, 0.45], vertical_spacing=0.07)
    nhieu = len(list(x)) > 10
    for name, y, color in bars:
        fig.add_trace(go.Bar(x=x, y=y, name=name, marker_color=color, marker_line_width=0,
                             text=point_labels(y, num_label), textposition="outside", cliponaxis=False,
                             textangle=-90 if nhieu else 0, textfont=dict(color=MUTED, **LABEL_FONT),
                             hovertemplate=hx + "<br>" + name + " %{y:,.0f}<extra></extra>"), row=2, col=1)
    tat_ca = []
    for name, y, color, sym in lines:
        yy = list(y)
        tat_ca += yy
        fig.add_trace(go.Scatter(x=x, y=yy, name=name, mode="lines+markers+text", line=dict(color=color, width=3),
                                 marker=dict(size=7, symbol=sym, line=dict(width=1.5, color="#FFF")),
                                 text=key_labels(yy, fmt, target, hib), textposition="top center",
                                 textfont=dict(color=color, **LABEL_FONT), cliponaxis=False,
                                 hovertemplate=hx + "<br>" + name + " %{y:,.2f}<extra></extra>"), row=1, col=1)
    xs = list(x)
    if target and xs:
        tat_ca.append(target)
        fig.add_trace(go.Scatter(x=[xs[0], xs[-1]], y=[target, target], mode="lines",
                                 name=f"{target_name or kpi_ten()} {kpi_txt(target)}{'%' if line_pct else ''}", hoverinfo="skip",
                                 line=KPI_LINE),
                      row=1, col=1)
    rng = zoom_range(tat_ca, line_pct)
    fig.update_yaxes(title_text=line_title, row=1, col=1, ticksuffix="%" if line_pct else "",
                     **({"range": rng} if rng else {}))
    if not line_pct and rng:
        tv = list(np.linspace(rng[0], rng[1], 4))[1:]      # 3 vạch, ghi kiểu "450 nghìn" / "12,2 tr"
        fig.update_yaxes(tickvals=tv, ticktext=[money_label(v) for v in tv], row=1, col=1)
    bmax = max([float(np.nan_to_num(pd.to_numeric(pd.Series(list(y)), errors="coerce").max()))
                for _, y, _ in bars] + [1.0])
    fig.update_yaxes(title_text=bar_title, row=2, col=1, range=[0, bmax * 1.3])
    fig.update_layout(title=title, height=height, barmode=barmode, bargap=0.25)
    if not x_date:
        fig.update_xaxes(type="category")
    if len(x) == 1:
        fig.update_layout(bargap=0.6)      # một nhóm cột: không để cột tràn hết chiều ngang
    return fig


def label_layout(series_values: list, gap: float = 12.0) -> list[tuple[str, int]]:
    """Vị trí nhãn cho biểu đồ nhiều đường: đường nằm sát ngay dưới một đường khác thì ghi nhãn
    phía dưới và so le điểm ghi nhãn, tránh hai hàng nhãn chồng lên nhau. Trả (textposition, offset)."""
    means = [float(pd.to_numeric(pd.Series(v), errors="coerce").mean()) for v in series_values]
    out = []
    for i, m in enumerate(means):
        sat_tren = any(j != i and 0 <= mj - m < gap and (mj > m or j < i) for j, mj in enumerate(means))
        out.append(("bottom center", 1) if sat_tren else ("top center", 0))
    return out


def kpi_txt(v) -> str:
    """Mốc KPI gọn: tối đa 2 số lẻ (74.5697 → 74.57), mốc rất nhỏ giữ 3 chữ số có nghĩa (0.051527 → 0.0515)."""
    v = float(v)
    return f"{v:.3g}" if 0 < abs(v) < 1 else f"{round(v, 2):g}"


def pct_label(v) -> str:
    return f"{v:.1f}%"


def num_label(v) -> str:
    return fmt_int(v)


def money_label(v) -> str:
    return fmt_money(v, full=False)


def line_chart(df: pd.DataFrame, title: str, color: str, unit="%", target: float | None = None,
               y_title: str | None = None, hib: bool = True):
    if df is None or df.empty:
        note(f"Chưa có dữ liệu: {title}")
        return
    g = daily(df) if unit == "%" else daily(df, "sum")
    plot_chart(_line_fig(g, title, color, unit, target, y_title, hib), width="stretch")
    if len(g) < 2:
        st.caption("Mới có 1 ngày dữ liệu nên chưa vẽ được đường diễn biến.")


@fig_cache
def _line_fig(g: pd.DataFrame, title: str, color: str, unit: str, target, y_title, hib=True):
    fig = px.line(g, x="Ngày", y="Giá Trị", markers=True, title=title)
    fig.update_traces(line=dict(color=color, width=3),
                      marker=dict(size=7, color=color, line=dict(width=2, color="#FFF")),
                      mode="lines+markers+text",
                      text=key_labels(g["Giá Trị"], pct_label if unit == "%" else num_label, target, hib),
                      textposition="top center", textfont=dict(color=color, **LABEL_FONT),
                      cliponaxis=False)
    if target:
        fig.add_hline(y=target, line_dash="dash", line_color=KPI_LINE["color"], line_width=1.5,
                      annotation_text=f"{kpi_ten()} {kpi_txt(target)}{'%' if unit == '%' else ''}",
                      annotation_position="top right", annotation_font=dict(size=11, color=KPI_LINE["color"]))
    fig.update_yaxes(ticksuffix="%" if unit == "%" else "",
                     title_text=y_title or ("Tỷ lệ (%)" if unit == "%" else "Giá trị"))
    fig.update_xaxes(tickformat="%d/%m", title_text=None)
    fig.update_layout(height=320, showlegend=False, margin=dict(t=90, b=70))
    return fig


def combo_chart(df: pd.DataFrame, title: str, bar_name="Sản lượng", line_name="% GTC",
                target: float | None = None, gan_df: pd.DataFrame | None = None, max_labels: int = 16):
    """Cột sản lượng + đường %GTC (+ đường % gán đơn nếu có `gan_df`) theo ngày, hai trục."""
    if df is None or df.empty:
        note(f"Chưa có dữ liệu: {title}")
        return
    g = daily(df)
    gan = daily(gan_df) if gan_df is not None and not gan_df.empty else None
    plot_chart(_combo_fig(g, title, bar_name, line_name, target, gan, max_labels), width="stretch")


@fig_cache
def _combo_fig(g: pd.DataFrame, title, bar_name, line_name, target, gan, max_labels):
    """Sản lượng (cột, hàng dưới) + %GTC và % gán (đường, hàng trên, trục phóng theo dữ liệu, có đường KPI)."""
    d = g[["Ngày", "Giá Trị", "Trọng Số"]].rename(columns={"Giá Trị": "r"})
    if gan is not None and not gan.empty:
        d = d.merge(gan[["Ngày", "Giá Trị"]].rename(columns={"Giá Trị": "gan"}), on="Ngày", how="left")
    d = d.sort_values("Ngày")
    lines = [(line_name, d["r"], COL_MAIN, "circle")]
    if "gan" in d:
        lines.append(("% Gán đơn", d["gan"], COL_GAN, "diamond"))
    return two_row_fig(d["Ngày"], [(bar_name, d["Trọng Số"], COL_VOL)], lines, title, target, True)


def bc_bar_chart(df: pd.DataFrame, kpi_of=None, higher_is_better=True, title="", ky: str = "", key: str = ""):
    """So sánh chỉ số giữa các bưu cục — thanh ngang, mỗi bưu cục so với KPI RIÊNG của nó.
    `kpi_of(bưu_cục)` trả KPI của bưu cục đó (None nếu không có KPI).
    Có KPI thì cho chọn xem "Chênh so với KPI (điểm)" (mặc định: cột phân kỳ quanh 0, bưu cục tệ nhất trên cùng)
    hoặc "Giá trị" (thanh giá trị + vạch KPI riêng). `key`: khóa riêng của nút chọn ở mỗi biểu đồ."""
    if df is None or df.empty:
        note("Chưa có dữ liệu để so sánh giữa các bưu cục.")
        return
    d = df[~df["Bưu Cục"].map(is_total_row)]
    if d.empty:
        note("Sheet chỉ có dòng tổng, không tách được theo bưu cục.")
        return
    g = (d.assign(_p=d["Giá Trị"].fillna(0) * d["Trọng Số"])
          .groupby("Bưu Cục", as_index=False).agg(_p=("_p", "sum"), w=("Trọng Số", "sum")))
    g = g[g["w"] > 0]
    if g.empty:
        note("Không đủ dữ liệu để so sánh.")
        return
    g["v"] = g["_p"] / g["w"]
    g["kpi"] = [kpi_of(b) if kpi_of else None for b in g["Bưu Cục"]]
    g["kpi"] = pd.to_numeric(g["kpi"], errors="coerce")
    g = g[["Bưu Cục", "v", "kpi"]].reset_index(drop=True)
    if key and g["kpi"].notna().any():
        che_do = st.radio("Xem theo", ["Chênh so với KPI (điểm)", "Giá trị"], horizontal=True,
                          key=f"cmp_{key}", label_visibility="collapsed")
        if che_do.startswith("Chênh"):
            bc_gap_bar(g, title, higher_is_better, ky)
            return
    bc_kpi_bar(g, title, higher_is_better, ky)


def bc_gap_bar(g: pd.DataFrame, title: str, hib: bool, ky: str) -> None:
    """Khoảng cách tới KPI RIÊNG của từng bưu cục (điểm %): dương = tốt hơn KPI (xanh), âm = kém hơn (đỏ).
    Chỉ số càng thấp càng tốt (trả hàng) thì lấy KPI − thực tế để dấu luôn mang nghĩa tốt/xấu như nhau.
    Bưu cục tệ nhất nằm trên cùng. `g`: Bưu Cục | v | kpi."""
    g = g.dropna(subset=["v", "kpi"]).copy()
    if g.empty:
        note(f"Chưa có số liệu: {title}")
        return
    g["gap"] = (g["v"] - g["kpi"]) if hib else (g["kpi"] - g["v"])
    g = g.sort_values("gap", ascending=False)        # Plotly vẽ dòng cuối lên trên: tệ nhất ở trên cùng
    mau = [SUCCESS if x >= 0 else DANGER for x in g["gap"]]
    m = float(g["gap"].abs().max()) or 1.0
    fig = go.Figure(go.Bar(
        x=g["gap"], y=g["Bưu Cục"], orientation="h", marker_color=mau,
        text=[f"<b>{x:+.2f}</b>" for x in g["gap"]], textposition="outside", cliponaxis=False,
        textfont=dict(size=12, color=mau),
        customdata=np.stack([g["v"], g["kpi"]], axis=-1),
        hovertemplate="%{y}<br>Thực tế %{customdata[0]:,.2f}% · " + kpi_ten()
                      + " %{customdata[1]:,.2f}%<br>Chênh %{x:+.2f} điểm<extra></extra>"))
    # cột chữ bên phải: thực tế · KPI riêng (không đè lên cột hay tên bưu cục)
    fig.add_trace(go.Scatter(x=[m * 1.95] * len(g), y=g["Bưu Cục"], mode="text", hoverinfo="skip",
                             text=[f"{v:,.2f}% · KPI {kpi_txt(k)}%" for v, k in zip(g["v"], g["kpi"])],
                             textposition="middle right", cliponaxis=False, textfont=dict(size=12, color=TEXT)))
    fig.add_vline(x=0, line_color=TEXT, line_width=1.5)
    fig.update_xaxes(range=[-m * 1.6, m * 4.1], zeroline=False, showgrid=True,
                     tickvals=[-m, 0, m], ticktext=[f"−{m:.1f}", "0", f"+{m:.1f}"],
                     title_text="Điểm % so với KPI riêng (" + ("dương: vượt KPI" if hib else "dương: thấp hơn KPI, tốt")
                                + ")")
    fig.update_layout(title=f"{title} · chênh so với {kpi_ten()} riêng", showlegend=False,
                      height=max(240, 70 * len(g) + 170), margin=dict(l=20, r=20, t=90, b=60), bargap=0.45)
    plot_chart(fig, ky=ky, width="stretch")


def bc_kpi_bar(g: pd.DataFrame, title: str, hib: bool, ky: str, fmt=lambda v: f"{v:,.2f}%",
               x_suffix: str = "%", tong_col: str | None = None, don_vi: str = "") -> None:
    """Thanh ngang theo bưu cục, mỗi bưu cục một KPI riêng: tô xanh nếu đạt, đỏ nếu chưa; vạch KPI riêng
    từng bưu cục và nhãn 'KPI x'. `g`: Bưu Cục | v | kpi.
    `tong_col`: cột tổng (vd. tổng số NV) vẽ thành thanh xám phía sau, nhãn ghi 'v/tổng đơn_vị'."""
    g = g.dropna(subset=["v"]).copy()
    if g.empty:
        note(f"Chưa có số liệu: {title}")
        return
    # Sắp theo khoảng cách tới KPI: bưu cục kém nhất nằm TRÊN CÙNG (Plotly vẽ hàng cuối danh sách ở trên).
    g["_gap"] = [((v - k) if hib else (k - v)) if pd.notna(k) else 0.0 for v, k in zip(g["v"], g["kpi"])]
    g = g.sort_values("_gap", ascending=False)
    ok = [(v >= k) == hib if pd.notna(k) else None for v, k in zip(g["v"], g["kpi"])]
    mau = [PRIMARY if o is None else (SUCCESS if o else DANGER) for o in ok]
    fig = go.Figure()
    if tong_col:
        fig.add_trace(go.Bar(x=g[tong_col], y=g["Bưu Cục"], orientation="h", marker_color="#E9ECEF",
                             name="Tổng", hovertemplate="%{y}<br>Tổng %{x:,.0f} " + don_vi + "<extra></extra>"))
    fig.add_trace(go.Bar(x=g["v"], y=g["Bưu Cục"], orientation="h", name="Thực tế", marker_color=mau,
                         hovertemplate="%{y}<br>Thực tế %{x:,.3f}<extra></extra>"))
    if tong_col:
        fig.update_layout(barmode="overlay")
    co_kpi = g[g["kpi"].notna()]
    if not co_kpi.empty:
        # Vạch KPI riêng từng bưu cục, KHÔNG ghi chữ trên vạch (chữ đè lên cột); KPI ghi ở nhãn bên phải.
        fig.add_trace(go.Scatter(x=co_kpi["kpi"], y=co_kpi["Bưu Cục"], mode="markers", name=kpi_ten(),
                                 marker=dict(symbol="line-ns", size=30, line=dict(width=3, color=KPI_LINE["color"])),
                                 hovertemplate="%{y}<br>" + kpi_ten() + " %{x}<extra></extra>"))
    x_max = float(max(g["v"].max(), co_kpi["kpi"].max() if not co_kpi.empty else 0,
                      g[tong_col].max() if tong_col else 0)) or 1.0
    # Nhãn gom ở cột bên phải biểu đồ: "thực tế / KPI", không bị vạch KPI cắt ngang.
    nhan = []
    for _, r in g.iterrows():
        v_txt = f"{fmt(r['v'])}/{fmt(r[tong_col])} {don_vi}".strip() if tong_col else fmt(r["v"])
        nhan.append(f"<b>{v_txt}</b>" + (f"  ·  {kpi_ten()} {kpi_txt(r['kpi'])}{x_suffix}" if pd.notna(r["kpi"]) else ""))
    fig.add_trace(go.Scatter(x=[x_max * 1.04] * len(g), y=g["Bưu Cục"], mode="text", text=nhan,
                             textposition="middle right", hoverinfo="skip", cliponaxis=False,
                             textfont=dict(size=12, color=[m if m != PRIMARY else TEXT for m in mau])))
    fig.update_xaxes(range=[0, x_max * 1.75], ticksuffix=x_suffix, showgrid=False)
    if not x_suffix:     # số người: vạch trục là số nguyên
        fig.update_xaxes(tickformat=",d", dtick=max(1, round(x_max / 5)))
    fig.update_layout(title=title, showlegend=False, height=max(240, 70 * len(g) + 170),
                      margin=dict(l=20, r=20, t=90, b=50), bargap=0.45)
    plot_chart(fig, ky=ky, width="stretch")


def ve_dich(frame: pd.DataFrame, b, target: float | None, hib: bool = True, a=None) -> str:
    """Câu "về đích tháng" cho chỉ số tỷ lệ chấm theo tháng: lũy kế từ đầu tháng tới `b`, KPI tháng, và mức cần
    đạt MỖI NGÀY trong các ngày còn lại để lũy kế cả tháng chạm KPI.
    Sản lượng các ngày còn lại ước theo sản lượng TB/ngày đã có trong tháng:
        r = (KPI × (W + W_còn) − lũy_kế × W) ÷ W_còn
    `a`: ngày đầu khoảng đang xem; khác ngày 1 của tháng thì ghi thêm lũy kế tháng (số trên ô khác lũy kế).
    Hết tháng, không có số hoặc không có KPI thì trả ""."""
    if frame is None or frame.empty or not target:
        return ""
    b = pd.Timestamp(b).normalize()
    m0, cuoi = b.replace(day=1), (b + pd.offsets.MonthEnd(0)).normalize()
    con = (cuoi - b).days
    x = sl(frame, m0, b)
    x = x[x["Giá Trị"].notna() & (pd.to_numeric(x["Trọng Số"], errors="coerce") > 0)] if not x.empty else x
    if con <= 0 or x.empty:
        return ""
    w = float(x["Trọng Số"].sum())
    v = wavg(x["Giá Trị"], x["Trọng Số"])
    w_con = w / max(x["Ngày"].nunique(), 1) * con
    r = (target * (w + w_con) - v * w) / w_con
    dau = (f"Lũy kế tháng {v:,.2f}% · " if a is not None and pd.Timestamp(a).normalize() != m0 else "") + "Về đích tháng:"
    if hib:
        if r > 100:
            tot_da = (v * w + 100 * w_con) / (w + w_con)
            return (f"{dau} không thể, kể cả đạt 100% mỗi ngày trong {con} ngày còn lại, tháng chỉ lên "
                    f"được {tot_da:,.2f}%")
        if r <= 0:
            return f"{dau} đã chắc chắn đạt KPI tháng"
        return f"{dau} cần ≥ {r:,.2f}%/ngày trong {con} ngày còn lại"
    if r < 0:
        tot_da = v * w / (w + w_con)
        return (f"{dau} không thể, kể cả 0% mỗi ngày trong {con} ngày còn lại, tháng chỉ xuống được "
                f"{tot_da:,.2f}%")
    if r >= 100:
        return f"{dau} đã chắc chắn đạt KPI tháng"
    return f"{dau} cần ≤ {r:,.2f}%/ngày trong {con} ngày còn lại"


def kpi_progress(name: str, value: float | None, target: float, hib: bool = True, dich: str = "") -> bool | None:
    """Một dòng tiến độ KPI: ô số bên trái (thực tế, KPI, đạt/chưa, thiếu bao nhiêu) và thanh ngang bên phải
    có vùng đỏ/xanh, thanh thực tế và vạch KPI — nhìn là biết KPI bao nhiêu, đang đứng ở đâu.
    hib=False: chỉ số càng thấp càng tốt (tỷ lệ trả hàng). Trả về True/False (đạt/chưa), None nếu không có số."""
    c1, c2 = st.columns([1, 2.3], vertical_alignment="center")
    kpi_line = (f"<span title='{esc(KPI_DINH_NGHIA[kpi_ten()])}'>{kpi_ten()} ⓘ</span> "
                f"{'≥' if hib else '≤'} {kpi_txt(target)}%")
    if value is None:
        with c1:
            st.markdown(f"<div class='kpi-box'><div class='kpi-name'>{esc(name)}</div>"
                        f"<div class='kpi-val muted'>{NO_DATA}</div><div class='kpi-target'>{kpi_line}</div>"
                        f"<span class='kpi-chip'>Chưa có số liệu</span></div>", unsafe_allow_html=True)
        return None
    ok = value >= target if hib else value <= target
    gap = abs(value - target)
    chip = (f"<span class='kpi-chip ok'>ĐẠT · {'vượt' if hib else 'thấp hơn'} {gap:,.2f}%</span>" if ok else
            f"<span class='kpi-chip bad'>CHƯA ĐẠT · {'thiếu' if hib else 'vượt'} {gap:,.2f}%</span>")
    with c1:
        st.markdown(f"<div class='kpi-box {'ok' if ok else 'bad'}'><div class='kpi-name'>{esc(name)}</div>"
                    f"<div class='kpi-val {'ok' if ok else 'bad'}'>{value:,.2f}%</div>"
                    f"<div class='kpi-target'>{kpi_line}</div>{chip}"
                    + (f"<div class='kpi-dich'>{esc(dich)}</div>" if dich else "") + "</div>", unsafe_allow_html=True)
    scale = 100.0 if hib else max(target * 2.0, value * 1.25, 10.0)
    xanh, do = "#E8F6EC", "#FDECEE"
    steps = ([{"range": [0, target], "color": do}, {"range": [target, scale], "color": xanh}] if hib else
             [{"range": [0, target], "color": xanh}, {"range": [target, scale], "color": do}])
    fig = go.Figure(go.Indicator(
        mode="gauge", value=min(float(value), scale), domain={"x": [0, 1], "y": [0.12, 0.62]},
        gauge={"shape": "bullet",
               "axis": {"range": [0, scale], "ticksuffix": "%", "tickfont": {"size": 11, "color": MUTED},
                        "nticks": 11},
               "bar": {"color": SUCCESS if ok else DANGER, "thickness": 0.45},
               "bgcolor": BG, "borderwidth": 0, "steps": steps,
               "threshold": {"line": {"color": TEXT, "width": 3}, "thickness": 1.0, "value": target}}))
    # Nhãn KPI phía trên vạch, nhãn thực tế phía trên đầu thanh (đẩy lệch nếu hai nhãn quá gần nhau).
    xk, xv = target / scale, min(float(value), scale) / scale
    gan = abs(xk - xv) < 0.12
    fig.add_annotation(x=xk, y=0.66, xref="paper", yref="paper", yanchor="bottom", showarrow=False,
                       xanchor=("right" if gan and xk < xv else "left" if gan else "center"),
                       text=f"<b>{kpi_ten()} {kpi_txt(target)}%</b>", font=dict(size=13, color=TEXT))
    # Số thực tế ghi TRONG đầu thanh (chữ trắng); thanh quá ngắn thì ghi ngay sau đầu thanh.
    trong = xv >= 0.15
    fig.add_annotation(x=xv - 0.006 if trong else xv + 0.006, y=0.37, xref="paper", yref="paper",
                       xanchor="right" if trong else "left", yanchor="middle", showarrow=False,
                       text=f"<b>{value:,.2f}%</b>",
                       font=dict(size=13, color="#FFFFFF" if trong else (SUCCESS if ok else DANGER)))
    fig.update_layout(height=130, margin=dict(l=10, r=24, t=8, b=8))
    with c2:
        plot_chart(fig, ky="", width="stretch")
    return ok


# ═══════════════════════════════════════════════════════════════════════
# 5b. XUẤT ẢNH BẢNG XẾP HẠNG (gửi nhân viên mỗi ngày)
# ═══════════════════════════════════════════════════════════════════════
_ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")


def _rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _font(bold: bool, size: int):
    """Phông Liberation Sans đi kèm trong assets/fonts (có đủ dấu tiếng Việt)."""
    name = "LiberationSans-Bold.ttf" if bold else "LiberationSans-Regular.ttf"
    try:
        return ImageFont.truetype(os.path.join(_ASSETS, "fonts", name), size)
    except OSError:
        return ImageFont.load_default()


@st.cache_resource
def _img_store() -> dict:
    return {}


_IMG_CACHE: dict[str, bytes] = _img_store()   # giữ qua các lần chạy lại (xem _sheet_store)


def img_cache(fn):
    """Nhớ ảnh PNG đã vẽ theo nội dung tham số (tối đa 12 ảnh). Dùng cho các hàm vẽ ảnh vì chúng được gọi
    theo yêu cầu (bấm tải/xem trước/gửi), kể cả từ luồng riêng của nút tải mà st.cache_data không hợp."""
    def wrapper(*args, **kw):
        h = hashlib.sha1(fn.__name__.encode())
        for a in list(args) + [kw[k] for k in sorted(kw)]:
            if isinstance(a, pd.DataFrame):
                h.update(pd.util.hash_pandas_object(a, index=True).values.tobytes())
                h.update("|".join(map(str, a.columns)).encode())
            else:
                h.update(repr(a).encode())
        key = h.hexdigest()
        if key not in _IMG_CACHE:
            if len(_IMG_CACHE) >= 12:
                _IMG_CACHE.pop(next(iter(_IMG_CACHE)))
            _IMG_CACHE[key] = fn(*args, **kw)
        return _IMG_CACHE[key]
    wrapper.__name__ = fn.__name__
    return wrapper


MEDAL_RGB = {1: (255, 193, 7), 2: (173, 181, 189), 3: (205, 127, 50)}
MEDAL_BG = {1: (255, 248, 225), 2: (245, 246, 247), 3: (252, 240, 230)}


def _fit_text(d, text: str, font, max_w: float) -> str:
    """Cắt bớt chữ và thêm '…' nếu dài hơn max_w."""
    if d.textlength(text, font=font) <= max_w:
        return text
    while text and d.textlength(text + "…", font=font) > max_w:
        text = text[:-1]
    return text + "…"


def _draw_header(img, d, W: int, title: str, subtitle: str, S: int, head_h: int) -> None:
    """Đầu ảnh dùng chung: nền xanh, logo trên tấm trắng, tiêu đề, dải cam dưới cùng."""
    PAD = 40 * S
    d.rectangle([0, 0, W, head_h], fill=_rgb(PRIMARY))
    d.rectangle([0, head_h - 8 * S, W, head_h], fill=_rgb(ACCENT))
    x_text = PAD
    try:
        logo = Image.open(os.path.join(_ASSETS, "logo.png")).convert("RGBA")
        lh = 72 * S
        logo = logo.resize((round(logo.width * lh / logo.height), lh), Image.LANCZOS)
        px, py = 18 * S, 14 * S
        plate_w, plate_h = logo.width + 2 * px, lh + 2 * py
        y0 = (head_h - 8 * S - plate_h) // 2
        d.rounded_rectangle([PAD, y0, PAD + plate_w, y0 + plate_h], radius=14 * S, fill=(255, 255, 255))
        img.paste(logo, (PAD + px, y0 + py), logo)
        x_text = PAD + plate_w + 36 * S
    except OSError:
        pass
    max_w = W - x_text - PAD
    size = 40
    f_title = _font(True, size * S)
    while size > 26 and d.textlength(title, font=f_title) > max_w:   # tiêu đề dài thì thu nhỏ
        size -= 2
        f_title = _font(True, size * S)
    f_sub = _font(False, 25 * S)
    d.text((x_text, 38 * S), _fit_text(d, title, f_title, max_w), font=f_title, fill=(255, 255, 255))
    d.text((x_text, 38 * S + 62 * S), _fit_text(d, subtitle, f_sub, max_w), font=f_sub,
           fill=(225, 240, 250))


def _png_bytes(img) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=6)   # optimize=True chậm gấp ~3 lần mà chỉ nhẹ hơn ~2%
    return buf.getvalue()


@img_cache
def render_rank_image(rows: pd.DataFrame, title: str, subtitle: str, footer: str,
                      threshold: float = 80.0) -> bytes:
    """Vẽ bảng xếp hạng thành ảnh PNG để gửi nhân viên.
    `rows` gồm các cột: Hạng (int), Nhân viên, Đơn gán, Đơn GTC, %GTC."""
    S = 2                                   # vẽ gấp đôi rồi giữ nguyên độ phân giải cho nét
    W, PAD = 1400 * S, 40 * S
    HEAD_H, TH_H, ROW_H, FOOT_H = 170 * S, 66 * S, 62 * S, 70 * S
    n = len(rows)
    H = HEAD_H + 24 * S + TH_H + ROW_H * n + FOOT_H

    c_primary, c_accent = _rgb(PRIMARY), _rgb(ACCENT)
    c_text, c_muted, c_line = _rgb(TEXT), _rgb(MUTED), _rgb(LINE)
    c_ok, c_zebra = _rgb(SUCCESS), (247, 250, 252)
    medal, medal_bg = MEDAL_RGB, MEDAL_BG

    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    f_th, f_td, f_tdb = _font(True, 22 * S), _font(False, 26 * S), _font(True, 26 * S)
    f_small = _font(False, 21 * S)

    def text_w(t, f):
        return d.textlength(t, font=f)

    def fit(t, f, max_w):
        if text_w(t, f) <= max_w:
            return t
        while t and text_w(t + "…", f) > max_w:
            t = t[:-1]
        return t + "…"

    _draw_header(img, d, W, title, subtitle, S, HEAD_H)

    # ── Cột ──
    x_rank, x_name = PAD + 14 * S, PAD + 130 * S
    r_gan, r_gtc = 790 * S, 945 * S
    x_bar, bar_w = 975 * S, 140 * S
    x_pct_r = 1245 * S

    y = HEAD_H + 24 * S
    d.rectangle([PAD, y, W - PAD, y + TH_H], fill=(232, 243, 250))
    mid = y + TH_H // 2
    d.text((x_rank, mid), "HẠNG", font=f_th, fill=c_primary, anchor="lm")
    d.text((x_name, mid), "NHÂN VIÊN", font=f_th, fill=c_primary, anchor="lm")
    d.text((r_gan, mid), "ĐƠN GÁN", font=f_th, fill=c_primary, anchor="rm")
    d.text((r_gtc, mid), "ĐƠN GTC", font=f_th, fill=c_primary, anchor="rm")
    d.text((x_bar, mid), "%GTC", font=f_th, fill=c_primary, anchor="lm")
    d.text((W - PAD - 14 * S, mid), "MỤC TIÊU ≥ 80%", font=f_th, fill=c_primary, anchor="rm")
    y += TH_H

    # ── Dòng dữ liệu ──
    for i, r in enumerate(rows.itertuples(index=False)):
        rank_no = int(r[0])
        top = rank_no in medal
        bg = medal_bg[rank_no] if top else (c_zebra if i % 2 else (255, 255, 255))
        d.rectangle([PAD, y, W - PAD, y + ROW_H], fill=bg)
        d.line([PAD, y + ROW_H, W - PAD, y + ROW_H], fill=c_line, width=S)
        cy = y + ROW_H // 2
        if top:
            rad = 21 * S
            cx = x_rank + rad
            d.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=medal[rank_no])
            d.text((cx, cy), str(rank_no), font=f_tdb, fill=(255, 255, 255), anchor="mm")
        else:
            d.text((x_rank + 21 * S, cy), str(rank_no), font=f_td, fill=c_muted, anchor="mm")
        name = fit(str(r[1]), f_tdb if top else f_td, r_gan - x_name - 150 * S)
        d.text((x_name, cy), name, font=f_tdb if top else f_td, fill=c_text, anchor="lm")
        d.text((r_gan, cy), f"{fmt_int(int(r[2]))}", font=f_td, fill=c_text, anchor="rm")
        d.text((r_gtc, cy), f"{fmt_int(int(r[3]))}", font=f_td, fill=c_text, anchor="rm")
        pct = float(r[4])
        passed = pct >= threshold
        bh = 16 * S
        d.rounded_rectangle([x_bar, cy - bh // 2, x_bar + bar_w, cy + bh // 2], radius=bh // 2,
                            fill=(233, 236, 239))
        fill_w = max(bh, round(bar_w * min(max(pct, 0.0), 100.0) / 100.0))
        d.rounded_rectangle([x_bar, cy - bh // 2, x_bar + fill_w, cy + bh // 2], radius=bh // 2,
                            fill=c_ok if passed else c_accent)
        d.text((x_pct_r, cy), f"{pct:.2f}%", font=f_tdb, fill=c_ok if passed else c_text, anchor="rm")
        label = "Đạt" if passed else "Chưa"
        pw, ph = 84 * S, 38 * S
        px1 = W - PAD - 14 * S
        d.rounded_rectangle([px1 - pw, cy - ph // 2, px1, cy + ph // 2], radius=ph // 2,
                            fill=c_ok if passed else (233, 236, 239))
        d.text((px1 - pw // 2, cy), label, font=_font(True, 22 * S),
               fill=(255, 255, 255) if passed else c_muted, anchor="mm")
        y += ROW_H

    d.text((PAD, y + FOOT_H // 2), footer, font=f_small, fill=c_muted, anchor="lm")
    d.rectangle([PAD, y + FOOT_H - 4 * S, W - PAD, y + FOOT_H - 1 * S], fill=c_primary)

    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=6)   # optimize=True chậm gấp ~3 lần mà chỉ nhẹ hơn ~2%
    return buf.getvalue()



# Xếp loại %GTC 4 bậc (bảng xếp hạng + ảnh): thay Đạt/Chưa để người chưa tới 80% vẫn thấy bậc kế tiếp cần lên.
XEP_LOAI = [(90.0, "Xuất sắc", "#7048E8"), (80.0, "Đạt", "#2B8A3E"), (70.0, "Cố lên", "#F08C00"),
            (-1e9, "Cảnh báo", "#DC3545")]
BUT_PHA_TOP = 3           # số người tăng %GTC nhiều nhất so với kỳ trước được gắn nhãn "⬆ Bứt phá"


def xep_loai(pct) -> tuple[str, str]:
    """(tên bậc, màu hex) theo %GTC."""
    v = float(pct) if pct is not None and not pd.isna(pct) else 0.0
    for nguong, ten, mau in XEP_LOAI:
        if v >= nguong:
            return ten, mau
    return XEP_LOAI[-1][1], XEP_LOAI[-1][2]


def render_rank_image_ca(rows: pd.DataFrame, ca_ds: list[str], title: str, subtitle: str, footer: str,
                         ca_chon: str | None = None, threshold: float = 80.0) -> bytes:
    """Ảnh bảng xếp hạng có nhóm cột THEO CA và TỔNG, mỗi nhóm 3 cột riêng: Đơn gán · Đơn GTC · %GTC.
    `rows`: Hạng, Nhân viên, rồi mỗi ca c trong `ca_ds` ba cột f"{c}_gan", f"{c}_gtc", f"{c}_pct" (NaN = không làm ca đó),
    và Tổng: "T_gan", "T_gtc", "T_pct". `ca_chon`: ca đang lọc (nhóm cột đó tô nền nhạt)."""
    S = 2
    n_ca = len(ca_ds)
    PAD = 40 * S
    w_gan, w_gtc, w_pct = 112 * S, 112 * S, 122 * S            # bề rộng 3 cột con của mỗi nhóm
    w_nhom = w_gan + w_gtc + w_pct
    x_rank, x_name = PAD + 14 * S, PAD + 100 * S
    co_tag = "but_pha" in rows.columns and rows["but_pha"].notna().any()
    x_ca0 = x_name + (360 + (170 if co_tag else 0)) * S         # mép trái nhóm ca đầu tiên (rộng thêm cho nhãn Bứt phá)
    gap = 16 * S
    x_t0 = x_ca0 + (w_nhom + gap) * n_ca                        # mép trái nhóm Tổng
    w_xl = 190 * S                                              # cột Đánh giá (chấm màu + tên bậc)
    W = x_t0 + w_nhom + 24 * S + w_xl + PAD
    HEAD_H, TH_H, ROW_H, FOOT_H = 170 * S, 96 * S, 62 * S, 70 * S
    n = len(rows)
    H = HEAD_H + 24 * S + TH_H + ROW_H * n + FOOT_H
    c_primary, c_accent = _rgb(PRIMARY), _rgb(ACCENT)
    c_text, c_muted, c_line = _rgb(TEXT), _rgb(MUTED), _rgb(LINE)
    c_ok, c_zebra, c_cam = _rgb(SUCCESS), (247, 250, 252), (184, 98, 0)
    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    f_th, f_grp = _font(True, 19 * S), _font(True, 21 * S)
    f_td, f_tdb = _font(False, 24 * S), _font(True, 24 * S)
    f_small = _font(False, 21 * S)

    def fit(t, f, max_w):
        if d.textlength(t, font=f) <= max_w:
            return t
        while t and d.textlength(t + "…", font=f) > max_w:
            t = t[:-1]
        return t + "…"

    def nhom_x(i):                     # mép trái nhóm i (0..n_ca-1 là các ca, n_ca là Tổng)
        return x_ca0 + (w_nhom + gap) * i if i < n_ca else x_t0

    def cot_phai(i):                   # mép phải 3 cột con của nhóm i
        x0 = nhom_x(i)
        return x0 + w_gan - 10 * S, x0 + w_gan + w_gtc - 10 * S, x0 + w_nhom - 10 * S

    _draw_header(img, d, W, title, subtitle, S, HEAD_H)
    y0 = HEAD_H + 24 * S
    d.rectangle([PAD, y0, W - PAD, y0 + TH_H], fill=(232, 243, 250))
    i_chon = ca_ds.index(ca_chon) if ca_chon in ca_ds else None
    if i_chon is not None:
        d.rectangle([nhom_x(i_chon), y0, nhom_x(i_chon) + w_nhom, y0 + TH_H], fill=(214, 233, 246))
    y_g, y_c = y0 + 28 * S, y0 + 70 * S
    d.text((x_rank, y_c), "HẠNG", font=f_th, fill=c_primary, anchor="lm")
    d.text((x_name, y_c), "NHÂN VIÊN", font=f_th, fill=c_primary, anchor="lm")
    for i in range(n_ca + 1):
        x0 = nhom_x(i)
        d.text((x0 + w_nhom // 2, y_g), ca_ds[i] if i < n_ca else "TỔNG", font=f_grp,
               fill=c_primary if i < n_ca else c_text, anchor="mm")
        d.line([x0 + 6 * S, y_g + 16 * S, x0 + w_nhom - 6 * S, y_g + 16 * S], fill=c_primary, width=S)
        r1, r2, r3 = cot_phai(i)
        d.text((r1, y_c), "GÁN", font=f_th, fill=c_primary, anchor="rm")
        d.text((r2, y_c), "GTC", font=f_th, fill=c_primary, anchor="rm")
        d.text((r3, y_c), "%GTC", font=f_th, fill=c_primary, anchor="rm")
    x_xl = x_t0 + w_nhom + 24 * S
    d.text((x_xl, y_c), "ĐÁNH GIÁ", font=f_th, fill=c_primary, anchor="lm")
    f_tag = _font(True, 17 * S)
    c_bp = _rgb("#C2255C")
    y = y0 + TH_H
    for k, r in enumerate(rows.to_dict("records")):
        rank_no = int(r["Hạng"])
        top = rank_no in MEDAL_RGB
        bg = MEDAL_BG[rank_no] if top else (c_zebra if k % 2 else (255, 255, 255))
        d.rectangle([PAD, y, W - PAD, y + ROW_H], fill=bg)
        if i_chon is not None:
            d.rectangle([nhom_x(i_chon), y, nhom_x(i_chon) + w_nhom, y + ROW_H],
                        fill=tuple(max(0, v - 10) for v in bg))
        d.line([PAD, y + ROW_H, W - PAD, y + ROW_H], fill=c_line, width=S)
        cy = y + ROW_H // 2
        if top:
            rad = 20 * S
            cx = x_rank + rad
            d.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=MEDAL_RGB[rank_no])
            d.text((cx, cy), str(rank_no), font=f_tdb, fill=(255, 255, 255), anchor="mm")
        else:
            d.text((x_rank + 20 * S, cy), str(rank_no), font=f_td, fill=c_muted, anchor="mm")
        f_nm = f_tdb if top else f_td
        tag = f"Bứt phá +{r['but_pha']:.1f}" if pd.notna(r.get("but_pha", np.nan)) else ""
        w_tag = d.textlength(tag, font=f_tag) + 44 * S if tag else 0
        ten = fit(str(r["Nhân viên"]), f_nm, x_ca0 - x_name - 16 * S - (w_tag + 10 * S if tag else 0))
        d.text((x_name, cy), ten, font=f_nm, fill=c_text, anchor="lm")
        if tag:                        # nhãn Bứt phá ngay sau tên
            tx = x_name + d.textlength(ten, font=f_nm) + 10 * S
            th = 30 * S
            d.rounded_rectangle([tx, cy - th // 2, tx + w_tag, cy + th // 2], radius=th // 2, fill=(252, 228, 236))
            ax, ah = tx + 16 * S, 8 * S                # mũi tên lên (font không có ký tự ⬆)
            d.polygon([(ax, cy - ah), (ax - ah, cy + 1 * S), (ax + ah, cy + 1 * S)], fill=c_bp)
            d.rectangle([ax - 3 * S, cy, ax + 3 * S, cy + ah], fill=c_bp)
            d.text((tx + 30 * S, cy), tag, font=f_tag, fill=c_bp, anchor="lm")
        for i in range(n_ca + 1):
            pre = f"{ca_ds[i]}_" if i < n_ca else "T_"
            gan, gtc, pct = r.get(pre + "gan"), r.get(pre + "gtc"), r.get(pre + "pct")
            r1, r2, r3 = cot_phai(i)
            if pct is None or pd.isna(pct):
                d.text((r3, cy), "—", font=f_td, fill=c_muted, anchor="rm")
                continue
            d.text((r1, cy), fmt_int(gan), font=f_td, fill=c_text, anchor="rm")
            d.text((r2, cy), fmt_int(gtc), font=f_td, fill=c_text, anchor="rm")
            dat = pct >= threshold
            d.text((r3, cy), f"{pct:.1f}%" if i < n_ca else f"{pct:.2f}%", font=f_tdb,
                   fill=(c_ok if dat else c_cam) if i < n_ca else _rgb(xep_loai(pct)[1]), anchor="rm")
        ten_xl, mau_xl = xep_loai(r.get("dat_pct", r["T_pct"]))   # bậc theo %GTC dùng để xếp hạng
        rd = 11 * S
        d.ellipse([x_xl, cy - rd, x_xl + 2 * rd, cy + rd], fill=_rgb(mau_xl))
        d.text((x_xl + 2 * rd + 12 * S, cy), ten_xl, font=f_tdb, fill=_rgb(mau_xl), anchor="lm")
        y += ROW_H
    d.text((PAD, y + FOOT_H // 2), footer, font=f_small, fill=c_muted, anchor="lm")
    d.rectangle([PAD, y + FOOT_H - 4 * S, W - PAD, y + FOOT_H - 1 * S], fill=c_primary)
    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=6)
    return buf.getvalue()


@img_cache
def render_podium_image(cards: list, title: str, subtitle: str, footer: str) -> bytes:
    """Ảnh vinh danh top 3. Mỗi phần tử `cards`: dict(rank, name, pct, prize, detail)."""
    S = 2
    W, PAD = 1400 * S, 40 * S
    HEAD_H, CARD_H, FOOT_H = 170 * S, 372 * S, 70 * S
    H = HEAD_H + 40 * S + CARD_H + FOOT_H + 10 * S
    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    _draw_header(img, d, W, title, subtitle, S, HEAD_H)

    gap = 30 * S
    card_w = (W - 2 * PAD - 2 * gap) // 3
    y0 = HEAD_H + 40 * S
    f_name, f_pct = _font(True, 27 * S), _font(True, 54 * S)
    f_prize, f_det, f_rank = _font(True, 28 * S), _font(False, 20 * S), _font(True, 40 * S)
    c_ok, c_muted, c_text = _rgb(SUCCESS), _rgb(MUTED), _rgb(TEXT)

    # Bục: hạng 1 ở giữa, hạng 2 bên trái, hạng 3 bên phải.
    slot = {2: 0, 1: 1, 3: 2}
    for c in cards:
        rank = int(c["rank"])
        x0 = PAD + slot.get(rank, 0) * (card_w + gap)
        x1 = x0 + card_w
        lift = 0 if rank == 1 else 24 * S
        top = y0 + lift
        d.rounded_rectangle([x0, top, x1, y0 + CARD_H], radius=18 * S,
                            fill=MEDAL_BG.get(rank, (247, 250, 252)),
                            outline=MEDAL_RGB.get(rank, _rgb(LINE)), width=3 * S)
        cx = (x0 + x1) // 2
        rad = 38 * S
        cy = top + 30 * S + rad
        d.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=MEDAL_RGB.get(rank, c_muted))
        d.text((cx, cy), str(rank), font=f_rank, fill=(255, 255, 255), anchor="mm")
        y = cy + rad + 34 * S
        d.text((cx, y), _fit_text(d, str(c["name"]), f_name, card_w - 40 * S), font=f_name,
               fill=c_text, anchor="mm")
        y += 64 * S
        d.text((cx, y), f"{float(c['pct']):.2f}%", font=f_pct, fill=_rgb(PRIMARY), anchor="mm")
        y += 60 * S
        d.text((cx, y), str(c["prize"]), font=f_prize, fill=c_ok, anchor="mm")
        y += 42 * S
        d.text((cx, y), _fit_text(d, str(c["detail"]), f_det, card_w - 30 * S), font=f_det,
               fill=c_muted, anchor="mm")

    yf = y0 + CARD_H
    d.text((PAD, yf + FOOT_H // 2), footer, font=_font(False, 21 * S), fill=c_muted, anchor="lm")
    d.rectangle([PAD, yf + FOOT_H - 4 * S, W - PAD, yf + FOOT_H - 1 * S], fill=_rgb(PRIMARY))
    return _png_bytes(img)


@img_cache
def render_improve_image(rows: pd.DataFrame, title: str, subtitle: str, footer: str,
                         now_label: str, prev_label: str) -> bytes:
    """Ảnh mức cải thiện %GTC. `rows` gồm cột: Hạng, Nhân viên, Bưu cục, Prev (None nếu chưa có kỳ trước),
    Now, Cải thiện (điểm phần trăm, None nếu chưa có kỳ trước). Đã sắp theo cải thiện giảm dần."""
    S = 2
    W, PAD = 1400 * S, 40 * S
    HEAD_H, TH_H, ROW_H, FOOT_H = 170 * S, 66 * S, 72 * S, 70 * S
    H = HEAD_H + 24 * S + TH_H + ROW_H * len(rows) + FOOT_H
    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    _draw_header(img, d, W, title, subtitle, S, HEAD_H)

    c_primary, c_text, c_muted, c_line = _rgb(PRIMARY), _rgb(TEXT), _rgb(MUTED), _rgb(LINE)
    c_ok, c_bad = _rgb(SUCCESS), _rgb(DANGER)
    f_th, f_td, f_tdb = _font(True, 21 * S), _font(False, 25 * S), _font(True, 25 * S)
    f_small = _font(False, 19 * S)
    x_rank, x_name = PAD + 30 * S, PAD + 80 * S
    r_prev, r_now = 715 * S, 865 * S
    bar_c, bar_half = 1075 * S, 140 * S
    r_val = W - PAD - 14 * S
    vals = [float(v) for v in rows["Cải thiện"].dropna()]
    scale = max([abs(v) for v in vals] + [1.0])

    y = HEAD_H + 24 * S
    d.rectangle([PAD, y, W - PAD, y + TH_H], fill=(232, 243, 250))
    mid = y + TH_H // 2
    d.text((x_rank, mid), "#", font=f_th, fill=c_primary, anchor="mm")
    d.text((x_name, mid), "NHÂN VIÊN · BƯU CỤC", font=f_th, fill=c_primary, anchor="lm")
    d.text((r_prev, mid), prev_label.upper(), font=f_th, fill=c_primary, anchor="rm")
    d.text((r_now, mid), now_label.upper(), font=f_th, fill=c_primary, anchor="rm")
    d.text((bar_c - 12 * S, mid), "GIẢM", font=f_th, fill=c_bad, anchor="rm")
    d.text((bar_c + 12 * S, mid), "TĂNG", font=f_th, fill=c_ok, anchor="lm")
    d.text((r_val, mid), "CẢI THIỆN", font=f_th, fill=c_primary, anchor="rm")
    y += TH_H

    for i, r in enumerate(rows.itertuples(index=False)):
        rank_no, name, bc, prev, now, imp = r[0], r[1], r[2], r[3], r[4], r[5]
        top = rank_no in MEDAL_RGB and imp is not None and pd.notna(imp) and imp > 0
        d.rectangle([PAD, y, W - PAD, y + ROW_H],
                    fill=MEDAL_BG[rank_no] if top else ((247, 250, 252) if i % 2 else (255, 255, 255)))
        d.line([PAD, y + ROW_H, W - PAD, y + ROW_H], fill=c_line, width=S)
        cy = y + ROW_H // 2
        if top:
            rad = 20 * S
            d.ellipse([x_rank - rad, cy - rad, x_rank + rad, cy + rad], fill=MEDAL_RGB[rank_no])
            d.text((x_rank, cy), str(rank_no), font=f_tdb, fill=(255, 255, 255), anchor="mm")
        else:
            d.text((x_rank, cy), str(rank_no), font=f_td, fill=c_muted, anchor="mm")
        max_name = r_prev - x_name - 170 * S
        d.text((x_name, cy - 14 * S), _fit_text(d, str(name), f_tdb if top else f_td, max_name),
               font=f_tdb if top else f_td, fill=c_text, anchor="lm")
        d.text((x_name, cy + 18 * S), _fit_text(d, str(bc), f_small, max_name), font=f_small,
               fill=c_muted, anchor="lm")
        has_prev = prev is not None and pd.notna(prev)
        d.text((r_prev, cy), f"{float(prev):.2f}%" if has_prev else "—", font=f_td, fill=c_muted, anchor="rm")
        d.text((r_now, cy), f"{float(now):.2f}%", font=f_tdb, fill=c_text, anchor="rm")
        d.line([bar_c, y + 10 * S, bar_c, y + ROW_H - 10 * S], fill=(206, 212, 218), width=2 * S)
        if imp is not None and pd.notna(imp):
            v = float(imp)
            w = max(4 * S, round(bar_half * min(abs(v) / scale, 1.0)))
            bh = 22 * S
            box = ([bar_c, cy - bh // 2, bar_c + w, cy + bh // 2] if v >= 0
                   else [bar_c - w, cy - bh // 2, bar_c, cy + bh // 2])
            d.rounded_rectangle(box, radius=6 * S, fill=c_ok if v >= 0 else c_bad)
            d.text((r_val, cy), f"{v:+.2f}%", font=f_tdb, fill=c_ok if v >= 0 else c_bad, anchor="rm")
        else:
            d.text((r_val, cy), "Mới", font=f_td, fill=c_muted, anchor="rm")
        y += ROW_H

    d.text((PAD, y + FOOT_H // 2), _fit_text(d, footer, f_small, W - 2 * PAD), font=f_small,
           fill=c_muted, anchor="lm")
    d.rectangle([PAD, y + FOOT_H - 4 * S, W - PAD, y + FOOT_H - 1 * S], fill=c_primary)
    return _png_bytes(img)


def improve_notice_prompt(ky: str, ky_truoc: str, pham_vi: str, n_total: int, n_up: int, n_down: int,
                          avg: float, tang_txt: str, giam_txt: str, moi_txt: str) -> str:
    return f"""Bạn là Quản lý khu vực của GHN, viết ĐÁNH GIÁ, NHẬN XÉT về mức cải thiện tỷ lệ giao thành công
(%GTC) của nhân viên giao hàng để gửi vào nhóm chat của bưu cục.

SỐ LIỆU THẬT (chỉ dùng đúng những số này):
- Kỳ đánh giá: {ky}, so với {ky_truoc}. Phạm vi: {pham_vi}.
- {n_total} nhân viên có số liệu cả hai kỳ: {n_up} người tăng, {n_down} người giảm.
  Mức thay đổi trung bình: {avg:+.2f}%.
- Cải thiện nhiều nhất:
{tang_txt or "  (không có ai tăng)"}
- Giảm nhiều nhất:
{giam_txt or "  (không có ai giảm)"}
{("- Nhân viên mới, chưa có số kỳ trước (không xét cải thiện): " + moi_txt) if moi_txt else ""}

YÊU CẦU:
- Tiếng Việt, VĂN BẢN THUẦN (không markdown, không dấu * hay #), tối đa 900 ký tự, tối đa 4 emoji.
- Bố cục, giữa các phần có MỘT DÒNG TRỐNG:
  1) Tiêu đề ngắn kèm kỳ đánh giá.
  2) Nhận xét chung 1–2 câu: bao nhiêu người tăng/giảm, xu hướng chung.
  3) Tuyên dương: mỗi người cải thiện tốt một dòng "▲ Tên: +x,xx% (a% → b%)".
  4) Cần cố gắng: mỗi người giảm một dòng "▼ Tên: -x,xx% (a% → b%)" kèm MỘT gợi ý ngắn, cụ thể
     (ví dụ gọi khách trước khi giao, sắp tuyến hợp lý, báo NVXL đơn khó). Giọng xây dựng, không chê bai.
  5) Một câu chốt động viên cả đội cho kỳ tới.
- Giữ nguyên cách viết tên như trong số liệu (bỏ mã số). Không bịa thêm số liệu hay thưởng phạt.
- Chỉ trả về nội dung, không giải thích thêm."""


@img_cache
def render_td_table_image(rows: pd.DataFrame, title: str, subtitle: str, footer: str,
                          now_label: str, prev_label: str, prize_header: str = "THƯỞNG") -> bytes:
    """Ảnh bảng xếp hạng thi đua chi tiết.
    `rows` gồm cột: Hạng, Nhân viên, Bưu cục, Gán, GTC, Now, Prev, Cải thiện, Điểm, ĐK, Thưởng, Hạng thưởng."""
    S = 2
    W, PAD = 1900 * S, 36 * S
    HEAD_H, TH_H, ROW_H, FOOT_H = 170 * S, 78 * S, 58 * S, 70 * S
    n = len(rows)
    H = HEAD_H + 24 * S + TH_H + ROW_H * n + FOOT_H
    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    _draw_header(img, d, W, title, subtitle, S, HEAD_H)

    c_primary, c_text, c_muted = _rgb(PRIMARY), _rgb(TEXT), _rgb(MUTED)
    c_ok, c_bad, c_line = _rgb(SUCCESS), _rgb(DANGER), _rgb(LINE)
    f_th, f_td, f_tdb = _font(True, 19 * S), _font(False, 23 * S), _font(True, 23 * S)

    # (tiêu đề, mép phải/trái theo đơn vị 1x, căn lề)
    cols = [("HẠNG", 76, "c"), ("NHÂN VIÊN", 126, "l"), ("BƯU CỤC", 520, "l"),
            ("GÁN", 820, "r"), ("GTC", 940, "r"), (now_label, 1110, "r"), (prev_label, 1280, "r"),
            ("CẢI THIỆN", 1430, "r"), ("ĐIỂM", 1530, "r"), ("ĐK ≥80%", 1650, "c"),
            (prize_header, 1846, "r")]
    y = HEAD_H + 24 * S
    d.rectangle([PAD, y, W - PAD, y + TH_H], fill=(232, 243, 250))
    for label, x, al in cols:
        xx = x * S
        # tiêu đề cột %GTC dài: tách 2 dòng
        parts = label.split(" ", 1) if label in (now_label, prev_label) else [label]
        for j, part in enumerate(parts):
            yy = y + TH_H // 2 + (0 if len(parts) == 1 else (-13 if j == 0 else 13) * S)
            anchor = {"l": "lm", "r": "rm", "c": "mm"}[al]
            d.text((xx, yy), part.upper(), font=f_th, fill=c_primary, anchor=anchor)
    y += TH_H

    for i, r in enumerate(rows.itertuples(index=False)):
        (hang, ten, bc, gan, gtc, now, prev, ct, diem, dk, thuong, hang_th) = r
        prized = pd.notna(hang_th)
        bg = MEDAL_BG.get(int(hang_th), (255, 255, 255)) if prized else (
            (247, 250, 252) if i % 2 else (255, 255, 255))
        d.rectangle([PAD, y, W - PAD, y + ROW_H], fill=bg)
        d.line([PAD, y + ROW_H, W - PAD, y + ROW_H], fill=c_line, width=S)
        cy = y + ROW_H // 2
        if prized:
            rad = 19 * S
            d.ellipse([76 * S - rad, cy - rad, 76 * S + rad, cy + rad], fill=MEDAL_RGB[int(hang_th)])
            d.text((76 * S, cy), str(int(hang)), font=f_tdb, fill=(255, 255, 255), anchor="mm")
        else:
            d.text((76 * S, cy), str(int(hang)), font=f_td, fill=c_muted, anchor="mm")
        fn = f_tdb if prized else f_td
        d.text((126 * S, cy), _fit_text(d, str(ten), fn, 384 * S), font=fn, fill=c_text, anchor="lm")
        d.text((520 * S, cy), _fit_text(d, str(bc), f_td, 210 * S), font=f_td, fill=c_muted, anchor="lm")
        d.text((820 * S, cy), f"{fmt_int(int(gan))}", font=f_td, fill=c_text, anchor="rm")
        d.text((940 * S, cy), f"{fmt_int(int(gtc))}", font=f_td, fill=c_text, anchor="rm")
        d.text((1110 * S, cy), f"{float(now):.2f}%", font=f_tdb,
               fill=c_ok if float(now) >= 80 else c_text, anchor="rm")
        d.text((1280 * S, cy), f"{float(prev):.2f}%", font=f_td, fill=c_muted, anchor="rm")
        d.text((1430 * S, cy), f"{float(ct):+.2f}", font=f_td,
               fill=c_ok if float(ct) >= 0 else c_bad, anchor="rm")
        d.text((1530 * S, cy), f"{float(diem):.2f}", font=f_td, fill=c_text, anchor="rm")
        ok = dk == "Đạt"
        pw, ph = 84 * S, 34 * S
        d.rounded_rectangle([1650 * S - pw // 2, cy - ph // 2, 1650 * S + pw // 2, cy + ph // 2],
                            radius=ph // 2, fill=c_ok if ok else (233, 236, 239))
        d.text((1650 * S, cy), "Đạt" if ok else "Chưa", font=_font(True, 19 * S),
               fill=(255, 255, 255) if ok else c_muted, anchor="mm")
        thuong = str(thuong).replace("Vinh danh hạng", "Hạng")   # cột hẹp
        d.text((1846 * S, cy), _fit_text(d, thuong, f_tdb if prized else f_td, 150 * S),
               font=f_tdb if prized else f_td,
               fill=c_ok if prized else c_muted, anchor="rm")
        y += ROW_H

    d.text((PAD, y + FOOT_H // 2), footer, font=_font(False, 20 * S), fill=c_muted, anchor="lm")
    d.rectangle([PAD, y + FOOT_H - 4 * S, W - PAD, y + FOOT_H - 1 * S], fill=c_primary)
    return _png_bytes(img)


# ═══════════════════════════════════════════════════════════════════════
# 6. AI GEMINI & TELEGRAM
# ═══════════════════════════════════════════════════════════════════════
@st.cache_resource
def genai_client():
    if not GENAI_AVAILABLE or not GEMINI_API_KEY:
        return None
    try:
        return genai.Client(api_key=GEMINI_API_KEY)
    except Exception:  # noqa: BLE001
        return None


_AI_RETRY_CODES = {429, 500, 502, 503, 504}      # lỗi tạm thời: đáng thử lại
_AI_NEXT_MODEL_CODES = _AI_RETRY_CODES | {404}     # thử mô hình dự phòng nếu vẫn lỗi


def _ai_err_code(exc: Exception) -> int | None:
    code = getattr(exc, "code", None)
    if isinstance(code, int):
        return code
    m = re.match(r"\s*(\d{3})\b", str(exc))        # lỗi google-genai có dạng "503 UNAVAILABLE. {...}"
    return int(m.group(1)) if m else None


def _ai_err_text(code: int | None, exc: Exception, model: str) -> str:
    if code in (500, 502, 503, 504):
        return (f"Máy chủ Google AI đang quá tải hoặc tạm gián đoạn (mã {code}). "
                "Đây là lỗi tạm thời từ phía Google, bạn thử lại sau ít phút.")
    if code == 429:
        return "Đã vượt giới hạn lượt dùng Google AI (gọi quá nhanh hoặc hết hạn mức). Đợi một lúc rồi thử lại."
    if code in (401, 403):
        return f"Google AI từ chối khóa GEMINI_API_KEY (mã {code}): sai, hết hạn hoặc chưa được cấp quyền."
    if code == 404:
        return f"Không tìm thấy mô hình AI '{model}'. Kiểm tra lại tên mô hình."
    return "Lỗi Google AI" + (f" (mã {code})" if code else "") + f": {str(exc)[:200]}"


def _ask_gemini(prompt: str) -> tuple[bool, str]:
    """Gọi Gemini. Trả (True, nội dung) nếu thành công, (False, lý do lỗi) nếu không.

    Lỗi tạm thời của Google (503 quá tải, 429, 5xx) được thử lại tự động với thời gian chờ tăng dần,
    sau đó chuyển sang mô hình dự phòng. Lỗi khóa API (400/401/403) thì dừng ngay, không thử lại."""
    if not GENAI_AVAILABLE:
        return False, "Thiếu thư viện. Chạy: pip install google-genai"
    client = genai_client()
    if client is None:
        return False, "Chưa cấu hình GEMINI_API_KEY."
    plan = [(GEMINI_MODEL, 3)]
    if GEMINI_FALLBACK_MODEL and GEMINI_FALLBACK_MODEL != GEMINI_MODEL:
        plan.append((GEMINI_FALLBACK_MODEL, 2))
    first_err = ""
    for model, tries in plan:
        for attempt in range(tries):
            try:
                resp = client.models.generate_content(
                    model=model, contents=prompt,
                    config=genai_types.GenerateContentConfig(max_output_tokens=8192))
            except Exception as exc:  # noqa: BLE001
                code = _ai_err_code(exc)
                first_err = first_err or _ai_err_text(code, exc, model)
                if code in _AI_RETRY_CODES and attempt < tries - 1:
                    time.sleep(2 * (attempt + 1))          # chờ 2s, 4s rồi thử lại
                    continue
                if code in _AI_NEXT_MODEL_CODES:
                    break                                   # sang mô hình dự phòng
                return False, first_err                     # lỗi khóa/yêu cầu: thử lại cũng vô ích
            if not getattr(resp, "candidates", None):
                return False, "AI không trả về nội dung. Thử lại."
            text = (resp.text or "").strip()
            return (True, text) if text else (False, "AI trả về nội dung rỗng.")
    return False, first_err + " Hệ thống đã tự thử lại nhưng chưa được."


@st.cache_resource
def claude_client():
    if not ANTHROPIC_AVAILABLE or not ANTHROPIC_API_KEY:
        return None
    try:
        # SDK tự thử lại 3 lần với lỗi tạm thời (429, 5xx, mất kết nối) nên không cần vòng thử lại riêng.
        return anthropic.Anthropic(api_key=ANTHROPIC_API_KEY, max_retries=3, timeout=180.0)
    except Exception:  # noqa: BLE001
        return None


def _ask_claude(prompt: str, quick: bool = False) -> tuple[bool, str]:
    """Gọi Claude (Anthropic). Trả (True, nội dung) hoặc (False, lý do lỗi bằng tiếng Việt).

    quick=True dùng cho văn bản ngắn (thông báo): suy luận mức thấp nên trả lời nhanh hơn nhiều."""
    if not ANTHROPIC_AVAILABLE:
        return False, "Thiếu thư viện. Chạy: pip install anthropic"
    client = claude_client()
    if client is None:
        return False, "Chưa cấu hình ANTHROPIC_API_KEY."
    # Không gửi `thinking`: các mô hình Claude mới tự suy luận; độ sâu điều khiển bằng effort.
    kwargs = dict(model=CLAUDE_MODEL, max_tokens=4000 if quick else 16000,
                  output_config={"effort": "low" if quick else CLAUDE_EFFORT},
                  messages=[{"role": "user", "content": prompt}])
    try:
        if CLAUDE_MODEL.startswith(("claude-opus-5", "claude-sonnet-5-5", "claude-fable")):
            # Nếu bộ lọc an toàn từ chối nhầm, máy chủ tự chạy lại trên mô hình dự phòng.
            try:
                resp = client.beta.messages.create(
                    betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
            except anthropic.BadRequestError as exc:
                if "fallback" not in str(exc).lower() and "beta" not in str(exc).lower():
                    raise
                resp = client.messages.create(**kwargs)       # tài khoản/nền tảng chưa hỗ trợ fallbacks
        else:
            resp = client.messages.create(**kwargs)
    except anthropic.AuthenticationError:
        return False, "Anthropic từ chối khóa ANTHROPIC_API_KEY (sai hoặc đã bị thu hồi)."
    except anthropic.PermissionDeniedError:
        return False, f"Khóa ANTHROPIC_API_KEY không có quyền dùng mô hình {CLAUDE_MODEL}."
    except anthropic.NotFoundError:
        return False, f"Không tìm thấy mô hình Claude '{CLAUDE_MODEL}'. Kiểm tra biến ANTHROPIC_MODEL."
    except anthropic.RateLimitError:
        return False, "Đã vượt giới hạn lượt dùng Claude (mã 429). Thử lại sau ít phút."
    except anthropic.APIConnectionError:
        return False, "Không kết nối được tới máy chủ Claude. Kiểm tra mạng rồi thử lại."
    except anthropic.APIStatusError as exc:
        if exc.status_code >= 500:
            return False, (f"Máy chủ Claude đang quá tải hoặc tạm gián đoạn (mã {exc.status_code}). "
                           "Thử lại sau ít phút.")
        body = exc.body if isinstance(exc.body, dict) else {}
        detail = str((body.get("error") or {}).get("message") or exc.message)[:200]
        if "credit balance" in detail.lower():
            return False, ("Tài khoản Anthropic đã hết tín dụng. Nạp thêm tại console.anthropic.com "
                           "(mục Plans & Billing) rồi thử lại.")
        return False, f"Claude từ chối yêu cầu (mã {exc.status_code}): {detail}"
    except Exception as exc:  # noqa: BLE001
        return False, f"Lỗi Claude: {str(exc)[:200]}"
    if resp.stop_reason == "refusal":
        return False, "Claude từ chối trả lời yêu cầu này (bộ lọc an toàn)."
    text = "".join(b.text for b in resp.content if b.type == "text").strip()
    return (True, text) if text else (False, "AI trả về nội dung rỗng.")


def ask_ai_checked(prompt: str, quick: bool = False) -> tuple[bool, str]:
    """Hỏi AI. Trả (True, nội dung) nếu thành công, (False, lý do lỗi) nếu không — để chỗ nào cần gửi
    ra ngoài (Telegram, GTalk) không nhầm câu báo lỗi với nội dung AI viết.

    Dùng AI nào có khóa: Claude được ưu tiên (đổi bằng AI_PROVIDER). Nếu AI ưu tiên lỗi thì tự thử AI còn lại.
    quick=True: văn bản ngắn như thông báo, ưu tiên tốc độ."""
    available = {"claude": (ANTHROPIC_API_KEY, lambda q: _ask_claude(q, quick), "Claude"),
                 "gemini": (GEMINI_API_KEY, _ask_gemini, "Gemini")}
    prefer = AI_PROVIDER if AI_PROVIDER in available else "claude"
    order = [prefer] + [k for k in available if k != prefer]
    order = [k for k in order if available[k][0]]
    if not order:
        return False, ("Chưa cấu hình AI. Thêm ANTHROPIC_API_KEY (Claude) hoặc GEMINI_API_KEY (Gemini) "
                       "trên máy chủ rồi khởi động lại dịch vụ.")
    errors: list[str] = []
    for k in order:
        ok, out = available[k][1](prompt)
        if ok:
            return True, out
        errors.append(f"{available[k][2]}: {out}")
    return False, " | ".join(errors) if len(errors) > 1 else errors[0].split(": ", 1)[1]


def ask_ai(prompt: str) -> str:
    return ask_ai_checked(prompt)[1]


def staff_id(name) -> str:
    """Khóa gộp nhân viên, dùng chung cho mọi tab.

    Các sheet ghi TÊN KHÁC NHAU cho cùng một người:
      sheet lương        : '3029537-Lê Thị Thúy Kiều'
      sheet năng suất    : '3029537_Lê Thị Kiều'
      sheet tháng trước  : '1704766-Lê Minh Tài'
    Khác cả dấu phân cách lẫn cách viết tên, nên gộp theo MÃ NHÂN VIÊN (cụm số ở đầu).
    Nếu không có mã thì rơi về so tên đã bỏ dấu, bỏ '_' và '-'.
    """
    txt = str(name).strip()
    m = re.match(r"^\s*(\d{4,})", txt)
    if m:
        return m.group(1)
    return norm(txt).replace("_", "").replace("-", "").replace(" ", "")


def staff_label(name) -> str:
    """Tên hiển thị: tách mã và tên bằng dấu chấm giữa cho dễ đọc."""
    return re.sub(r"[_\-]+", " · ", str(name).strip(), count=1)


ADVISOR_ROLES = {
    "Giám đốc": (
        "Bạn là Giám đốc vùng. Nhìn ở tầm quản trị: đánh giá bức tranh tổng thể, "
        "nêu rủi ro hệ thống và tác động tới chi phí, cam kết với sàn và uy tín khu vực. "
        "Đề xuất mang tính chiến lược, phân bổ nguồn lực. Giọng chuyên nghiệp, quyết đoán."
    ),
    "Quản lý khu vực": (
        "Bạn là Quản lý khu vực (AM) phụ trách trực tiếp các bưu cục. Nhìn ở tầm điều hành: "
        "chỉ đích danh bưu cục và nhân viên đang có vấn đề, nêu việc phải làm trong 24-48 giờ tới, "
        "gắn người chịu trách nhiệm. Giọng dứt khoát, thực chiến, sát mặt đất."
    ),
}


def ai_advisor(key: str, tab_label: str, data_text: str, extra_note: str = ""):
    """Khối cố vấn AI đặt ở cuối mỗi tab: đọc đúng số liệu đang hiển thị trên tab đó
    rồi đưa ra nhận định và đề xuất hành động theo góc nhìn Giám đốc hoặc AM."""
    section("Cố vấn AI — nhận định và đề xuất hành động")
    c1, c2 = st.columns([1.2, 2.4], vertical_alignment="bottom")
    with c1:
        role = st.selectbox("Góc nhìn", list(ADVISOR_ROLES), key=f"role_{key}")
    with c2:
        run = st.button(f"PHÂN TÍCH {tab_label.upper()}", key=f"btn_adv_{key}",
                        width="stretch")

    if run:
        with st.spinner("AI đang đọc số liệu và soạn nhận định..."):
            prompt = f"""{ADVISOR_ROLES[role]}

Dưới đây là số liệu THỰC TẾ đang hiển thị trên tab "{tab_label}" của dashboard
Trung tâm vận hành GHN:

{data_text}

{extra_note}

QUY ƯỚC CHỈ SỐ:
- %GTC là tỷ lệ giao thành công, càng cao càng tốt.
- ODR là cam kết giao đúng hạn với sàn TikTok Shop, càng cao càng tốt, thấp là bị sàn phạt.
- %Trả hàng là đơn quay đầu về kho, càng thấp càng tốt.
- Mọi tỷ lệ đã tính trung bình có trọng số theo sản lượng.

Trình bày đúng 3 phần, mỗi phần có tiêu đề in đậm:
1. **ĐÁNH GIÁ** — bức tranh hiện tại, nêu con số cụ thể để chứng minh.
2. **VẤN ĐỀ & RỦI RO** — chỉ rõ chỉ số nào đang hỏng, hỏng ở đâu, hệ quả nếu để tiếp.
3. **ĐỀ XUẤT HÀNH ĐỘNG** — tối đa 4 việc, mỗi việc một dòng, ghi rõ làm gì và ai chịu trách nhiệm.

Chỉ dùng số liệu được cung cấp. Nếu thiếu dữ liệu cho phần nào thì ghi rõ "chưa đủ dữ liệu",
tuyệt đối không suy đoán hay bịa số. Viết ngắn gọn. Kết thúc bằng dòng [HẾT]."""
            ok_ai, ai_out = ask_ai_checked(prompt)
            if ok_ai:
                st.session_state.ai_cache[key] = ai_out
            else:
                # Không lưu câu báo lỗi như thể là nhận định (sẽ hiện kèm nút gửi Telegram).
                st.error(ai_out)

    result = st.session_state.ai_cache.get(key)
    if result:
        # chặn thẻ HTML trong câu trả lời AI (không cho chèn mã vào trang), giữ nguyên chữ và xuống dòng
        safe = str(result).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        st.markdown(f"<div class='ghn-alert'>{safe}</div>", unsafe_allow_html=True)
        if _can_send() and st.button("GỬI LÊN NHÓM TELEGRAM", key=f"tele_adv_{key}"):
            ok, msg = send_telegram(f"[{tab_label.upper()}]\n\n" + result.replace("*", ""))
            (st.success if ok else st.error)(msg)


def _can_send() -> bool:
    """Chỉ quản lý khu vực mới gửi thông báo / ảnh lên Telegram, GTalk. NVXL chỉ xem."""
    auth = st.session_state.get("auth") or {}
    return ACCOUNTS.get(auth.get("id"), {}).get("role") == "Giám Đốc.AM"


def _tele_enabled() -> bool:
    return bool(TELEGRAM_TOKEN and TELEGRAM_CHAT_ID)


def _tele_safe(msg) -> str:
    """Che token bot khỏi thông báo lỗi (lỗi của requests thường kèm nguyên URL có token)."""
    out = str(msg)
    return out.replace(TELEGRAM_TOKEN, "***") if TELEGRAM_TOKEN else out


def _tele_call(method: str, data: dict, files: dict | None = None) -> tuple[bool, str]:
    """Gọi 1 phương thức Telegram Bot API. Trả (thành công, mô tả lỗi nếu có)."""
    url = f"{TELEGRAM_API_BASE}/bot{TELEGRAM_TOKEN}/{method}"
    try:
        r = requests.post(url, data=data, files=files, timeout=60)
    except requests.RequestException as exc:
        return False, f"Lỗi mạng: {_tele_safe(exc)}"
    if r.status_code == 200:
        return True, ""
    try:
        desc = r.json().get("description", "")
    except ValueError:
        desc = ""
    return False, f"Telegram trả về mã {r.status_code}" + (f": {_tele_safe(desc)}" if desc else ".")


def send_telegram(text: str):
    if not _can_send():
        return False, "Chỉ Quản lý khu vực được gửi thông báo."
    if not _tele_enabled():
        return False, "Chưa cấu hình TELEGRAM_TOKEN / TELEGRAM_CHAT_ID."
    chunks = [text[i:i + 3800] for i in range(0, len(text), 3800)] or [""]
    for i, chunk in enumerate(chunks):
        prefix = "" if i == 0 else f"(phần {i+1}/{len(chunks)})\n"
        ok, err = _tele_call("sendMessage", {"chat_id": TELEGRAM_CHAT_ID, "text": prefix + chunk})
        if not ok:
            return False, err
    return True, f"Đã gửi {len(chunks)} tin nhắn."


TELE_CAPTION_MAX = 1024     # giới hạn lời chú thích của ảnh trên Telegram


def clean_tele_text(text: str) -> str:
    """Telegram gửi văn bản thuần nên bỏ ký hiệu markdown AI hay thêm vào."""
    lines = []
    for ln in str(text).replace("**", "").replace("__", "").splitlines():
        ln = ln.rstrip()
        if ln.lstrip().startswith(("* ", "- ")):
            ln = "• " + ln.lstrip()[2:]
        lines.append(ln.lstrip("#").strip() if ln.lstrip().startswith("#") else ln)
    return "\n".join(lines).strip()


def send_telegram_photo(png: bytes, text: str, filename: str = "xep_hang.png") -> tuple[bool, str]:
    """Gửi ảnh kèm thông báo.
    - Thông báo <= 1024 ký tự: làm chú thích của ảnh (một tin duy nhất).
    - Dài hơn: gửi ảnh trước rồi gửi thông báo thành tin nhắn riêng.
    - Telegram từ chối ảnh (quá cao/rộng): tự gửi lại dạng file đính kèm."""
    if not _tele_enabled():
        return False, "Chưa cấu hình TELEGRAM_TOKEN / TELEGRAM_CHAT_ID."
    text = clean_tele_text(text)
    caption = text if len(text) <= TELE_CAPTION_MAX else ""
    data = {"chat_id": TELEGRAM_CHAT_ID}
    if caption:
        data["caption"] = caption
    as_file = False
    ok, err = _tele_call("sendPhoto", data, {"photo": (filename, png, "image/png")})
    if not ok:
        ok2, err2 = _tele_call("sendDocument", data, {"document": (filename, png, "image/png")})
        if not ok2:
            return False, f"Không gửi được ảnh. {err}"
        ok, as_file = True, True
    note_ = " (Telegram không nhận ảnh này ở dạng ảnh nên đã gửi dạng file)" if as_file else ""
    if text and not caption:
        ok3, err3 = send_telegram(text)
        if not ok3:
            return False, f"Đã gửi ảnh{note_} nhưng chưa gửi được thông báo: {err3}"
        return True, f"Đã gửi ảnh{note_} và thông báo (thông báo dài hơn {TELE_CAPTION_MAX} ký tự nên gửi thành tin riêng)."
    return True, f"Đã gửi ảnh kèm thông báo{note_}."


# ── GTalk (nhắn tin nội bộ GHN) ────────────────────────────────────────
def parse_gtalk_channels(raw: str) -> tuple[dict, str | None]:
    """Đọc danh sách nhóm nhận tin từ biến môi trường GTALK_CHANNELS.
    Chấp nhận JSON {"Tên nhóm": "channelId"} hoặc dạng "Tên nhóm=channelId" cách nhau bằng ; hoặc xuống dòng.
    Trả (từ điển tên -> channelId, thông báo lỗi nếu cấu hình sai)."""
    if not raw:
        return {}, None
    try:
        obj = json.loads(raw)
        if not isinstance(obj, dict):
            return {}, 'GTALK_CHANNELS phải là JSON dạng {"Tên nhóm": "channelId"}.'
        items = list(obj.items())
    except ValueError:
        items = []
        for part in re.split(r"[;\n]+", raw):
            if not part.strip():
                continue
            if "=" not in part:
                return {}, f"GTALK_CHANNELS: mục '{part.strip()[:30]}' thiếu dấu '='."
            k, v = part.split("=", 1)
            items.append((k.strip(), v.strip()))
    out: dict[str, str] = {}
    for k, v in items:
        name, cid = str(k).strip(), str(v).strip()
        if not name or not cid.isdigit():
            return {}, f"GTALK_CHANNELS: nhóm '{name}' có channelId không phải dãy số."
        out[name] = cid
    return out, None


GTALK_CHANNELS, GTALK_CFG_ERR = parse_gtalk_channels(GTALK_CHANNELS_RAW)
GTALK_CAPTION_MAX = 1024   # tài liệu GTalk không nêu giới hạn chú thích; dùng mức an toàn như Telegram


def _gtalk_enabled() -> bool:
    return bool(GTALK_OA_TOKEN and GTALK_CHANNELS)


def _gt_safe(msg) -> str:
    """Che token OA và chữ ký trong link S3 khỏi thông báo lỗi hiển thị lên giao diện."""
    out = str(msg)
    if GTALK_OA_TOKEN:
        out = out.replace(GTALK_OA_TOKEN, "***")
    return re.sub(r"\?[^\s'\")]*", "?…", out)


_gt_lock = threading.Lock()
_gt_last_id = [0]


def _gt_msg_id() -> str:
    """clientMsgId duy nhất cho mỗi tin: mili giây hiện tại, tăng dần nếu trùng."""
    with _gt_lock:
        t = time.time_ns() // 1_000_000
        if t <= _gt_last_id[0]:
            t = _gt_last_id[0] + 1
        _gt_last_id[0] = t
        return str(t)


def _gt_post(path: str, body: dict) -> tuple[bool, dict | str]:
    """Gọi API GTalk. Thành công khi HTTP 200 VÀ errorCode == 'success' (GTalk báo lỗi trong thân)."""
    try:
        r = requests.post(f"{GTALK_API_BASE}{path}", json={**body, "oaToken": GTALK_OA_TOKEN}, timeout=30)
    except requests.RequestException as exc:
        return False, f"Lỗi mạng: {_gt_safe(exc)}"
    try:
        js = r.json()
    except ValueError:
        return False, f"GTalk trả về mã {r.status_code} (không phải JSON)."
    if not isinstance(js, dict):
        return False, f"GTalk trả về dữ liệu lạ (mã {r.status_code})."
    if r.status_code == 200 and js.get("errorCode") == "success":
        return True, js.get("data") or {}
    err = (js.get("error") or {}).get("errorMessage") or js.get("errorCode") or f"mã {r.status_code}"
    return False, f"GTalk báo lỗi: {_gt_safe(err)}"


def gtalk_upload_image(channel_id: str, png: bytes, filename: str) -> tuple[bool, tuple | str]:
    """Tải ảnh lên GTalk (3 bước: initiate -> PUT S3 ảnh gốc + ảnh thu nhỏ -> complete).
    Trả (True, (fileId, rộng, cao)) hoặc (False, lý do). Mỗi kênh phải tải riêng vì file gắn với kênh."""
    im = Image.open(io.BytesIO(png))
    w, h = im.size
    thumb = im.copy()
    thumb.thumbnail((600, 600), Image.LANCZOS)          # vừa khung 600x600, giữ tỷ lệ, không phóng to
    tb = io.BytesIO()
    thumb.save(tb, format="PNG", optimize=True)
    ok, data = _gt_post("/api/gtalk/initiate-upload", {
        "ChannelId": channel_id, "FileName": filename, "FileSize": str(len(png)),
        "MimeType": "image/png", "Metadata": json.dumps({"width": w, "height": h})})
    if not ok:
        return False, data
    for url, payload in ((data.get("PresignedURL"), png), (data.get("PresignedThumbURL"), tb.getvalue())):
        if not url:
            return False, "GTalk không trả về link tải ảnh lên."
        try:
            r = requests.put(url, data=payload, headers={"Content-Type": "image/png"}, timeout=120)
        except requests.RequestException as exc:
            return False, f"Lỗi tải ảnh lên: {_gt_safe(exc)}"
        if r.status_code != 200:
            return False, (f"Tải ảnh lên kho lưu trữ thất bại (mã {r.status_code}"
                           + (", link đã hết hạn" if r.status_code == 403 else "") + ").")
    ok, done = _gt_post("/api/gtalk/complete-upload", {"UploadId": data.get("UploadId")})
    if not ok:
        return False, done
    return True, (str(done.get("Id")), w, h)


def gtalk_send_rank(channel_id: str, png: bytes, text: str, filename: str) -> tuple[bool, str]:
    """Gửi ảnh xếp hạng kèm thông báo vào MỘT nhóm GTalk.
    Thông báo <= 1024 ký tự làm chú thích của ảnh; dài hơn thì gửi ảnh rồi gửi tin nhắn riêng."""
    text = clean_tele_text(text)
    caption = text if len(text) <= GTALK_CAPTION_MAX else ""
    ok, up = gtalk_upload_image(channel_id, png, filename)
    if not ok:
        return False, str(up)
    file_id, w, h = up
    attachment: dict = {"items": [{"image": {"fileId": file_id, "width": w, "height": h}}]}
    if caption:
        attachment["caption"] = caption
    ok, err = _gt_post("/api/gtalk/send-message", {
        "channelId": channel_id, "clientMsgId": _gt_msg_id(), "content": {"attachment": attachment}})
    if not ok:
        return False, str(err)
    if text and not caption:
        ok, err = _gt_post("/api/gtalk/send-message", {
            "channelId": channel_id, "clientMsgId": _gt_msg_id(),
            "content": {"text": text, "parseMode": "PLAIN_TEXT"}})
        if not ok:
            return False, f"Đã gửi ảnh nhưng chưa gửi được thông báo: {err}"
        return True, "Đã gửi ảnh và thông báo (thông báo dài nên gửi thành tin riêng)."
    return True, "Đã gửi ảnh kèm thông báo."


def send_rank_everywhere(png: bytes, text: str, filename: str, use_telegram: bool,
                         groups: list[str]) -> list[tuple[str, bool, str]]:
    """Gửi cùng một ảnh + thông báo tới Telegram và/hoặc nhiều nhóm GTalk.
    Một nơi lỗi không làm dừng các nơi còn lại. Trả danh sách (nơi nhận, thành công, thông điệp)."""
    results: list[tuple[str, bool, str]] = []
    if not _can_send():
        return [("Gửi thông báo", False, "Chỉ Quản lý khu vực được gửi thông báo.")]
    if use_telegram:
        ok, msg = send_telegram_photo(png, text, filename)
        results.append(("Telegram", ok, msg))
    for g in groups:
        cid = GTALK_CHANNELS.get(g)
        if not cid:
            results.append((f"GTalk · {g}", False, "Nhóm không còn trong cấu hình GTALK_CHANNELS."))
            continue
        try:
            ok, msg = gtalk_send_rank(cid, png, text, filename)
        except Exception as exc:  # noqa: BLE001  (một nhóm lỗi không làm hỏng cả loạt)
            ok, msg = False, f"Lỗi không xác định: {_gt_safe(exc)}"
        results.append((f"GTalk · {g}", ok, msg))
    return results


RANK_TONES = {
    "Vui vẻ, khích lệ": "Giọng thân thiện, tích cực, truyền năng lượng như một quản lý đang cổ vũ đội.",
    "Trang trọng": "Giọng nghiêm túc, lịch sự, như một thông báo chính thức của khu vực.",
}


def describe_period(a: pd.Timestamp, b: pd.Timestamp) -> tuple[str, str]:
    """Gọi đúng tên khoảng thời gian đang xem: 'ngày', 'tuần', 'tháng' hoặc 'từ … đến …'.
    Trả (mô tả, cách nói về lần tiếp theo). Dùng cho thông báo AI viết, tránh chữ 'kỳ' chung chung."""
    if a == b:
        return f"ngày {a:%d/%m/%Y}", "ngày mai"
    if a.weekday() == 0 and (b - a).days == 6:
        return f"tuần {a:%d/%m}–{b:%d/%m/%Y}", "tuần sau"
    if a.day == 1 and b == month_end(a):
        return f"tháng {a:%m/%Y}", "tháng sau"
    return f"từ ngày {a:%d/%m/%Y} đến ngày {b:%d/%m/%Y}", "thời gian tới"


def rank_notice_prompt(tone: str, thoi_gian: str, tiep_theo: str, pham_vi: str, top_txt: str,
                       n_total: int, n_dat: int) -> str:
    return f"""Bạn là Quản lý khu vực của GHN, soạn thông báo gửi vào nhóm Telegram của nhân viên giao hàng
về bảng xếp hạng tỷ lệ giao thành công (%GTC). {RANK_TONES.get(tone, '')}

SỐ LIỆU THẬT (chỉ dùng đúng những số này):
- Thời gian xếp hạng: {thoi_gian}. Phạm vi: {pham_vi}.
- Có {n_total} nhân viên xếp hạng, {n_dat} người đạt mục tiêu %GTC từ 80%.
- Top 3 (xếp theo %GTC cao nhất):
{top_txt}

YÊU CẦU — VIẾT NGẮN GỌN:
- Tiếng Việt, TỐI ĐA 400 ký tự, VĂN BẢN THUẦN: không markdown, không dấu * hay #.
- Tối đa 4 emoji (tính cả 3 huy chương). Không rào đón, không câu sáo rỗng, không lặp ý.
- Gọi thời gian đúng như ghi ở "Thời gian xếp hạng" (ví dụ "ngày 21/10/2026", "tuần 20/10–26/10/2026",
  "tháng 10/2026"). TUYỆT ĐỐI không dùng từ "kỳ"; khi nói về lần sau thì dùng "{tiep_theo}".
- Bố cục đúng như mẫu dưới, MỖI NGƯỜI TOP 3 MỘT DÒNG RIÊNG, có MỘT DÒNG TRỐNG giữa các phần:
Tiêu đề ngắn kèm thời gian xếp hạng

🥇 Tên A — 92,1%
🥈 Tên B — 90,5%
🥉 Tên C — 89,0%

"{n_dat}/{n_total} bạn đạt mục tiêu %GTC ≥ 80%" và một lời động viên ngắn.
Một câu kêu gọi cho {tiep_theo}, nhắc xem ảnh bảng xếp hạng đính kèm.
- TUYỆT ĐỐI không nêu tên hay số liệu của người xếp thấp, không chê trách ai cụ thể.
- Giữ nguyên cách viết tên như trong số liệu. Không bịa thêm số liệu hay chính sách thưởng phạt.
- Chỉ trả về nội dung thông báo, không giải thích thêm."""


LUONG_LOW = {"min": 300_000, "pct": 75, "ngay": 3}   # mặc định cảnh báo lương thấp


LUONG_MIN_NGAY = 3    # dưới 3 ngày dữ liệu thì không vẽ biểu đồ theo ngày (cột thành sợi chỉ, trục lệch)


def ve_luong_don(g: pd.DataFrame) -> None:
    """Vẽ biểu đồ tổng lương + đơn GTC/LTC theo ngày; kỳ mới có ít ngày thì ghi chú thay vì vẽ biểu đồ vỡ."""
    n = int(g["Ngày"].nunique()) if g is not None and not g.empty else 0
    if n < LUONG_MIN_NGAY:
        note(f"Kỳ đang xem mới có {n} ngày dữ liệu lương. Biểu đồ theo ngày sẽ hiện khi có từ "
             f"{LUONG_MIN_NGAY} ngày; số liệu tổng xem ở các ô phía trên.")
        return
    plot_chart(luong_don_fig(g), width="stretch")


def luong_don_fig(g: pd.DataFrame, title: str = "Tổng lương, đơn GTC và LTC theo ngày"):
    """Tổng lương theo ngày kèm số đơn, mỗi loại số một hàng riêng chung trục ngày (nhãn không đè nhau).
    `g`: Ngày | Lương | GTC | LTC [| Gán] (mỗi ngày một dòng, chỉ những ngày có dữ liệu).
    Có cột Gán thì vẽ 3 hàng: %GTC (= đơn GTC ÷ đơn gán), Tổng lương, cột Đơn gán / GTC / LTC."""
    g = g.sort_values("Ngày")
    if "Gán" in g.columns and pd.to_numeric(g["Gán"], errors="coerce").fillna(0).sum() > 0:
        return _luong_gan_fig(g, "%GTC, tổng lương, đơn gán, GTC và LTC theo ngày"
                              if title == "Tổng lương, đơn GTC và LTC theo ngày" else title)
    # Hàng trên: tổng lương (trục tiền phóng theo dữ liệu); hàng dưới: đơn GTC và đơn LTC từ 0.
    fig = two_row_fig(g["Ngày"], [("Đơn GTC", g["GTC"], COL_GTC), ("Đơn LTC", g["LTC"], COL_LTC)],
                      [("Tổng lương (đ)", g["Lương"], SUCCESS, "circle")], title,
                      line_pct=False, line_title="Tổng lương (đ)", height=480)
    return fig


def _luong_gan_fig(g: pd.DataFrame, title: str):
    """3 hàng chung trục ngày: %GTC, Tổng lương, cột Đơn gán / Đơn GTC / Đơn LTC."""
    x = g["Ngày"]
    gan = pd.to_numeric(g["Gán"], errors="coerce")
    r = np.where(gan > 0, pd.to_numeric(g["GTC"], errors="coerce") / gan.where(gan > 0) * 100, np.nan)
    fig = make_subplots(rows=3, cols=1, shared_xaxes=True, row_heights=[0.3, 0.3, 0.4], vertical_spacing=0.06)
    # Hàng 1: %GTC (trục phóng theo dữ liệu)
    fig.add_trace(go.Scatter(x=x, y=r, name="% GTC", mode="lines+markers+text", line=dict(color=COL_MAIN, width=3),
                             marker=dict(size=7, line=dict(width=1.5, color="#FFF")),
                             text=key_labels(r, pct_label), textposition="top center", cliponaxis=False,
                             textfont=dict(color=COL_MAIN, **LABEL_FONT),
                             hovertemplate="%{x|%d/%m}<br>%GTC %{y:.2f}%<extra></extra>"), row=1, col=1)
    rng = zoom_range(r, True)
    fig.update_yaxes(title_text="%GTC", ticksuffix="%", row=1, col=1, **({"range": rng} if rng else {}))
    # Hàng 2: tổng lương
    fig.add_trace(go.Scatter(x=x, y=g["Lương"], name="Tổng lương (đ)", mode="lines+markers+text",
                             line=dict(color=SUCCESS, width=3), marker=dict(size=7, line=dict(width=1.5, color="#FFF")),
                             text=key_labels(g["Lương"], money_label), textposition="top center", cliponaxis=False,
                             textfont=dict(color=SUCCESS, **LABEL_FONT),
                             hovertemplate="%{x|%d/%m}<br>Tổng lương %{y:,.0f} đ<extra></extra>"), row=2, col=1)
    rng_l = zoom_range(g["Lương"], False)
    fig.update_yaxes(title_text="Tổng lương", row=2, col=1, **({"range": rng_l} if rng_l else {}))
    if rng_l:
        tv = list(np.linspace(rng_l[0], rng_l[1], 4))[1:]
        fig.update_yaxes(tickvals=tv, ticktext=[money_label(v) for v in tv], row=2, col=1)
    # Hàng 3: số đơn, trục từ 0
    nhieu = len(g) > 10
    cot = [("Đơn gán", gan, COL_VOL), ("Đơn GTC", g["GTC"], COL_GTC), ("Đơn LTC", g["LTC"], COL_LTC)]
    for name, y, color in cot:
        fig.add_trace(go.Bar(x=x, y=y, name=name, marker_color=color, marker_line_width=0,
                             text=point_labels(y, num_label), textposition="outside", cliponaxis=False,
                             textangle=-90 if nhieu else 0, textfont=dict(color=MUTED, **LABEL_FONT),
                             hovertemplate="%{x|%d/%m}<br>" + name + " %{y:,.0f}<extra></extra>"), row=3, col=1)
    bmax = max(float(np.nan_to_num(pd.to_numeric(pd.Series(list(y)), errors="coerce").max())) for _, y, _ in cot) or 1.0
    fig.update_yaxes(title_text="Số đơn", row=3, col=1, range=[0, bmax * 1.35])
    fig.update_layout(title=title, height=640, barmode="group", bargap=0.2)
    return fig


def luong_ngay(ma: str, a, b) -> pd.Series:
    """Tổng lương từng ngày của một nhân viên trong [a, b] (sheet Lương), index là Ngày."""
    ln = DF_LUONG_NGAY
    c_nv, c_t = pick_col(ln, [["nhan vien"]]), pick_col(ln, [["tong luong"]])
    if ln.empty or not (c_nv and c_t):
        return pd.Series(dtype=float)
    x = ln[(ln[c_nv].map(staff_id) == ma) & (ln["Ngày"] >= a) & (ln["Ngày"] <= b)]
    return pd.to_numeric(x[c_t], errors="coerce").groupby(x["Ngày"]).sum(min_count=1)


def luong_staff_chart(ma: str, a, b):
    """Biểu đồ theo ngày của một nhân viên: cột đơn gán, đơn GTC (sheet năng suất) và đường lương ngày
    (sheet Lương). Khoảng ngắn thì kéo về đủ 14 ngày tính tới ngày cuối để thấy diễn biến."""
    b = pd.Timestamp(b).normalize()
    a = min(pd.Timestamp(a).normalize(), b - pd.Timedelta(days=13))
    ns = hr_daily(DF_NSGTC)
    ns = ns[(ns["MaNV"] == ma) & (ns["Ngày"] >= a) & (ns["Ngày"] <= b)]
    ns = ns.groupby("Ngày")[["Gán", "GTC"]].sum()
    ns = ns[(ns["Gán"] > 0) | (ns["GTC"] > 0)]
    luong = luong_ngay(ma, a, b)
    # Chỉ những ngày có đơn hoặc có lương; ngày nghỉ không hiện trên trục.
    days = pd.DatetimeIndex(sorted(set(ns.index) | set(luong.dropna().index))) if len(ns) or len(luong) \
        else pd.DatetimeIndex([b])
    ns = ns.reindex(days)
    luong = luong.reindex(days)
    # Hàng trên: lương ngày (trục tiền phóng theo dữ liệu); hàng dưới: đơn gán / đơn GTC từ 0.
    fig = two_row_fig(days, [("Đơn gán", ns["Gán"], COL_VOL), ("Đơn GTC", ns["GTC"], COL_GTC)],
                      [("Lương ngày (đ)", luong, SUCCESS, "circle")], "Đơn gán · GTC · Lương ngày",
                      line_pct=False, line_title="Lương (đ)", height=480)
    return fig


def luong_low_warning(LN: pd.DataFrame, a, b) -> None:
    """Tab Cảnh báo lương thấp: lương TB/ngày công dưới mức tối thiểu, hoặc thấp hơn x% trung vị
    lương TB/ngày của nhân viên cùng bưu cục. Bỏ người làm quá ít ngày và người đã nghỉ việc.
    Bấm chọn một dòng để xem biểu đồ đơn gán, GTC và lương ngày của người đó."""
    section(f"Cảnh báo nhân viên lương thấp {a:%d/%m/%Y} – {b:%d/%m/%Y}")
    nv_col, c_tong0, c_ngay0 = (pick_col(LN, [["nhan vien"]]), pick_col(LN, [["tong luong"]]),
                                pick_col(LN, [["so ngay di lam"]]))
    if LN.empty or not (nv_col and c_tong0):
        note("Chưa có dữ liệu lương trong khoảng ngày đã chọn (sheet Lương).")
        return
    d = LN.assign(MaNV=LN[nv_col].map(staff_id), _tong=LN[c_tong0],
                  _ngay=LN[c_ngay0] if c_ngay0 else 1)
    # Ngưỡng thu gọn mặc định, bấm mở khi cần chỉnh. key cố định: tiêu đề hiện ngưỡng đang dùng nên đổi
    # theo giá trị, không có key thì ô mở ra sẽ tự đóng lại mỗi lần chỉnh.
    ss = st.session_state
    dang_dung = (f"dưới {fmt_money(ss.get('luong_low_min', LUONG_LOW['min']))}/ngày hoặc dưới "
                 f"{ss.get('luong_low_pct', LUONG_LOW['pct'])}% trung vị · từ "
                 f"{ss.get('luong_low_ngay', LUONG_LOW['ngay'])} ngày công")
    with st.expander(f"Điều chỉnh ngưỡng cảnh báo ({dang_dung})", key="exp_luong_low"):
        w1, w2, w3 = st.columns(3)
        with w1:
            muc_min = st.number_input("Lương TB/ngày công dưới (đ)", 0, 2_000_000, LUONG_LOW["min"], 10_000,
                                      key="luong_low_min")
        with w2:
            pct = st.number_input("Hoặc dưới % trung vị bưu cục", 10, 100, LUONG_LOW["pct"], 5,
                                  key="luong_low_pct",
                                  help="Trung vị: lương TB/ngày của người đứng giữa khi xếp nhân viên bưu cục "
                                       "từ thấp đến cao; không bị vài người quá cao hay quá thấp kéo lệch.")
        with w3:
            ngay_min = st.number_input("Chỉ xét người làm từ (ngày công)", 1, 31, LUONG_LOW["ngay"], 1,
                                       key="luong_low_ngay")

    # Trung vị tính trên TOÀN bưu cục trong khoảng ngày (không theo bộ lọc nhân viên).
    allc = DF_LUONG_NGAY[(DF_LUONG_NGAY["Ngày"] >= a) & (DF_LUONG_NGAY["Ngày"] <= b)]
    c_tong, c_ngay = pick_col(allc, [["tong luong"]]), pick_col(allc, [["so ngay di lam"]])
    if allc.empty or not c_tong:
        return
    ref = (allc.assign(MaNV=allc[nv_col].map(staff_id), _t=allc[c_tong],
                       _n=allc[c_ngay] if c_ngay else 1)
           .groupby("MaNV").agg(bc=("Bưu Cục", "last"), t=("_t", "sum"), n=("_n", "sum")))
    ref = ref[ref["n"] >= ngay_min]
    med = (ref["t"] / ref["n"]).groupby(ref["bc"]).median().astype(float)

    p = d.groupby("MaNV").agg(ten=(nv_col, "last"), bc=("Bưu Cục", "last"), t=("_tong", "sum"),
                              n=("_ngay", "sum"))
    p = p[(p["n"] >= ngay_min) & ~p.index.isin(nghi_viec(b))]
    if p.empty:
        st.markdown(f"<div class='ghn-alert ok'><span class='a-tag tag-ok'>CHƯA ĐỦ DỮ LIỆU</span>"
                    f"Chưa có nhân viên nào đủ {ngay_min} ngày công trong khoảng ngày đã chọn.</div>",
                    unsafe_allow_html=True)
        return
    p["tb"] = p["t"] / p["n"]
    p["med"] = p["bc"].map(med).astype(float)
    p["ty_le"] = p["tb"] / p["med"] * 100
    duoi_min, duoi_med = p["tb"] < muc_min, p["ty_le"] < pct
    low = p[duoi_min | duoi_med].sort_values("tb")
    if low.empty:
        st.markdown("<div class='ghn-alert ok'><span class='a-tag tag-ok'>ỔN ĐỊNH</span>"
                    "Không có nhân viên nào lương thấp theo ngưỡng đang chọn.</div>", unsafe_allow_html=True)
        return

    cao = int((duoi_min & duoi_med).loc[low.index].sum())
    st.markdown(f"<div class='ghn-alert {'danger' if cao else ''}'><span class='a-tag "
                f"{'tag-danger' if cao else 'tag-warn'}'>{'CẦN XỬ LÝ' if cao else 'THEO DÕI'}</span>"
                f"<b>{len(low)}</b> nhân viên lương thấp, <b>{cao}</b> người dưới cả hai ngưỡng.</div>",
                unsafe_allow_html=True)
    ly_do = [", ".join(x for x, ok in ((f"dưới {fmt_money(muc_min)}/ngày", m1),
                                       (f"bằng {r:.0f}% trung vị bưu cục", m2)) if ok)
             for m1, m2, r in zip(duoi_min.loc[low.index], duoi_med.loc[low.index], low["ty_le"])]
    bang = pd.DataFrame({
        "Mức": np.where(duoi_min.loc[low.index] & duoi_med.loc[low.index], "Cao", "Trung bình"),
        "Nhân viên": low["ten"].map(staff_label), "Bưu cục": low["bc"],
        "Ngày công": low["n"], "Tổng lương (đ)": low["t"].round(0),
        "Lương TB/ngày (đ)": low["tb"].round(0), "Trung vị BC/ngày (đ)": low["med"].round(0),
        "Lý do": ly_do}).reset_index(drop=True)
    # Khóa không bắt đầu bằng tiền tố bộ lọc: bảng có chọn dòng không cho gán lại giá trị qua session_state.
    chon = st.dataframe(vn_so(bang, ("Ngày công", "Tổng lương (đ)", "Lương TB/ngày (đ)", "Trung vị BC/ngày (đ)")),
                        hide_index=True, width="stretch", on_select="rerun",
                        selection_mode="single-row", key="tbl_luong_low")
    dong = [i for i in chon.selection.rows if 0 <= i < len(low)]
    if dong:
        r = low.iloc[dong[0]]
        section(f"{staff_label(r['ten'])} · {r['bc']}")
        k1, k2, k3, k4 = st.columns(4)
        nv_ngay = d[d["MaNV"] == low.index[dong[0]]].groupby("Ngày").agg(t=("_tong", "sum"), n=("_ngay", "sum"))
        sp_tb = spark_by_day(nv_ngay["t"] / nv_ngay["n"].where(nv_ngay["n"] > 0))
        for col, (t, v, sp) in zip((k1, k2, k3, k4), (
                ("Lương TB/ngày công (VNĐ)", fmt_money(r["tb"]), sp_tb),
                ("Trung vị bưu cục/ngày (VNĐ)", fmt_money(r["med"]), None),
                ("Tổng lương (VNĐ)", fmt_money(r["t"]), spark_by_day(nv_ngay["t"])),
                ("Ngày công (ngày)", f"{fmt_int(r['n'])}", None))):
            with col:
                st.markdown(metric_card(t, v, None, "đ", accent=t.startswith("Lương TB"), ky=fmt_ky(a, b),
                                        spark=sp), unsafe_allow_html=True)
        plot_chart(luong_staff_chart(low.index[dong[0]], a, b), width="stretch")


def cung_ky(a, b) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Cùng kỳ tháng trước: cùng khoảng ngày lùi 1 tháng (16–27/11 -> 16–27/10; 31/03 -> 28 hoặc 29/02)."""
    return pd.Timestamp(a) - pd.DateOffset(months=1), pd.Timestamp(b) - pd.DateOffset(months=1)


def luong_tab(LN: pd.DataFrame, a, b, all_bc: bool, LN_ck: pd.DataFrame | None = None,
              mot_nv: bool = False, LN_bc: pd.DataFrame | None = None, nv_chon: str | None = None) -> None:
    """Tab Lương: số liệu từ sheet Lương (mỗi dòng là lương 1 nhân viên trong 1 ngày).
    `LN_ck`: số liệu CÙNG KỲ tháng trước (cùng bộ lọc) để ghi tăng / giảm ở các ô và bảng nhân viên.
    `mot_nv`: đang lọc một nhân viên -> ô "Số nhân viên" đổi thành "Số ngày công"."""
    section(f"Lương nhân viên {a:%d/%m/%Y} – {b:%d/%m/%Y}")
    c = {k: pick_col(LN, keys) for k, keys in {
        "nv": [["nhan vien"]], "tn": [["tham nien"]], "tong": [["tong luong"]],
        "ngay": [["so ngay di lam"]], "gan_giao": [["so don gan giao"]], "gan_lay": [["so don gan lay"]],
        "giao": [["don giao tinh luong"]], "lay": [["don lay tinh luong"]], "db": [["luong dam bao"]],
    }.items()}
    if LN.empty or not (c["nv"] and c["tong"]):
        note("Chưa có dữ liệu lương trong khoảng ngày đã chọn (sheet Lương).")
        return

    d = LN.copy()
    d["MaNV"] = d[c["nv"]].map(staff_id)
    num = lambda k: d[c[k]] if c[k] else 0      # noqa: E731
    d["_tong"], d["_ngay"] = num("tong"), (num("ngay") if c["ngay"] else 1)
    d["_gan"], d["_giao"], d["_lay"], d["_db"] = num("gan_giao"), num("giao"), num("lay"), num("db")

    tong, ngay_cong = float(d["_tong"].sum()), float(d["_ngay"].sum())
    theo_ngay = d.assign(_g=pd.to_numeric(d["_giao"], errors="coerce")).groupby("Ngày").agg(
        t=("_tong", "sum"), n=("_ngay", "sum"), nv=("MaNV", "nunique"), g=("_g", "sum"))

    # ── Cùng kỳ tháng trước: cùng cách tính, cùng bộ lọc ─────────────────
    pa, pb = cung_ky(a, b)
    ck = pd.DataFrame()
    if LN_ck is not None and not LN_ck.empty and c["nv"] and c["tong"] and c["tong"] in LN_ck.columns:
        ck = LN_ck.copy()
        ck["MaNV"] = ck[c["nv"]].map(staff_id)
        num_ck = lambda k: pd.to_numeric(ck[c[k]], errors="coerce").fillna(0) if c[k] and c[k] in ck else 0  # noqa: E731
        ck["_tong"], ck["_ngay"] = num_ck("tong"), (num_ck("ngay") if c["ngay"] else 1)
        ck["_giao"], ck["_lay"] = num_ck("giao"), num_ck("lay")
    co_ck = not ck.empty
    tong_ck = float(ck["_tong"].sum()) if co_ck else 0.0
    ngay_ck = float(ck["_ngay"].sum()) if co_ck else 0.0
    gia_tri = {
        "tong": (tong, tong_ck),
        "nv": (float(d["MaNV"].nunique()), float(ck["MaNV"].nunique()) if co_ck else 0.0),
        "tb": (tong / ngay_cong if ngay_cong else 0.0, tong_ck / ngay_ck if ngay_ck else 0.0),
        "gtc": (float(pd.to_numeric(d["_giao"], errors="coerce").sum()),
                float(ck["_giao"].sum()) if co_ck else 0.0),
        "ltc": (float(pd.to_numeric(d["_lay"], errors="coerce").sum()),
                float(ck["_lay"].sum()) if co_ck else 0.0),
        "ngay": (ngay_cong, ngay_ck),
    }
    # Đơn giá TB / đơn = tổng lương ÷ (đơn giao + đơn lấy tính lương): mỗi đơn làm được bao nhiêu tiền lương
    _sl = gia_tri["gtc"][0] + gia_tri["ltc"][0]
    _sl_ck = gia_tri["gtc"][1] + gia_tri["ltc"][1]
    gia_tri["dg"] = (tong / _sl if _sl else 0.0, tong_ck / _sl_ck if _sl_ck else 0.0)

    ky_ck = f"{pa:%d/%m}–{pb:%d/%m}"

    def so_sanh(k: str, them: str) -> tuple[float | None, str]:
        """(chênh lệch so với cùng kỳ, dòng phụ "(+x%) so với cùng kỳ dd/mm–dd/mm"). Dòng này tô xanh/đỏ theo
        tăng giảm nên chỉ ghi phần so sánh, không ghép thông tin khác vào."""
        nay, truoc = gia_tri[k]
        if not co_ck or not truoc:
            return None, f"chưa có số cùng kỳ {ky_ck}"
        return nay - truoc, f"({(nay - truoc) / truoc * 100:+.1f}%) so với cùng kỳ {ky_ck}"

    theo_ngay["l"] = d.assign(_l=pd.to_numeric(d["_lay"], errors="coerce")).groupby("Ngày")["_l"].sum()
    # Lọc một nhân viên: "Số nhân viên" luôn là 1 nên thay bằng "Số ngày công" của người đó.
    o_nv = (("Số ngày công (ngày)", "ngay", fmt_int(ngay_cong), "", spark_by_day(theo_ngay["n"]), "ngày")
            if mot_nv else
            ("Số nhân viên (người)", "nv", fmt_int(d['MaNV'].nunique()), f"{fmt_int(ngay_cong)} ngày công",
             spark_by_day(theo_ngay["nv"]), "người"))
    # 2 hàng x 3 ô: hàng trên là TIỀN (tổng lương, lương TB / ngày công, đơn giá TB / đơn),
    # hàng dưới là SỐ LƯỢNG (nhân viên hoặc ngày công, đơn GTC, đơn LTC).
    o_tien = (
        ("Tổng lương (VNĐ)", "tong", fmt_money(tong), f"{d['Ngày'].nunique()} ngày có dữ liệu",
         spark_by_day(theo_ngay["t"]), "đ"),
        ("Lương TB / ngày công (VNĐ)", "tb", fmt_money(tong / ngay_cong if ngay_cong else 0), "",
         spark_by_day(theo_ngay["t"] / theo_ngay["n"].where(theo_ngay["n"] > 0)), "đ"),
        ("Đơn giá TB / đơn (VNĐ)", "dg", fmt_money(gia_tri["dg"][0]), "",
         spark_by_day(theo_ngay["t"] / (theo_ngay["g"] + theo_ngay["l"]).where((theo_ngay["g"] + theo_ngay["l"]) > 0)),
         "đ"))
    o_so = (
        o_nv,
        ("Đơn GTC tính lương (đơn)", "gtc", fmt_int(d['_giao'].sum()), "", spark_by_day(theo_ngay["g"]), "đơn"),
        ("Đơn LTC tính lương (đơn)", "ltc", fmt_int(d['_lay'].sum()), "", spark_by_day(theo_ngay["l"]), "đơn"))
    for hang in (o_tien, o_so):
        for col, (t, k, v, them, sp, u) in zip(st.columns(3), hang):
            delta, sub = so_sanh(k, them)
            with col:
                st.markdown(metric_card(t, v, delta, u, True, delta is not None, sub=sub,
                                        accent=t.startswith("Tổng lương"), ky=fmt_ky(a, b), spark=sp),
                            unsafe_allow_html=True)

    # Đơn GTC = "Đơn giao tính lương", Đơn LTC = "Đơn lấy tính lương" của chính sheet Lương
    # (đã đối chiếu: khớp số GTC của sheet Năng suất nhân viên).
    # Đơn gán = "Số đơn gán Giao" của sheet Lương; %GTC = đơn GTC ÷ đơn gán (cùng sheet, cùng người, cùng ngày).
    g_day = (d.assign(_g=pd.to_numeric(d["_giao"], errors="coerce"), _l=pd.to_numeric(d["_lay"], errors="coerce"),
                      _n=pd.to_numeric(d["_gan"], errors="coerce"))
               .groupby("Ngày", as_index=False).agg(Lương=("_tong", "sum"), GTC=("_g", "sum"), LTC=("_l", "sum"),
                                                    Gán=("_n", "sum")))
    by_day = g_day
    if all_bc:
        ve_luong_don(by_day)
    else:
        # Chọn một bưu cục: biểu đồ theo ngày rộng hết khung, tổng lương từng nhân viên nằm NGAY BÊN DƯỚI
        # (cùng bố cục với khi xem tất cả bưu cục).
        ve_luong_don(by_day)
        g_nv = d.groupby("MaNV").agg(ten=(c["nv"], "last"), t=("_tong", "sum")).sort_values("t")
        fig_nv = go.Figure(go.Bar(
            x=g_nv["t"], y=g_nv["ten"].map(staff_label), orientation="h", marker_color=SUCCESS,
            text=[money_label(v) for v in g_nv["t"]], textposition="outside", cliponaxis=False,
            hovertemplate="%{y}<br>%{x:,.0f} đ<extra></extra>"))
        x_max = float(g_nv["t"].max() or 0) or 1.0
        tv = list(np.linspace(0, x_max * 1.15, 5))
        fig_nv.update_layout(title="Tổng lương theo nhân viên", showlegend=False, bargap=0.3,
                             height=max(340, 30 * len(g_nv) + 130), margin=dict(l=10, r=90, t=70, b=50))
        fig_nv.update_xaxes(title_text="Tổng lương", range=[0, x_max * 1.15], tickvals=tv,
                            ticktext=[money_label(v) for v in tv])
        fig_nv.update_yaxes(automargin=True, tickfont=dict(size=13))
        plot_chart(fig_nv, ky=fmt_ky(a, b), width="stretch")
    # Tương quan năng suất – lương và đơn giá TB / đơn từng nhân viên (chuyển từ tab Sản lượng · Năng suất · Lương)
    luong_nhan_vien(LN, LN_bc if LN_bc is not None else LN, a, b, nv_chon)


# ── Tương quan sản lượng · năng suất · lương ───────────────────────────
MAU_BC = CAT[:3]


def luong_so_lieu(LN: pd.DataFrame) -> pd.DataFrame:
    """Sheet Lương -> mỗi nhân viên mỗi ngày: MaNV, Nhân viên, Bưu Cục, Ngày, Gán, GTC, LTC, SL (= GTC + LTC),
    Ngày công, Lương. Đơn giá / đơn = Lương ÷ SL; năng suất = SL ÷ ngày công; %GTC = GTC ÷ đơn gán giao."""
    cols = ["MaNV", "Nhân viên", "Bưu Cục", "Ngày", "Gán", "GTC", "LTC", "SL", "Ngày công", "Lương"]
    if LN is None or LN.empty:
        return pd.DataFrame(columns=cols)
    c = {k: pick_col(LN, keys) for k, keys in {
        "nv": [["nhan vien"]], "tong": [["tong luong"]], "ngay": [["so ngay di lam"]],
        "gan": [["so don gan giao"]], "giao": [["don giao tinh luong"]], "lay": [["don lay tinh luong"]]}.items()}
    if not (c["nv"] and c["tong"]):
        return pd.DataFrame(columns=cols)
    num = lambda k: pd.to_numeric(LN[c[k]], errors="coerce").fillna(0) if c[k] else 0   # noqa: E731
    d = pd.DataFrame({"MaNV": LN[c["nv"]].map(staff_id), "Nhân viên": LN[c["nv"]].map(staff_label),
                      "Bưu Cục": LN["Bưu Cục"], "Ngày": LN["Ngày"], "Gán": num("gan"), "GTC": num("giao"),
                      "LTC": num("lay"), "Ngày công": num("ngay") if c["ngay"] else 1.0, "Lương": num("tong")})
    d["SL"] = d["GTC"] + d["LTC"]
    return d[cols]


def _chi_so(g: pd.DataFrame) -> pd.Series:
    """Chỉ số gộp của một nhóm dòng: cộng tổng rồi mới chia (không lấy trung bình các tỷ lệ)."""
    sl, nc, gan, luong = g["SL"].sum(), g["Ngày công"].sum(), g["Gán"].sum(), g["Lương"].sum()
    return pd.Series({
        "NV": g["MaNV"].nunique() if "MaNV" in g else 1, "Ngày công": nc, "Sản lượng": sl, "GTC": g["GTC"].sum(), "LTC": g["LTC"].sum(),
        "Năng suất": sl / nc if nc else np.nan, "%GTC": g["GTC"].sum() / gan * 100 if gan else np.nan,
        "Tổng lương": luong, "Lương/ngày": luong / nc if nc else np.nan, "Đơn giá/đơn": luong / sl if sl else np.nan})


def luong_nhan_vien(LN: pd.DataFrame, LN_bc: pd.DataFrame, a, b, nv_chon: str | None) -> None:
    """Tab Lương, phần từng nhân viên: tương quan năng suất – lương và đơn giá trung bình một đơn.
    LN: số liệu đang lọc (bưu cục + nhân viên); LN_bc: cả bưu cục (không lọc nhân viên) để đặt nhân viên đang chọn
    cạnh đồng nghiệp."""
    d, dbc = luong_so_lieu(LN), luong_so_lieu(LN_bc)
    ky = fmt_ky(a, b)
    if d.empty or d["SL"].sum() == 0:
        return
    # ── Tương quan năng suất – lương từng nhân viên ─────────────────────
    nen = dbc if nv_chon and not dbc.empty else d
    nv = nen.groupby("MaNV").apply(_chi_so, include_groups=False).reset_index()
    ten = nen.sort_values("Ngày").groupby("MaNV").agg(**{"Nhân viên": ("Nhân viên", "last"),
                                                         "Bưu Cục": ("Bưu Cục", "last")}).reset_index()
    nv = nv.merge(ten, on="MaNV")
    nv = nv[(nv["Ngày công"] > 0) & (nv["Sản lượng"] > 0)]
    if len(nv) >= 2:
        section(f"Tương quan năng suất và lương từng nhân viên · {ky}")
        x, y = nv["Năng suất"].astype(float), nv["Lương/ngày"].astype(float)
        r = float(np.corrcoef(x, y)[0, 1]) if x.std() > 0 and y.std() > 0 else np.nan
        he_so, chan = np.polyfit(x, y, 1) if x.std() > 0 else (np.nan, np.nan)
        mau = {b_: mau_bc(b_) or MAU_BC[i % len(MAU_BC)] for i, b_ in enumerate(sorted(nv["Bưu Cục"].unique()))}
        fig = go.Figure()
        co_lon = float(nv["Ngày công"].max()) or 1.0
        for b_, g in nv.groupby("Bưu Cục"):
            fig.add_trace(go.Scatter(
                x=g["Năng suất"], y=g["Lương/ngày"], mode="markers", name=b_,
                marker=dict(color=mau[b_], size=(10 + 16 * g["Ngày công"] / co_lon), opacity=0.85,
                            line=dict(width=1, color="#FFF")),
                customdata=np.stack([g["Nhân viên"].map(esc), g["Ngày công"], g["Sản lượng"], g["%GTC"],
                                     g["Đơn giá/đơn"]], axis=-1),
                hovertemplate="<b>%{customdata[0]}</b><br>Năng suất %{x:.1f} đơn/ngày · %{customdata[1]:.0f} ngày công"
                              "<br>Lương %{y:,.0f} đ/ngày · đơn giá %{customdata[4]:,.0f} đ/đơn"
                              "<br>Sản lượng %{customdata[2]:,.0f} đơn · %GTC %{customdata[3]:.1f}%<extra></extra>"))
        if nv_chon:
            sel = nv[nv["Nhân viên"] == nv_chon]
            if not sel.empty:
                fig.add_trace(go.Scatter(x=sel["Năng suất"], y=sel["Lương/ngày"], mode="markers+text",
                                         name="Đang chọn", text=[esc(nv_chon)], textposition="top center",
                                         marker=dict(size=22, color="rgba(0,0,0,0)", line=dict(width=3, color=ACCENT)),
                                         textfont=dict(color=ACCENT, size=12), hoverinfo="skip"))
        if pd.notna(he_so):
            xs = np.array([x.min(), x.max()])
            fig.add_trace(go.Scatter(x=xs, y=he_so * xs + chan, mode="lines", name="Xu hướng",
                                     line=dict(color=MUTED, dash="dash", width=1.5), hoverinfo="skip"))
        mx, my = float(x.median()), float(y.median())
        fig.add_vline(x=mx, line=dict(color=LINE, width=1.5, dash="dot"))
        fig.add_hline(y=my, line=dict(color=LINE, width=1.5, dash="dot"))
        for gx, gy, txt in ((1, 1, "Năng suất cao · lương cao"), (0, 1, "Năng suất thấp · lương cao"),
                            (1, 0, "Năng suất cao · lương thấp"), (0, 0, "Năng suất thấp · lương thấp")):
            fig.add_annotation(xref="x domain", yref="y domain", x=0.99 if gx else 0.01, y=0.98 if gy else 0.02,
                               xanchor="right" if gx else "left", yanchor="top" if gy else "bottom",
                               text=txt, showarrow=False, font=dict(size=11, color=MUTED))
        buoc = next((b_ for b_ in (50_000, 100_000, 200_000, 250_000, 500_000)
                     if (float(y.max()) - float(y.min())) / b_ <= 6), 1_000_000)
        tv = list(np.arange(np.floor(float(y.min()) / buoc) * buoc, float(y.max()) + buoc, buoc))
        fig.update_yaxes(title_text="Lương TB / ngày công", tickvals=tv, ticktext=[money_label(v) for v in tv])
        fig.update_xaxes(title_text="Năng suất (đơn tính lương / ngày công)")
        fig.update_layout(height=470, title="Năng suất và lương trung bình mỗi ngày công (cỡ chấm: số ngày công)",
                          legend=dict(orientation="h", y=-0.18), margin=dict(t=90, b=90))
        plot_chart(fig, ky=ky, width="stretch")
        if pd.notna(r):
            muc = ("rất chặt" if abs(r) >= 0.8 else "khá chặt" if abs(r) >= 0.6 else "vừa" if abs(r) >= 0.4 else "yếu")
            st.markdown(
                f"<div class='ghn-alert ok'><span class='a-tag tag-ok'>TƯƠNG QUAN</span>"
                f"Hệ số tương quan năng suất – lương <b>r = {r:.2f}</b> ({muc}): "
                f"{'lương đi cùng chiều năng suất' if r > 0 else 'lương đi ngược chiều năng suất'}. "
                f"Theo đường xu hướng, mỗi <b>+10 đơn/ngày</b> ứng với khoảng "
                f"<b>{fmt_money(abs(he_so) * 10)}</b> lương/ngày {'tăng thêm' if he_so > 0 else 'giảm đi'}. "
                f"Đường chấm: trung vị ({mx:,.1f} đơn/ngày · {fmt_money(my)}/ngày); người ở góc "
                f"<b>năng suất cao · lương thấp</b> là đơn giá mỗi đơn thấp (tuyến nhiều đơn rẻ / ít đơn lấy).</div>",
                unsafe_allow_html=True)

        # ── 4. Đơn giá TB / đơn từng nhân viên ───────────────────────────
        section(f"Đơn giá trung bình một đơn của từng nhân viên · {ky}")
        g = nv.sort_values("Đơn giá/đơn")
        tb_bc = nen.groupby("Bưu Cục").apply(lambda z: z["Lương"].sum() / z["SL"].sum() if z["SL"].sum() else np.nan,
                                             include_groups=False)
        fig = go.Figure(go.Bar(
            x=g["Đơn giá/đơn"], y=g["Nhân viên"].map(esc), orientation="h",
            marker_color=[ACCENT if (nv_chon and n == nv_chon) else mau[b_] for n, b_ in zip(g["Nhân viên"], g["Bưu Cục"])],
            hovertemplate="%{y}<br>Đơn giá %{x:,.0f} đ/đơn<extra></extra>"))
        fig.add_trace(go.Scatter(x=[tb_bc.get(b_) for b_ in g["Bưu Cục"]], y=g["Nhân viên"].map(esc), mode="markers",
                                 name="TB bưu cục", marker=dict(symbol="line-ns", size=16, line=dict(width=2.5, color=TEXT)),
                                 hovertemplate="TB bưu cục %{x:,.0f} đ/đơn<extra></extra>"))
        # nhãn gom thành một cột bên phải (không bị vạch trung bình bưu cục cắt ngang)
        x_nhan = float(g["Đơn giá/đơn"].max()) * 1.04
        fig.add_trace(go.Scatter(x=[x_nhan] * len(g), y=g["Nhân viên"].map(esc), mode="text", hoverinfo="skip",
                                 text=[f"<b>{fmt_money(v)}</b> · {fmt_int(sl)} đơn"
                                       for v, sl in zip(g["Đơn giá/đơn"], g["Sản lượng"])],
                                 textposition="middle right", textfont=dict(size=11, color=TEXT), cliponaxis=False))
        fig.update_xaxes(title_text="Đơn giá TB / đơn (đ)", range=[0, float(g["Đơn giá/đơn"].max()) * 1.55 or 1])
        fig.update_yaxes(automargin=True, tickfont=dict(size=11))
        fig.update_layout(height=max(320, 26 * len(g) + 120), showlegend=False, margin=dict(l=10, r=40, t=70, b=50),
                          title="Đơn giá TB / đơn (vạch đen: trung bình bưu cục) · nhãn: đơn giá · sản lượng")
        plot_chart(fig, ky=ky, width="stretch")

    if len(nv) and nv_chon:
        st.caption(f"Biểu đồ tương quan và đơn giá hiện cả bưu cục để so {nv_chon} với đồng nghiệp.")


_MEDALS = ("🥇", "🥈", "🥉")


def format_rank_notice(text: str) -> str:
    """Đảm bảo thông báo xếp hạng dễ đọc dù AI viết dồn: mỗi huy chương một dòng,
    một dòng trống trước và sau khối top 3."""
    for m in _MEDALS:
        text = re.sub(rf"\s*[·•|,;-]?\s*{m}", f"\n{m}", text)
    lines = [ln.strip() for ln in text.strip().splitlines()]
    out: list[str] = []
    for i, ln in enumerate(lines):
        medal = ln.startswith(_MEDALS)
        prev = out[-1] if out else ""
        if ln and out and prev and (medal != prev.startswith(_MEDALS)):
            out.append("")                      # tách khối top 3 với phần trước/sau
        if ln or (out and out[-1]):
            out.append(ln)
    return "\n".join(out).strip()


# ── Cảnh báo nhân sự ────────────────────────────────────────────────────
HR_DEFAULTS = {"low": 70.0, "streak": 3, "drop": 10.0, "absent": 3, "ratio": 50}
HR_QUIT_DAYS = 7     # không phát sinh đơn từ 7 ngày trở lên: coi như đã nghỉ việc, không hiển thị
# Thi đua và Năng Suất Nhân viên (xếp hạng & gửi thông báo): không có đơn gán QUÁ 5 ngày (tính tới ngày cuối của kỳ đang xem,
# theo sheet năng suất) thì coi như nghỉ việc / không làm, tự loại khỏi bảng xếp hạng.
RANK_INACTIVE_DAYS = 5
# Xếp hạng %GTC: chỉ xếp người có số đơn gán từ 50% số đơn gán của người đứng giữa (trung vị) trở lên.
RANK_MIN_GAN_PCT = 50


def inactive_staff(daily: pd.DataFrame, ref=None) -> dict[str, str]:
    """Mã NV -> tên của người không có đơn gán quá RANK_INACTIVE_DAYS ngày tính tới ngày `ref`
    (daily lấy từ hr_daily). `ref` phải là NGÀY CUỐI CỦA KỲ ĐANG XEM: người nghỉ cuối tháng 10 vẫn được
    tính trong bảng tháng 10, chỉ bị loại khỏi các kỳ sau đó. Bỏ trống = ngày mới nhất của dữ liệu."""
    if daily is None or daily.empty:
        return {}
    if ref is not None:
        daily = daily[daily["Ngày"] <= pd.to_datetime(ref)]
        if daily.empty:
            return {}
    ref = daily["Ngày"].max()
    last = daily[daily["Gán"] > 0].groupby("MaNV")["Ngày"].max()
    names = daily.groupby("MaNV")["Nhân viên"].last()
    off = [ma for ma in names.index
           if ma not in last.index or (ref - last[ma]).days >= RANK_INACTIVE_DAYS]
    return {ma: names[ma] for ma in off}


def inactive_note(removed: list[str]) -> None:
    if removed:
        with st.expander(f"Đã tự loại {len(removed)} nhân viên nghỉ việc (từ {RANK_INACTIVE_DAYS} ngày liên tục "
                         "không phát sinh lương)"):
            st.markdown("\n".join(f"- {esc(n)}" for n in sorted(removed)))
HR_FLAG_COLORS = {"low": DANGER, "drop": ACCENT, "absent": "#6C757D", "gan": CAT[3]}


@st.cache_data(show_spinner=False)
def hr_daily(df: pd.DataFrame) -> pd.DataFrame:
    """Gom sheet Năng suất nhân viên về mỗi người một dòng mỗi ngày (MaNV, Nhân viên, Bưu cục, Ngày, Gán, GTC)."""
    cols = ["MaNV", "Nhân viên", "Bưu cục", "Ngày", "Gán", "GTC"]
    if df is None or df.empty or "Ngày" not in df.columns or "Bưu Cục" not in df.columns:
        return pd.DataFrame(columns=cols)
    c_nv = pick_col(df, [["nhan vien"]])
    c_gan = pick_col(df, [["gan giao"], ["so don gan"], ["gan"]])
    c_gtc = pick_col(df, [["giao tinh luong"], ["don gtc"], ["giao thanh cong"], ["gtc"]], exclude=["%"])
    if not (c_nv and c_gan and c_gtc):
        return pd.DataFrame(columns=cols)
    d = df[df["Ngày"].notna() & df[c_nv].notna()].copy()
    d = d[~d[c_nv].map(is_total_row)]
    d["Tên"] = d[c_nv].astype(str).str.strip()
    d = d[(d["Tên"] != "") & (d["Tên"] != "nan")]
    if d.empty:
        return pd.DataFrame(columns=cols)
    d["MaNV"] = d["Tên"].map(staff_id)
    d["Gán"] = pd.to_numeric(_as_series(d[c_gan]), errors="coerce").fillna(0)
    d["GTC"] = pd.to_numeric(_as_series(d[c_gtc]), errors="coerce").fillna(0)
    d = d.sort_values("Ngày")
    out = d.groupby(["MaNV", "Ngày"], as_index=False).agg(
        Gán=("Gán", "sum"), GTC=("GTC", "sum"), **{"Bưu cục": ("Bưu Cục", "last")})
    # Tên hiển thị: giữ bản ghi dài nhất (thường đầy đủ nhất) của mỗi mã
    names = d.assign(_l=d["Tên"].str.len()).sort_values("_l").groupby("MaNV")["Tên"].last()
    out["Nhân viên"] = out["MaNV"].map(names).map(staff_label)
    return out[cols]


@st.cache_data(show_spinner=False)
def hr_warnings(daily: pd.DataFrame, ref: pd.Timestamp, low: float = 70.0, streak: int = 3,
                drop: float = 10.0, absent: int = 3, ratio: float = 50) -> pd.DataFrame:
    """Dò 4 loại cảnh báo nhân sự trên dữ liệu theo ngày (từ hr_daily), tính tới ngày `ref`:
      low    — %GTC dưới `low`% trong `streak` ngày làm việc liền gần nhất
      drop   — %GTC 7 ngày gần nhất giảm từ `drop` điểm so với 7 ngày trước đó (mỗi bên ≥ 30 đơn gán)
      absent — đã `absent` ngày trở lên không có đơn (nhưng chưa tới HR_QUIT_DAYS)
    Người không có đơn từ HR_QUIT_DAYS ngày trở lên coi như đã nghỉ việc và bị bỏ qua.
      gan    — đơn gán bình quân/ngày trong 7 ngày dưới `ratio`% trung vị của bưu cục (làm ≥ 2 ngày)
    Mỗi nhân viên một dòng, chỉ giữ người có ít nhất một cảnh báo."""
    cols = ["Mức", "Nhân viên", "Bưu cục", "Cảnh báo", "%GTC 7 ngày", "%GTC 7 ngày trước",
            "Gán TB/ngày", "Ngày làm cuối", "_tags", "_flags", "_score", "_ma"]
    if daily is None or daily.empty:
        return pd.DataFrame(columns=cols)
    ref = pd.Timestamp(ref).normalize()
    d = daily[(daily["Ngày"] <= ref) & (daily["Ngày"] >= ref - pd.Timedelta(days=29))]
    d = d[d["Gán"] > 0]
    if d.empty:
        return pd.DataFrame(columns=cols)
    r_a, p_a, p_b = ref - pd.Timedelta(days=6), ref - pd.Timedelta(days=13), ref - pd.Timedelta(days=7)

    def pct(x):
        g = float(x["Gán"].sum())
        return float(x["GTC"].sum()) / g * 100 if g > 0 else None

    recent_all = d[d["Ngày"] >= r_a]
    per_staff = recent_all.groupby("MaNV").agg(n=("Ngày", "nunique"), gan=("Gán", "sum"),
                                              bc=("Bưu cục", "last"))
    per_staff = per_staff[per_staff["n"] >= 2]
    per_staff["avg"] = per_staff["gan"] / per_staff["n"]
    med_bc = per_staff.groupby("bc")["avg"].median()

    rows = []
    for ma, x in d.groupby("MaNV"):
        x = x.sort_values("Ngày")
        last = x["Ngày"].iloc[-1]
        bc = x["Bưu cục"].iloc[-1]
        rec, prev = x[x["Ngày"] >= r_a], x[(x["Ngày"] >= p_a) & (x["Ngày"] <= p_b)]
        p_rec, p_prev = pct(rec), pct(prev)
        avg_gan = float(rec["Gán"].sum()) / rec["Ngày"].nunique() if not rec.empty else None
        flags, tags, desc, score = [], [], [], 0.0

        days_off = (ref - last).days
        if days_off >= HR_QUIT_DAYS:
            continue
        if days_off >= absent:
            flags.append("absent")
            tags.append(f"Vắng {days_off} ngày")
            desc.append(f"{days_off} ngày không có đơn (làm cuối {last:%d/%m})")
            score += 2 if days_off >= 5 else 1
        else:
            day_pct = (x["GTC"] / x["Gán"] * 100).iloc[::-1]
            run = 0
            for v in day_pct:
                if v < low:
                    run += 1
                else:
                    break
            if run >= streak:
                flags.append("low")
                tags.append(f"%GTC < {low:g}% · {run} ngày")
                desc.append(f"%GTC dưới {low:g}% {run} ngày làm liền gần nhất")
                score += 2 if run >= max(5, streak + 2) else 1
        if (p_rec is not None and p_prev is not None and rec["Gán"].sum() >= 30
                and prev["Gán"].sum() >= 30 and p_prev - p_rec >= drop):
            flags.append("drop")
            tags.append(f"Giảm {p_prev - p_rec:.1f}%")
            desc.append(f"%GTC giảm {p_prev - p_rec:.1f}% ({p_prev:.1f}% → {p_rec:.1f}%)")
            score += 2 if p_prev - p_rec >= 2 * drop else 1
        med = med_bc.get(bc)
        if ma in per_staff.index and med and avg_gan is not None and avg_gan < med * ratio / 100:
            flags.append("gan")
            tags.append(f"Gán thấp {avg_gan / med * 100:.0f}%")
            desc.append(f"gán TB {fmt_int(avg_gan)} đơn/ngày, bằng {avg_gan / med * 100:.0f}% "
                        f"trung vị bưu cục ({fmt_int(med)})")
            score += 1
        if not flags:
            continue
        score += len(flags) - 1
        rows.append({
            "Mức": "Cao" if score >= 2 else "Trung bình",
            "Nhân viên": x["Nhân viên"].iloc[-1], "Bưu cục": bc,
            "Cảnh báo": (lambda s: s[:1].upper() + s[1:])("; ".join(desc)),
            "%GTC 7 ngày": p_rec, "%GTC 7 ngày trước": p_prev,
            "Gán TB/ngày": avg_gan, "Ngày làm cuối": last,
            "_tags": "|".join(tags), "_flags": "|".join(flags), "_score": score, "_ma": ma,
        })
    if not rows:
        return pd.DataFrame(columns=cols)
    out = pd.DataFrame(rows, columns=cols)
    out["_p"] = out["%GTC 7 ngày"].fillna(999)
    out = out.sort_values(["_score", "_p"], ascending=[False, True]).drop(columns="_p")
    return out.reset_index(drop=True)


@img_cache
def render_hr_image(rows: pd.DataFrame, title: str, subtitle: str, footer: str, legend: str) -> bytes:
    """Vẽ danh sách cảnh báo nhân sự thành ảnh PNG.
    `rows` gồm: Mức, Nhân viên, Bưu cục, %GTC 7 ngày, _tags (chữ ngắn), _flags (mã loại) — nối bằng '|'."""
    S = 2
    W, PAD = 1400 * S, 40 * S
    HEAD_H, TH_H, FOOT_H = 170 * S, 62 * S, 104 * S
    x_no, x_name, x_tags = PAD + 22 * S, PAD + 64 * S, 590 * S
    tags_max, r_pct = 1040 * S, 1195 * S
    pill_h, pill_gap = 38 * S, 10 * S

    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    f_tag = _font(True, 19 * S)

    def layout(tags):
        """Xếp các thẻ cảnh báo thành nhiều dòng nếu không vừa một dòng."""
        lines, cur, w = [], [], 0
        for t in tags:
            tw = probe.textlength(t, font=f_tag) + 28 * S
            if cur and x_tags + w + tw > tags_max:
                lines.append(cur)
                cur, w = [], 0
            cur.append((t, tw))
            w += tw + pill_gap
        if cur:
            lines.append(cur)
        return lines

    plans = [layout(str(r[4]).split("|")) for r in rows.itertuples(index=False)]
    heights = [max(80 * S, len(p) * (pill_h + 8 * S) + 26 * S) for p in plans]
    H = HEAD_H + 24 * S + TH_H + sum(heights) + FOOT_H

    c_primary, c_text, c_muted, c_line = _rgb(PRIMARY), _rgb(TEXT), _rgb(MUTED), _rgb(LINE)
    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    f_th, f_td, f_tdb = _font(True, 22 * S), _font(False, 24 * S), _font(True, 25 * S)
    f_small = _font(False, 20 * S)
    _draw_header(img, d, W, title, subtitle, S, HEAD_H)

    y = HEAD_H + 24 * S
    d.rectangle([PAD, y, W - PAD, y + TH_H], fill=(232, 243, 250))
    mid = y + TH_H // 2
    d.text((x_no, mid), "#", font=f_th, fill=c_primary, anchor="mm")
    d.text((x_name, mid), "NHÂN VIÊN · BƯU CỤC", font=f_th, fill=c_primary, anchor="lm")
    d.text((x_tags, mid), "CẢNH BÁO", font=f_th, fill=c_primary, anchor="lm")
    d.text((r_pct, mid), "%GTC 7 NGÀY", font=f_th, fill=c_primary, anchor="rm")
    d.text((W - PAD - 14 * S, mid), "MỨC", font=f_th, fill=c_primary, anchor="rm")
    y += TH_H

    for i, (r, plan, rh) in enumerate(zip(rows.itertuples(index=False), plans, heights)):
        high = r[0] == "Cao"
        d.rectangle([PAD, y, W - PAD, y + rh], fill=(253, 240, 240) if high else
                    ((247, 250, 252) if i % 2 else (255, 255, 255)))
        d.line([PAD, y + rh, W - PAD, y + rh], fill=c_line, width=S)
        cy = y + rh // 2
        d.text((x_no, cy), str(i + 1), font=f_td, fill=c_muted, anchor="mm")
        d.text((x_name, cy - 15 * S), _fit_text(d, str(r[1]), f_tdb, x_tags - x_name - 24 * S),
               font=f_tdb, fill=c_text, anchor="lm")
        d.text((x_name, cy + 17 * S), _fit_text(d, str(r[2]), f_small, x_tags - x_name - 24 * S),
               font=f_small, fill=c_muted, anchor="lm")
        ty = cy - (len(plan) * (pill_h + 8 * S) - 8 * S) // 2
        flags = str(r[5]).split("|")
        k = 0
        for line in plan:
            tx = x_tags
            for t, tw in line:
                col = _rgb(HR_FLAG_COLORS.get(flags[k], MUTED))
                d.rounded_rectangle([tx, ty, tx + tw, ty + pill_h], radius=pill_h // 2, fill=col)
                d.text((tx + tw / 2, ty + pill_h // 2), t, font=f_tag, fill=(255, 255, 255), anchor="mm")
                tx += tw + pill_gap
                k += 1
            ty += pill_h + 8 * S
        p7 = r[3]
        d.text((r_pct, cy), "—" if p7 is None or pd.isna(p7) else f"{float(p7):.2f}%", font=f_tdb,
               fill=c_text, anchor="rm")
        pw, ph = 110 * S, 38 * S
        px1 = W - PAD - 14 * S
        d.rounded_rectangle([px1 - pw, cy - ph // 2, px1, cy + ph // 2], radius=ph // 2,
                            fill=_rgb(DANGER) if high else (255, 236, 204))
        d.text((px1 - pw // 2, cy), "CAO" if high else "TB", font=_font(True, 21 * S),
               fill=(255, 255, 255) if high else (156, 92, 0), anchor="mm")
        y += rh

    d.text((PAD, y + 30 * S), _fit_text(d, legend, f_small, W - 2 * PAD), font=f_small, fill=c_muted,
           anchor="lm")
    d.text((PAD, y + 66 * S), _fit_text(d, footer, f_small, W - 2 * PAD), font=f_small, fill=c_muted,
           anchor="lm")
    d.rectangle([PAD, y + FOOT_H - 4 * S, W - PAD, y + FOOT_H - 1 * S], fill=c_primary)
    return _png_bytes(img)


HR_FLAG_NAMES = {"low": "%GTC thấp liên tiếp", "drop": "%GTC giảm mạnh", "absent": "Vắng / không có đơn",
                 "gan": "Gán thấp"}


def hr_notice_data(hr: pd.DataFrame) -> tuple[str, str]:
    """Gom danh sách cảnh báo cho AI viết gọn: (người mức Cao kèm thẻ ngắn, nhóm còn lại theo loại cảnh báo).
    Tên bỏ mã nhân viên cho tin nhắn ngắn (ảnh đính kèm vẫn có mã)."""
    def ten(x):
        return re.sub(r"^\d+\s*·\s*", "", str(x))
    cao = hr[hr["Mức"] == "Cao"]
    def p7(r):
        v = r["%GTC 7 ngày"]
        return f" · %GTC 7 ngày {v:.1f}%" if v is not None and pd.notna(v) else ""
    cao_txt = "\n".join(f"  - {ten(r['Nhân viên'])} — {r['Bưu cục']}: {str(r['_tags']).replace('|', ' · ')}{p7(r)}"
                        for _, r in cao.iterrows()) or "  (không có)"
    con = hr[hr["Mức"] != "Cao"]
    nhom: dict[str, list[str]] = {}
    for _, r in con.iterrows():
        nhom.setdefault(str(r["_flags"]).split("|")[0], []).append(ten(r["Nhân viên"]))
    nhom_txt = "\n".join(f"  - {HR_FLAG_NAMES.get(k, k)} ({len(v)}): {', '.join(v)}"
                         for k, v in nhom.items()) or "  (không có)"
    return cao_txt, nhom_txt


def hr_notice_prompt(thoi_gian: str, ngay_du_lieu: str, pham_vi: str, nguong: str, cao_txt: str,
                     nhom_txt: str, n_total: int, n_cao: int, han_bao_cao: str) -> str:
    return f"""Bạn là Quản lý khu vực của GHN, giao việc cho nhân viên xử lý (NVXL) của bưu cục về các nhân viên
giao hàng đang có cảnh báo. Giọng rõ ràng, dứt khoát.

SỐ LIỆU THẬT (chỉ dùng đúng những số này):
- Dữ liệu năng suất đến ngày {ngay_du_lieu}; so sánh 7 ngày gần nhất ({thoi_gian}) với 7 ngày trước đó.
- Phạm vi: {pham_vi}. Ngưỡng cảnh báo: {nguong}.
- {n_total} nhân viên cần chú ý, {n_cao} người mức Cao.
- Mức Cao (tên — bưu cục — vấn đề):
{cao_txt}
- Mức Trung bình, gom theo loại cảnh báo:
{nhom_txt}

YÊU CẦU — CHỈ GHI VIỆC NVXL PHẢI LÀM VÀ HẠN BÁO CÁO:
- VĂN BẢN THUẦN (không markdown, không dấu * hay #), tối đa 2 emoji, dưới 900 ký tự.
- KHÔNG liệt kê lại danh sách cảnh báo, KHÔNG nhận xét, KHÔNG giải thích, KHÔNG câu chào hay động viên.
- TUYỆT ĐỐI không dùng từ "kỳ". Không bịa nguyên nhân, số liệu hay hình thức kỷ luật. Giữ nguyên tên như trên.
- Bố cục đúng như sau:
  Dòng 1: "⚠️ Việc NVXL cần làm — cảnh báo nhân sự đến {ngay_du_lieu}:"
  Sau đó mỗi việc một dòng, đánh số 1, 2, 3…, ưu tiên người mức Cao trước, tổng 3–7 dòng.
  Mỗi dòng: VIỆC CẦN LÀM — VỚI AI (tên, gom người cùng loại vào một dòng) — LÀM XONG TRƯỚC KHI NÀO.
  Chỉ ghi việc cho các loại cảnh báo đang có. Gợi ý việc theo loại:
    %GTC thấp liên tiếp: trao đổi 1:1 trong hôm nay, xem lý do đơn thất bại; kèm tuyến với bạn %GTC tốt.
    %GTC giảm mạnh: hỏi thay đổi tuyến/loại đơn/xe/sức khỏe; điều chỉnh tuyến nếu cần, theo dõi hằng ngày.
    Vắng / không có đơn: gọi hỏi thăm trong hôm nay, xác nhận ngày đi làm lại, sắp người hỗ trợ tuyến.
    Gán thấp: xem lại cách phân đơn, tăng dần đơn gán và theo dõi %GTC.
  Dòng cuối: "Hạn báo cáo lại: {han_bao_cao} — gửi kết quả trao đổi và cam kết của từng bạn."
- Chỉ trả về nội dung tin nhắn."""


# ── Chi tiết một nhân viên + hướng dẫn trao đổi 1:1 ─────────────────────
def hr_staff_chart(daily: pd.DataFrame, ma: str, ref: pd.Timestamp, low: float, days: int = 30):
    """Biểu đồ 30 ngày của một nhân viên, ba hàng chung trục ngày: %GTC (có ngưỡng cảnh báo), lương ngày
    (sheet Lương) và cột đơn gán / đơn GTC. Chỉ vẽ những ngày có đơn hoặc có lương: ngày nghỉ không hiện."""
    ref = pd.Timestamp(ref).normalize()
    a = ref - pd.Timedelta(days=days - 1)
    d = daily[(daily["MaNV"] == ma) & (daily["Ngày"] >= a) & (daily["Ngày"] <= ref)]
    d = d.groupby("Ngày", as_index=False)[["Gán", "GTC"]].sum()
    d = d[(d["Gán"] > 0) | (d["GTC"] > 0)]
    luong = luong_ngay(ma, a, ref).dropna()
    luong = luong[luong != 0]
    d = (d.merge(luong.rename("Lương").rename_axis("Ngày").reset_index(), on="Ngày", how="outer")
          .sort_values("Ngày").reset_index(drop=True))
    if d.empty:     # cả 30 ngày không có đơn: trả khung rỗng, nơi gọi tự báo
        d = pd.DataFrame({"Ngày": [ref], "Gán": [0], "GTC": [0], "Lương": [np.nan]})
    d[["Gán", "GTC"]] = d[["Gán", "GTC"]].fillna(0)
    d["r"] = np.where(d["Gán"] > 0, d["GTC"] / d["Gán"].where(d["Gán"] > 0) * 100, np.nan)

    fig = make_subplots(rows=3, cols=1, shared_xaxes=True, row_heights=[0.36, 0.3, 0.34], vertical_spacing=0.06)
    x = d["Ngày"]
    # Hàng 1: %GTC + ngưỡng cảnh báo (trục phóng theo dữ liệu)
    fig.add_trace(go.Scatter(x=x, y=d["r"], name="% GTC", mode="lines+markers+text", line=dict(color=COL_MAIN, width=3),
                             marker=dict(size=7, line=dict(width=1.5, color="#FFF")),
                             text=key_labels(d["r"], pct_label, low, True), textposition="top center",
                             textfont=dict(color=COL_MAIN, **LABEL_FONT), cliponaxis=False,
                             hovertemplate="%{x|%d/%m}<br>%GTC %{y:.2f}%<extra></extra>"), row=1, col=1)
    fig.add_trace(go.Scatter(x=[x.iloc[0], x.iloc[-1]], y=[low, low], mode="lines", hoverinfo="skip",
                             name=f"Ngưỡng cảnh báo {low:g}%", line=KPI_LINE), row=1, col=1)
    rng = zoom_range(list(d["r"]) + [low], True)
    fig.update_yaxes(title_text="%GTC", ticksuffix="%", row=1, col=1, **({"range": rng} if rng else {}))
    # Hàng 2: lương ngày (sheet Lương)
    fig.add_trace(go.Scatter(x=x, y=d["Lương"], name="Lương ngày (đ)", mode="lines+markers+text",
                             line=dict(color=SUCCESS, width=3), connectgaps=True,
                             marker=dict(size=7, symbol="diamond", line=dict(width=1.5, color="#FFF")),
                             text=key_labels(d["Lương"], lambda v: f"{v / 1000:,.0f}k".replace(",", ".")),
                             textposition="top center",
                             textfont=dict(color=SUCCESS, **LABEL_FONT), cliponaxis=False,
                             hovertemplate="%{x|%d/%m}<br>Lương %{y:,.0f} đ<extra></extra>"), row=2, col=1)
    rng_l = zoom_range(list(d["Lương"]), False)
    fig.update_yaxes(title_text="Lương (nghìn đ)", row=2, col=1, **({"range": rng_l} if rng_l else {}))
    if rng_l:
        # vạch tròn số (bước 50k / 100k / 200k…) ghi kiểu "300k"
        buoc = next((b for b in (50_000, 100_000, 200_000, 500_000, 1_000_000) if (rng_l[1] - rng_l[0]) / b <= 4),
                    2_000_000)
        tv = [v for v in np.arange(np.ceil(rng_l[0] / buoc) * buoc, rng_l[1], buoc)]
        fig.update_yaxes(tickvals=tv, ticktext=[f"{v / 1000:,.0f}k".replace(",", ".") for v in tv], row=2, col=1)
    # Hàng 3: đơn gán / đơn GTC, trục từ 0
    nhieu = len(d) > 10
    for name, y, color in (("Đơn gán", d["Gán"], COL_VOL), ("Đơn GTC", d["GTC"], COL_GTC)):
        fig.add_trace(go.Bar(x=x, y=y, name=name, marker_color=color, marker_line_width=0,
                             text=point_labels(y, num_label), textposition="outside", cliponaxis=False,
                             textangle=-90 if nhieu else 0, textfont=dict(color=MUTED, **LABEL_FONT),
                             hovertemplate="%{x|%d/%m}<br>" + name + " %{y:,.0f}<extra></extra>"), row=3, col=1)
    bmax = float(np.nan_to_num(max(d["Gán"].max(), d["GTC"].max()))) or 1.0
    fig.update_yaxes(title_text="Số đơn", row=3, col=1, range=[0, bmax * 1.35])
    fig.update_layout(title=f"Đơn gán · GTC · %GTC · Lương — {days} ngày gần nhất", height=640,
                      barmode="group", bargap=0.25)
    return fig, d


HR_1ON1 = {
    "low": {
        "ten": "%GTC thấp nhiều ngày liền",
        "hoi": ["Mấy ngày gần đây đơn không giao được chủ yếu vì lý do gì: khách không nghe máy, hẹn lại, "
                "sai địa chỉ, hay không kịp giờ?",
                "Tuyến hoặc khu vực em chạy có gì thay đổi không (đơn xa hơn, đường khó, khách mới)?",
                "Em thường gọi khách trước khi đi giao không, gọi vào lúc nào?",
                "Em có đang gặp khó khăn về xe, điện thoại, sức khỏe hay việc riêng không?"],
        "lam": ["Cùng mở danh sách đơn thất bại mấy ngày gần nhất, xem lý do lặp lại nhiều nhất.",
                "Kèm tuyến 1–2 buổi cùng một bạn %GTC tốt ở khu vực gần.",
                "Thống nhất gọi xác nhận khách trước giờ giao, sắp lộ trình theo khung giờ khách hẹn."],
    },
    "drop": {
        "ten": "%GTC giảm mạnh so với tuần trước",
        "hoi": ["Từ khoảng ngày %GTC bắt đầu giảm (xem biểu đồ), công việc của em có gì khác không?",
                "Em có được chuyển tuyến, nhận thêm loại đơn mới (TikTok, hàng cồng kềnh…) không?",
                "Tuần trước em làm tốt hơn, theo em điều gì đã giúp em làm tốt lúc đó?"],
        "lam": ["Chỉ ra đúng ngày bắt đầu giảm trên biểu đồ để cùng tìm nguyên nhân cụ thể.",
                "Nếu do tuyến hoặc loại đơn khó: xem lại cách chia tuyến, chia đơn.",
                "Theo dõi %GTC hằng ngày trong 1 tuần tới, phản hồi sớm khi có cải thiện."],
    },
    "absent": {
        "ten": "Vắng / không có đơn mấy ngày gần đây",
        "hoi": ["Hỏi thăm trước: sức khỏe, gia đình em dạo này thế nào?",
                "Em có gặp khó khăn gì khiến mấy hôm nay chưa đi làm được không?",
                "Em dự kiến ngày nào quay lại làm? Bưu cục có thể hỗ trợ gì cho em?"],
        "lam": ["Liên hệ riêng (gọi điện hoặc gặp), không hỏi trong nhóm chung.",
                "Thống nhất ngày quay lại; nếu bạn có ý định nghỉ thì ghi nhận lý do và báo bộ phận nhân sự.",
                "Sắp xếp người hỗ trợ tuyến trong thời gian bạn vắng để khách không bị ảnh hưởng."],
    },
    "gan": {
        "ten": "Sản lượng gán thấp hơn nhiều so với bưu cục",
        "hoi": ["Em đang nhận ít đơn vì chủ động xin giảm, vì tuyến ít đơn, hay vì cách phân đơn?",
                "Em nghĩ mỗi ngày em có thể nhận thêm khoảng bao nhiêu đơn mà vẫn giao tốt?",
                "Có điều gì (xe, thời gian, sức khỏe) đang làm em khó nhận thêm đơn không?"],
        "lam": ["Xem lại cách phân đơn cho tuyến của bạn so với các bạn cùng bưu cục.",
                "Tăng dần đơn gán (khoảng 10–15% mỗi ngày), theo dõi để %GTC không bị giảm theo.",
                "Nếu vướng xe / sức khỏe / thời gian: ghi nhận và tìm cách hỗ trợ trước khi tăng đơn."],
    },
}


def hr_1on1_guide(r, low: float) -> str:
    """Hướng dẫn NVXL trao đổi 1:1 với một nhân viên, soạn theo đúng các cảnh báo của người đó."""
    flags = [f for f in str(r["_flags"]).split("|") if f in HR_1ON1]
    p7, p_prev = r["%GTC 7 ngày"], r["%GTC 7 ngày trước"]
    so_lieu = [f"Cảnh báo: {r['Cảnh báo']}"]
    if p7 is not None and pd.notna(p7):
        so_lieu.append(f"%GTC 7 ngày gần nhất: {p7:.2f}%"
                       + (f" (7 ngày trước: {p_prev:.2f}%)" if p_prev is not None and pd.notna(p_prev) else ""))
    if r["Gán TB/ngày"] is not None and pd.notna(r["Gán TB/ngày"]):
        so_lieu.append(f"Đơn gán bình quân: {fmt_int(r['Gán TB/ngày'])} đơn/ngày")
    so_lieu.append(f"Ngày làm gần nhất: {pd.Timestamp(r['Ngày làm cuối']):%d/%m/%Y}")
    muc_tieu = ("Xác nhận ngày quay lại làm và giữ liên lạc mỗi ngày cho tới khi đi làm lại."
                if flags == ["absent"] else
                f"%GTC từ {low:g}% trở lên trong 3 ngày làm tới, hướng tới 80%.")
    out = [f"#### Trao đổi 1:1 với {r['Nhân viên']} — mức {r['Mức']}",
           "**1. Chuẩn bị (5 phút)**",
           "- Xem biểu đồ ở trên, ghi lại vài con số chính để nói cho cụ thể:",
           *[f"  - {s}" for s in so_lieu],
           "- Chọn chỗ riêng, 15–20 phút, đầu hoặc cuối ca. Không trao đổi trước mặt đồng nghiệp.",
           "**2. Mở đầu**",
           "- Hỏi thăm, ghi nhận một điểm em làm tốt (chuyên cần, thái độ với khách, ngày %GTC cao…).",
           "- Nói rõ mục đích: cùng tìm cách để em làm tốt hơn, không phải để khiển trách.",
           "**3. Cùng nhìn số liệu**",
           "- Đưa số liệu thật, hỏi em nghĩ gì về các con số này trước khi nói nhận xét của mình."]
    if flags:
        out.append("**4. Tìm nguyên nhân — câu hỏi gợi ý**")
        for f in flags:
            out.append(f"- _{HR_1ON1[f]['ten']}:_")
            out += [f"  - {q}" for q in HR_1ON1[f]["hoi"]]
        out.append("**5. Thống nhất việc cần làm và hỗ trợ**")
        for f in flags:
            out += [f"- {x}" for x in HR_1ON1[f]["lam"]]
    out += ["**6. Chốt cam kết và hẹn theo dõi**",
            f"- Mục tiêu: {muc_tieu}",
            "- Chốt 1–2 việc cụ thể em sẽ làm, việc bưu cục sẽ hỗ trợ, và hẹn ngày xem lại (sau 3–5 ngày).",
            "- Ghi lại: nguyên nhân em nêu, cam kết hai bên, ngày hẹn.",
            "**Lưu ý:** lắng nghe nhiều hơn nói; hỏi câu mở; không so sánh với người khác trước mặt em; "
            "không kết luận hay nhắc kỷ luật khi chưa nghe em nói hết."]
    # Dòng trống trước mỗi tiêu đề in đậm để Markdown không dính tiêu đề vào gạch đầu dòng phía trên
    return "\n".join(("\n" + s) if s.startswith("**") else s for s in out)


def hr_1on1_prompt(r, low: float, ngay_txt: str) -> str:
    return f"""Bạn là chuyên gia quản lý nhân sự vận hành giao hàng của GHN. Soạn KỊCH BẢN TRAO ĐỔI 1:1 để nhân viên xử lý
(NVXL — người quản lý trực tiếp) nói chuyện riêng với một nhân viên giao hàng đang bị cảnh báo.

SỐ LIỆU THẬT (chỉ dùng đúng những số này):
- Nhân viên: {r['Nhân viên']} — bưu cục {r['Bưu cục']} — mức cảnh báo {r['Mức']}.
- Cảnh báo: {r['Cảnh báo']}.
- Ngưỡng %GTC cảnh báo {low:g}%, mục tiêu thưởng 80%.
- Số liệu theo ngày gần nhất (ngày: gán / GTC / %GTC):
{ngay_txt}

YÊU CẦU:
- Tiếng Việt, VĂN BẢN THUẦN (không markdown, không dấu * hay #), tối đa 1.500 ký tự, xưng "anh/chị" – "em".
- Gồm: câu mở đầu thân thiện có ghi nhận điểm tốt (nếu số liệu có ngày tốt thì nêu đúng ngày đó);
  cách nêu số liệu nhẹ nhàng; 4–5 câu hỏi mở đúng với các cảnh báo trên; 2–3 hành động cụ thể hai bên
  cùng thống nhất; câu chốt cam kết và hẹn ngày xem lại.
- Không quy kết, không đe dọa kỷ luật, không bịa nguyên nhân hay số liệu.
- Chỉ trả về kịch bản, không giải thích thêm."""


def one_on_one_panel(p: str, ident: str, guide: str, prompt_fn, filename: str) -> None:
    """Khung hướng dẫn 1:1 dùng chung: hiện hướng dẫn, nút AI soạn kịch bản riêng, nút tải .txt.
    `p` là tiền tố khóa ('hr', 'bc'); `ident` là mã đối tượng đang xem (nhân viên / bưu cục);
    `prompt_fn()` chỉ được gọi khi bấm nút AI."""
    k_txt = f"{p}_1on1_txt"
    with st.container(border=True):
        st.markdown(guide)
    kb = st.session_state.get(k_txt)
    kb = kb if kb and kb[0] == ident else None
    g1, g2 = st.columns(2, vertical_alignment="bottom")
    with g1:
        viet = st.button("AI SOẠN KỊCH BẢN 1:1 RIÊNG", key=f"btn_ai_{p}_1on1", width="stretch")
    with g2:
        txt = (guide.replace("#### ", "").replace("**", "").replace("_", "")
               + (f"\n\nKỊCH BẢN AI SOẠN:\n{kb[1]}" if kb else ""))
        st.download_button("TẢI HƯỚNG DẪN 1:1 (.TXT)", txt.encode("utf-8"), filename, "text/plain",
                           key=f"dl_{p}_1on1", width="stretch", on_click="ignore")
    if viet:
        with st.spinner("AI đang soạn kịch bản..."):
            ok_ai, ai_text = ask_ai_checked(prompt_fn())
        if ok_ai:
            st.session_state[k_txt] = (ident, clean_tele_text(ai_text))
            st.rerun()
        else:
            st.error(ai_text)
    if kb:
        st.markdown("**Kịch bản AI soạn** (đọc lại, chỉnh cho hợp trước khi dùng)")
        st.text_area("Kịch bản 1:1", kb[1], height=300, label_visibility="collapsed",
                     key=f"ta_{p}_1on1_" + hashlib.sha1(kb[1].encode()).hexdigest()[:10])


# ── Cảnh báo bưu cục %GTC thấp liên tục ─────────────────────────────────
def bc_daily(df: pd.DataFrame) -> pd.DataFrame:
    """Mỗi bưu cục một dòng mỗi ngày (bỏ dòng tổng): Bưu Cục, Ngày, Giá Trị (%, bình quân theo sản lượng), Trọng Số."""
    if df is None or df.empty:
        return pd.DataFrame(columns=["Bưu Cục", "Ngày", "Giá Trị", "Trọng Số"])
    d = df[~df["Bưu Cục"].map(is_total_row)].dropna(subset=["Giá Trị"])
    d = d.assign(_p=d["Giá Trị"] * d["Trọng Số"])
    g = d.groupby(["Bưu Cục", "Ngày"], as_index=False).agg(_p=("_p", "sum"), w=("Trọng Số", "sum"),
                                                            v=("Giá Trị", "mean"))
    g["Giá Trị"] = np.where(g["w"] > 0, g["_p"] / g["w"].where(g["w"] > 0), g["v"])
    return g.rename(columns={"w": "Trọng Số"})[["Bưu Cục", "Ngày", "Giá Trị", "Trọng Số"]]


def bc_warnings(gtc_day: pd.DataFrame, gan_day: pd.DataFrame, targets: dict, min_days: int = 3) -> pd.DataFrame:
    """Bưu cục có %GTC dưới mốc KPI liên tục từ `min_days` ngày có số liệu gần nhất trở lên.
    `targets`: {tên bưu cục: mốc %GTC}. Mức Cao khi kéo dài từ min_days+2 ngày hoặc ngày cuối thấp hơn mốc ≥ 10 điểm."""
    cols = ["Mức", "Bưu cục", "Số ngày liên tiếp dưới KPI", "%GTC ngày cuối", "%GTC 7 ngày",
            "%GTC 7 ngày trước", "KPI", "% Gán 7 ngày", "Sản lượng 7 ngày", "Ngày dữ liệu cuối",
            "_tu_ngay", "_score"]
    if gtc_day is None or gtc_day.empty:
        return pd.DataFrame(columns=cols)

    def wv(x):
        w = float(x["Trọng Số"].sum())
        return float((x["Giá Trị"] * x["Trọng Số"]).sum()) / w if w > 0 else None

    rows = []
    for bc, x in gtc_day.groupby("Bưu Cục"):
        x = x.sort_values("Ngày")
        tgt = float(targets.get(bc, 70.0))
        run, tu = 0, None
        for _, r in x.iloc[::-1].iterrows():
            if r["Giá Trị"] < tgt:
                run, tu = run + 1, r["Ngày"]
            else:
                break
        if run < min_days:
            continue
        last = x["Ngày"].iloc[-1]
        w7 = x[x["Ngày"] > last - pd.Timedelta(days=7)]
        wp = x[(x["Ngày"] <= last - pd.Timedelta(days=7)) & (x["Ngày"] > last - pd.Timedelta(days=14))]
        gn = gan_day[(gan_day["Bưu Cục"] == bc) & (gan_day["Ngày"] > last - pd.Timedelta(days=7))
                     & (gan_day["Ngày"] <= last)] if gan_day is not None and not gan_day.empty else gan_day
        p_last = float(x["Giá Trị"].iloc[-1])
        score = (2 if run >= min_days + 2 else 1) + (1 if tgt - p_last >= 10 else 0)
        rows.append({
            "Mức": "Cao" if score >= 2 else "Trung bình", "Bưu cục": bc,
            "Số ngày liên tiếp dưới KPI": run, "%GTC ngày cuối": p_last, "%GTC 7 ngày": wv(w7),
            "%GTC 7 ngày trước": wv(wp) if not wp.empty else None, "KPI": tgt,
            "% Gán 7 ngày": wv(gn) if gn is not None and not gn.empty else None,
            "Sản lượng 7 ngày": float(w7["Trọng Số"].sum()), "Ngày dữ liệu cuối": last,
            "_tu_ngay": tu, "_score": score,
        })
    if not rows:
        return pd.DataFrame(columns=cols)
    out = pd.DataFrame(rows, columns=cols)
    return out.sort_values(["_score", "Số ngày liên tiếp dưới KPI"], ascending=False).reset_index(drop=True)


def bc_1on1_guide(r, extra: dict) -> str:
    """Hướng dẫn Quản lý khu vực trao đổi 1:1 với NVXL (người phụ trách) của một bưu cục có %GTC thấp liên tục.
    `extra`: số liệu bổ sung đã tính sẵn (ca thấp nhất, TTS, nhân viên bị cảnh báo, biến động sản lượng)."""
    tgt = r["KPI"]
    so_lieu = [f"%GTC dưới KPI {tgt:g}% liên tục {r['Số ngày liên tiếp dưới KPI']} ngày "
               f"(từ {pd.Timestamp(r['_tu_ngay']):%d/%m} đến {pd.Timestamp(r['Ngày dữ liệu cuối']):%d/%m})",
               f"%GTC ngày cuối: {r['%GTC ngày cuối']:.2f}% — thấp hơn KPI {tgt - r['%GTC ngày cuối']:.2f}%"]
    if r["%GTC 7 ngày"] is not None and pd.notna(r["%GTC 7 ngày"]):
        so_lieu.append(f"%GTC 7 ngày: {r['%GTC 7 ngày']:.2f}%"
                       + (f" (7 ngày trước: {r['%GTC 7 ngày trước']:.2f}%)"
                          if r["%GTC 7 ngày trước"] is not None and pd.notna(r["%GTC 7 ngày trước"]) else ""))
    if r["% Gán 7 ngày"] is not None and pd.notna(r["% Gán 7 ngày"]):
        so_lieu.append(f"% gán đơn 7 ngày: {r['% Gán 7 ngày']:.2f}%")
    so_lieu += [v for v in (extra.get("vol"), extra.get("ca"), extra.get("tts"), extra.get("staff")) if v]
    hoi = ["Theo em, mấy ngày qua đơn không giao được chủ yếu vì lý do gì (khách hẹn lại, không liên lạc được, "
           "sai địa chỉ, không kịp giờ)? Em đã xem báo cáo lý do giao thất bại chưa?",
           "Hàng về bưu cục có trễ giờ không? Đơn được gán cho nhân viên lúc mấy giờ?"]
    gan = r["% Gán 7 ngày"]
    if gan is not None and pd.notna(gan) and gan < 95:
        hoi.append(f"% gán đơn chỉ {gan:.1f}%: còn đơn chưa gán hoặc gán trễ vì sao (thiếu người, hàng về muộn, "
                   "đơn sai tuyến)?")
    if extra.get("ca"):
        hoi.append("Ca có %GTC thấp nhất gặp vấn đề gì riêng (giờ hàng về, số người trong ca, loại hàng)?")
    if extra.get("staff"):
        hoi.append("Các bạn đang bị cảnh báo ở mục Cảnh báo nhân sự gặp khó khăn gì? Em đã trao đổi 1:1 với các bạn chưa?")
    if extra.get("vol_up"):
        hoi.append("Sản lượng tăng so với tuần trước: bưu cục có đủ người và đủ tuyến để giao hết không?")
    hoi.append("Em cần khu vực hỗ trợ gì nhất lúc này (người, xe, điều chỉnh tuyến, làm việc với kho)?")
    lam = ["Họp nhanh đầu ca 5–10 phút: nhắc mục tiêu %GTC trong ngày, chia tuyến, nhắc gọi khách trước khi giao.",
           "Gán đơn sớm ngay khi hàng về; xử lý dứt điểm đơn tồn, đơn hẹn lại từ hôm trước.",
           "Mỗi cuối ngày xem danh sách đơn thất bại theo lý do, giao lại ưu tiên trong sáng hôm sau.",
           "Kèm cặp riêng các nhân viên %GTC thấp; điều chỉnh tuyến nếu tuyến quá tải."]
    out = [f"#### Trao đổi 1:1 với NVXL bưu cục {r['Bưu cục']} — mức {r['Mức']}",
           "**1. Chuẩn bị (5–10 phút)**",
           "- Xem biểu đồ ở trên, ghi lại các con số chính:",
           *[f"  - {s}" for s in so_lieu],
           "- Hẹn riêng 20–30 phút (gặp trực tiếp hoặc gọi video), không trao đổi trong nhóm chung.",
           "**2. Mở đầu**",
           "- Ghi nhận nỗ lực của NVXL và bưu cục (ngày làm tốt, việc đã cải thiện).",
           "- Nói rõ mục đích: cùng tìm nguyên nhân và cách đưa %GTC về trên KPI, không phải để khiển trách.",
           "**3. Cùng nhìn số liệu**",
           "- Đưa số liệu thật, hỏi NVXL tự đánh giá trước: theo em vì sao bưu cục đang dưới KPI?",
           "**4. Tìm nguyên nhân — câu hỏi gợi ý**",
           *[f"- {q}" for q in hoi],
           "**5. Thống nhất việc cần làm và hỗ trợ**",
           *[f"- {x}" for x in lam],
           "**6. Chốt cam kết và hẹn theo dõi**",
           f"- Mục tiêu: %GTC từ {tgt:g}% trở lên trong 3 ngày tới; báo cáo nhanh kết quả mỗi cuối ngày.",
           "- Chốt 2–3 việc NVXL sẽ làm, việc khu vực sẽ hỗ trợ, và hẹn ngày xem lại (sau 3 ngày).",
           "- Ghi lại: nguyên nhân NVXL nêu, cam kết hai bên, ngày hẹn.",
           "**Lưu ý:** lắng nghe trước, hỏi câu mở; không so sánh bưu cục trước mặt người khác; "
           "tập trung vào việc cần làm, không quy lỗi cho cá nhân."]
    return "\n".join(("\n" + s) if s.startswith("**") else s for s in out)


def bc_1on1_prompt(r, extra: dict, ngay_txt: str) -> str:
    return f"""Bạn là Quản lý khu vực của GHN. Soạn KỊCH BẢN TRAO ĐỔI 1:1 để bạn nói chuyện riêng với NVXL
(người phụ trách) của một bưu cục đang có %GTC dưới KPI nhiều ngày liên tục.

SỐ LIỆU THẬT (chỉ dùng đúng những số này):
- Bưu cục {r['Bưu cục']} — mức cảnh báo {r['Mức']}. KPI %GTC {r['KPI']:g}%.
- %GTC dưới KPI liên tục {r['Số ngày liên tiếp dưới KPI']} ngày, ngày cuối {r['%GTC ngày cuối']:.2f}%.
- Số liệu bổ sung: {'; '.join(v for v in (extra.get('vol'), extra.get('ca'), extra.get('tts'), extra.get('staff')) if v) or 'không có'}.
- Theo ngày gần nhất (ngày: sản lượng / %GTC / % gán):
{ngay_txt}

YÊU CẦU:
- Tiếng Việt, VĂN BẢN THUẦN (không markdown, không dấu * hay #), tối đa 1.500 ký tự, xưng "anh/chị" – "em".
- Gồm: mở đầu ghi nhận nỗ lực; nêu số liệu ngắn gọn; 4–5 câu hỏi mở tìm nguyên nhân sát với số liệu
  (gán đơn, ca, nhân sự, sản lượng); 3 hành động cụ thể hai bên thống nhất; chốt mục tiêu và ngày hẹn xem lại.
- Không quy kết, không đe dọa kỷ luật, không bịa nguyên nhân hay số liệu. Chỉ trả về kịch bản."""


def notice_send_panel(p: str, ctx_sig: str, rewrite_label: str, bc: str, png_fn, filename: str) -> None:
    """Ô nội dung thông báo + chọn nơi gửi (Telegram và/hoặc nhiều nhóm GTalk) + nút gửi ảnh kèm thông báo.
    Dùng chung cho các mục có nút gửi; mọi khóa trạng thái bắt đầu bằng `p` (vd. 'rank', 'hr')."""
    if st.session_state.get(f"{p}_msg") and st.session_state.get(f"{p}_msg_ctx") != ctx_sig:
        st.warning("Bộ lọc hoặc số liệu đã đổi sau khi AI viết thông báo. "
                   f"Bấm '{rewrite_label}' để viết lại cho đúng.", icon="⚠️")
    msg_txt = st.text_area("Nội dung thông báo (đọc lại và sửa nếu cần trước khi gửi)",
                           key=f"{p}_msg", height=230)
    dai = len(clean_tele_text(msg_txt)) > TELE_CAPTION_MAX
    st.caption(f"{len(clean_tele_text(msg_txt))} ký tự · "
               + ("dài hơn 1.024 ký tự nên sẽ gửi ảnh trước, thông báo thành tin nhắn riêng."
                  if dai else "gửi kèm làm lời chú thích dưới ảnh."))
    if not _can_send():
        st.caption("Chỉ Quản lý khu vực gửi được thông báo lên Telegram / GTalk. "
                   "Bạn có thể chép nội dung ở trên để gửi.")
        return
    # ── Chọn nơi gửi: Telegram và/hoặc một hay nhiều nhóm GTalk ─────────
    kenh_co = [k for k, on in (("Telegram", _tele_enabled()), ("GTalk", _gtalk_enabled())) if on]
    if GTALK_CFG_ERR:
        st.error(GTALK_CFG_ERR)
    if not kenh_co:
        st.info("Chưa cấu hình nơi gửi. Cần TELEGRAM_TOKEN + TELEGRAM_CHAT_ID (Telegram) "
                "và/hoặc GTALK_OA_TOKEN + GTALK_CHANNELS (GTalk) trên máy chủ.")
    kenh = st.multiselect("Gửi qua", kenh_co, default=kenh_co, key=f"{p}_channels")
    nhom: list[str] = []
    if "GTalk" in kenh:
        # Gợi ý sẵn nhóm có tên khớp bưu cục đang lọc; đổi bưu cục thì gợi ý lại.
        k_groups, k_for = f"{p}_gt_groups", f"{p}_gt_for"
        if st.session_state.get(k_for) != bc:
            bk = norm(bc)
            st.session_state[k_groups] = [
                g for g in GTALK_CHANNELS if norm(g) and (norm(g) in bk or bk in norm(g))]
            st.session_state[k_for] = bc
        st.session_state[k_groups] = [g for g in st.session_state.get(k_groups, []) if g in GTALK_CHANNELS]
        nhom = st.multiselect("Nhóm GTalk nhận (chọn được nhiều nhóm)", list(GTALK_CHANNELS), key=k_groups)
        if not nhom:
            st.caption("Chưa chọn nhóm GTalk nào. Tên nhóm khớp bưu cục đang lọc sẽ được chọn sẵn.")
    dich = ([] if "Telegram" not in kenh else ["Telegram"]) + [f"GTalk · {g}" for g in nhom]
    if dich:
        st.caption(f"Sẽ gửi tới {len(dich)} nơi: " + "; ".join(dich))
    co_noi_nhan = ("Telegram" in kenh) or bool(nhom)
    if st.button("GỬI ẢNH + THÔNG BÁO", key=f"btn_send_{p}_all",
                 disabled=not (co_noi_nhan and msg_txt.strip()), width="stretch"):
        with st.spinner(f"Đang gửi tới {len(dich)} nơi..."):
            kq = send_rank_everywhere(png_fn(), msg_txt, filename, "Telegram" in kenh, nhom)
        n_ok = sum(1 for _, ok_, _ in kq if ok_)
        (st.success if n_ok == len(kq) else st.warning if n_ok else st.error)(
            f"Đã gửi thành công {n_ok}/{len(kq)} nơi.")
        for ten, ok_, msg_ in kq:
            st.markdown(f"{'✅' if ok_ else '❌'} **{ten}** — {msg_}")


# ═══════════════════════════════════════════════════════════════════════
# 7. ĐĂNG NHẬP & PHÂN QUYỀN
# ═══════════════════════════════════════════════════════════════════════
for _k, _v in {"auth": None, "ai_cache": {}, "chat": [], "kpi_manual": {}}.items():
    st.session_state.setdefault(_k, _v)

ACCOUNTS = {
    ADMIN_ID: {"role": "Giám Đốc.AM",
               "name": os.environ.get("ADMIN_NAME", "Phan Văn Chánh").strip(), "title": "Quản Lý khu vực"},
}
# Đăng nhập chỉ bằng ID (không có ô mật khẩu); tài khoản chung "USER" đã bỏ.

# ── Nhân viên xử lý (NVXL): chỉ xem dữ liệu bưu cục mình phụ trách ─────
ROLE_NVXL = "NVXL"
NVXL_STAFF = {   # ID: (Họ tên, Bưu cục — viết đúng như trên sheet)
    "3066050": ("Phạm Thị Hoa", "(QBI) Phong Nha"),
    "3110495": ("Đỗ Thị Thảo Vân", "(QBI) Đồng Hới"),
    "3185980": ("Trần Hữu Đức", "(QBI) Đồng Thuận"),
}


for _uid, (_ten, _bc) in NVXL_STAFF.items():
    ACCOUNTS[_uid] = {"role": ROLE_NVXL, "name": _ten, "bc": _bc}


def _app_version() -> str:
    """Mã commit đang chạy (7 ký tự) để biết máy chủ đã cập nhật bản mới chưa.
    Render tự đặt biến RENDER_GIT_COMMIT; chạy ở máy khác thì đọc từ thư mục .git."""
    sha = os.environ.get("RENDER_GIT_COMMIT", "").strip()
    if not sha:
        try:
            git = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".git")
            with open(os.path.join(git, "HEAD")) as fh:
                head = fh.read().strip()
            if head.startswith("ref: "):
                with open(os.path.join(git, head[5:])) as fh:
                    head = fh.read().strip()
            sha = head
        except OSError:
            sha = ""
    return sha[:7]


APP_VERSION = _app_version()


@lru_cache(maxsize=1)
def logo_uri() -> str:
    """Logo công ty dạng data-URI (nhúng thẳng vào HTML). Trả về '' nếu chưa có file."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "logo.png")
    try:
        with open(path, "rb") as fh:
            return "data:image/png;base64," + base64.b64encode(fh.read()).decode("ascii")
    except OSError:
        return ""


# ── Ghi nhớ đăng nhập (cookie ký HMAC) ──────────────────────────────────
# Phiên Streamlit mất khi tải lại trang, mất mạng trên điện thoại, hoặc máy chủ Render ngủ / khởi động lại
# → trước đây bị đá về màn đăng nhập. Nay lưu một mã đăng nhập đã ký vào cookie 7 ngày để tự vào lại.
# Đặt biến AUTH_SECRET mới trên Render là mọi mã cũ hết hiệu lực.
# Chưa đặt AUTH_SECRET thì khóa ký lấy từ các khóa bí mật đang có trên máy chủ (token Telegram, GTalk, AI):
# không suy ra được từ mã nguồn công khai như các hằng số ID mặc định.
AUTH_COOKIE = "ghn_auth"
AUTH_DAYS = 7
_AUTH_SECRET = (os.environ.get("AUTH_SECRET", "").strip()
                or hashlib.sha256("|".join(["ghn", ADMIN_ID, ADMIN_PASS, USER_PASS] + [
                    os.environ.get(k, "") for k in ("TELEGRAM_TOKEN", "GTALK_OA_TOKEN", "ANTHROPIC_API_KEY",
                                                    "GEMINI_API_KEY")]).encode()).hexdigest())


def _auth_sig(uid: str, exp: int) -> str:
    return hmac.new(_AUTH_SECRET.encode(), f"{uid}|{exp}".encode(), hashlib.sha256).hexdigest()[:32]


def make_auth_token(uid: str) -> str:
    exp = int(time.time()) + AUTH_DAYS * 86400
    return f"{uid}.{exp}.{_auth_sig(uid, exp)}"


def read_auth_token(tok: str | None) -> dict | None:
    """Mã hợp lệ (đúng chữ ký, chưa hết hạn, tài khoản còn tồn tại) → thông tin đăng nhập; sai → None."""
    try:
        uid, exp, sig = str(tok).split(".")
        exp = int(exp)
    except (ValueError, AttributeError):
        return None
    if exp < time.time() or not hmac.compare_digest(sig, _auth_sig(uid, exp)) or uid not in ACCOUNTS:
        return None
    return {"id": uid, "role": ACCOUNTS[uid]["role"]}


def _cookie_js(value: str, max_age: int) -> None:
    st.html(f"""<script>/*{time.time()}*/
    document.cookie = "{AUTH_COOKIE}={value}; max-age={max_age}; path=/; SameSite=Lax"
      + (location.protocol === "https:" ? "; Secure" : "");
    </script>""", unsafe_allow_javascript=True)


def login_screen():
    _, mid, _ = st.columns([1, 1.2, 1])
    with mid:
        if logo_uri():
            st.markdown(f'<div class="ghn-login-logo"><img src="{logo_uri()}" alt="GiaoHangNhanh"></div>',
                        unsafe_allow_html=True)
        st.markdown("""
        <div class="ghn-banner" style="text-align:center;">
            <h1>Trung Tâm Vận Hành - Kinh Doanh</h1>
            <p>GIAO HÀNG NHANH — Hệ thống báo cáo nội bộ</p>
        </div>""", unsafe_allow_html=True)

        with st.form("login_form"):
            user_id = st.text_input("Mã nhân viên (ID)", placeholder="Nhập mã nhân viên")
            remember = st.checkbox(f"Ghi nhớ đăng nhập trên máy này ({AUTH_DAYS} ngày)", value=True)
            submitted = st.form_submit_button("ĐĂNG NHẬP", width="stretch")
            if submitted:
                info = ACCOUNTS.get(user_id.strip().upper())
                if info:
                    st.session_state.auth = {"id": user_id.strip().upper(), "role": info["role"]}
                    if remember:
                        st.session_state["_set_auth_cookie"] = make_auth_token(user_id.strip().upper())
                    st.rerun()
                else:
                    st.error("ID không có quyền truy cập.")

        if not IN_APP:
            with st.expander("📱 Cài dashboard lên điện thoại"):
                st.markdown(APP_INSTALL_GUIDE)


if st.session_state.auth is None and not st.session_state.get("_logged_out"):
    st.session_state.auth = read_auth_token(st.context.cookies.get(AUTH_COOKIE))
if st.session_state.auth is None:
    if st.session_state.pop("_clear_auth_cookie", None):
        _cookie_js("", 0)
    login_screen()
    st.stop()
if st.session_state.get("_set_auth_cookie"):
    _cookie_js(st.session_state.pop("_set_auth_cookie"), AUTH_DAYS * 86400)
    st.session_state.pop("_logged_out", None)

AUTH = st.session_state.auth
IS_ADMIN = AUTH["role"] == "Giám Đốc.AM"
# Bưu cục được phép xem: None = tất cả; NVXL chỉ bưu cục của mình (lấy từ danh sách tài khoản,
# không tin vào dữ liệu phiên).
USER_BC = ACCOUNTS.get(AUTH["id"], {}).get("bc") if AUTH["role"] == ROLE_NVXL else None


# ═══════════════════════════════════════════════════════════════════════
# 8. NẠP TOÀN BỘ DỮ LIỆU
# ═══════════════════════════════════════════════════════════════════════
def _weight_by_volume(frame: pd.DataFrame, vol: pd.DataFrame) -> pd.DataFrame:
    """Gán Trọng Số của `frame` = Volume (Trọng Số của `vol`) cùng Ngày, cùng bưu cục."""
    if frame is None or frame.empty or vol is None or vol.empty:
        return frame
    # dòng tổng mỗi sheet ghi một kiểu ("Tổng số", "Grand Total") -> cùng một khóa
    key = lambda b: "__tong__" if is_total_row(b) else norm(b)   # noqa: E731
    w = vol.assign(_k=vol["Bưu Cục"].map(key)).groupby(["Ngày", "_k"])["Trọng Số"].sum()
    w = w[w > 0]
    if w.empty:
        return frame
    ww = pd.Series([w.get((n, key(b)), np.nan) for n, b in zip(frame["Ngày"], frame["Bưu Cục"])],
                   index=frame.index)
    if ww.notna().sum() == 0:
        return frame
    return frame.assign(**{"Trọng Số": ww.fillna(float(ww.mean()))})


@st.cache_resource
def _frames_store() -> dict:
    return {"ver": None, "frames": {}}


def _build_frames() -> dict:
    # Cột thật đã đối chiếu với sheet:
    #   File1_BuuCuc / File2_TTS: Ngày | Cấp Quản Lý | Bưu cục | Volume | % Gán | % GTC | % Chuyển trả | Leadtime
    #   File3_TheoCa            : thêm cột "Loại Hàng (Ca)"
    #   Tỷ lệ Trả hàng          : Ngày | Cấp Quản Lý | Bưu cục | % Vol | % Return
    M_GTC = metric_frame("gtc_tong", [["% gtc"], ["gtc"], ["giao thanh cong"]])
    M_GAN = metric_frame("gtc_tong", [["% gan"], ["gan"]])
    M_GAN_TTS = metric_frame("gtc_tts", [["% gan"], ["gan"]])
    M_LEAD = metric_frame("gtc_tong", [["leadtime"], ["lead time"]], is_pct=False)
    M_CA = metric_frame("sl_theo_ca", [["% gtc"], ["gtc"]], extra_dim=[["loai hang"], ["ca"]])
    M_TRA = metric_frame("tra_hang", [["% return"], ["return"], ["chuyen tra"], ["tra hang"], ["tra"]])
    # Sheet trả hàng chỉ có tỷ lệ, không có số đơn -> gộp nhiều ngày/bưu cục theo Volume cùng ngày, cùng bưu cục
    # của sheet GTC tổng (không lấy trung bình cộng các ngày). Dòng không khớp được dùng Volume trung bình.
    M_TRA = _weight_by_volume(M_TRA, M_GTC)
    # %Đã Thu/Chuyển trả = đơn đã thu ÷ "Đơn chuyển thành công", nên trọng số phải là cột đó
    # (không phải "Đơn chuyển trả"), nếu không gộp nhiều ngày sẽ lệch.
    M_GTB = metric_frame("gtb_thu_tien",
                         [["da thu chuyen tra"], ["da thu"], ["gtb"], ["thu tien"]],
                         weight_keys=[["chuyen thanh cong"]] + VOL_KEYS)
    M_TTS = metric_frame("gtc_tts", [["% gtc"], ["gtc tts"], ["gtc"]])
    # ODR TikTok: Ngày | Quản Lý | Bưu cục | GTC | %ODR TTS — không có dòng tổng nên "Tất cả" phải gộp
    # có trọng số theo số đơn GTC, không lấy trung bình cộng 3 bưu cục.
    M_ODR = metric_frame("odr_tts", [["odr"], ["ontime"], ["dung han"]], weight_keys=[["gtc"]] + VOL_KEYS)
    # OPR TikTok: Ngày | Quản Lý | Bưu cục | LTC (đơn lấy thành công) | %OPR TTS — trọng số là LTC
    M_OPR = metric_frame("opr_tts", [["opr"]], weight_keys=[["ltc"], ["lay thanh cong"]] + VOL_KEYS)
    M_DT = metric_frame("doanh_thu", [["doanh thu"]], weight_keys=None, is_pct=False)

    DF_KPI = safe_load("kpi")
    DF_KHM = safe_load("kh_moi")
    DF_PHEU = safe_load("pheu_kh")
    DF_LUONG = safe_load("ns_luong")
    DF_NSGTC = safe_load("ns_gtc")
    # Tab "Năng Suất Tháng 07" đã xóa khỏi sheet; sheet Năng suất nhân viên giữ đủ các tháng nên Thi đua
    # đối chiếu tháng trước từ đó. Giữ khung rỗng để phần gộp hai nguồn của Thi đua vẫn chạy.
    DF_NS_PREV = pd.DataFrame()
    DF_LUONG_NGAY = safe_load("luong")           # lương theo ngày từng nhân viên, cho tab Lương
    DF_TRUY_THU = safe_load("truy_thu")
    if not DF_TRUY_THU.empty:                    # sheet ghi bưu cục ở cột "Nơi vi phạm"
        _noi = pick_col(DF_TRUY_THU, [["noi vi pham"]], exclude=["id"])
        if _noi:
            DF_TRUY_THU["Bưu Cục"] = DF_TRUY_THU[_noi].astype(str).str.strip().map(lambda v: _BC_CANON.get(norm(v), v))
    return {"M_GTC": M_GTC, "M_GAN": M_GAN, "M_GAN_TTS": M_GAN_TTS, "M_LEAD": M_LEAD, "M_CA": M_CA, "M_TRA": M_TRA, "M_GTB": M_GTB, "M_TTS": M_TTS, "M_ODR": M_ODR, "M_OPR": M_OPR, "M_DT": M_DT, "DF_KPI": DF_KPI, "DF_KHM": DF_KHM, "DF_PHEU": DF_PHEU, "DF_LUONG": DF_LUONG, "DF_NSGTC": DF_NSGTC, "DF_NS_PREV": DF_NS_PREV, "DF_LUONG_NGAY": DF_LUONG_NGAY, "DF_TRUY_THU": DF_TRUY_THU}


# Màn chờ khi vào trang: nền trắng phủ kín (che trang đăng nhập mờ phía sau), logo GHN ở giữa và thanh chạy,
# không có chữ. Chỉ hiện ở lượt chạy đầu của phiên hoặc khi còn sheet chưa tải; bấm qua lại các mục thì không hiện
# (số liệu đã có sẵn, hiện màn chờ chỉ gây nháy).
_man_cho = st.empty()
if not st.session_state.get("_da_vao") or any(k not in _SHEET_CACHE for k in SHEET_LINKS):
    _logo_cho = (f"<img src='{logo_uri()}' alt='GiaoHangNhanh'>" if logo_uri()
                 else "<div class='ghn-wait-text'>GHN</div>")
    _man_cho.markdown(f"""<style>
    .ghn-wait {{ position: fixed; inset: 0; z-index: 999999; background: #FFFFFF;
                 display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 28px;
                 animation: ghnHide .4s ease 25s forwards; }}
    .ghn-wait img {{ width: min(72vw, 340px); height: auto; animation: ghnPulse 1.6s ease-in-out infinite; }}
    .ghn-wait-text {{ font: 900 56px Montserrat, sans-serif; color: {PRIMARY}; }}
    .ghn-wait-bar {{ width: min(48vw, 220px); height: 4px; border-radius: 4px; background: #EEF4F8; overflow: hidden; }}
    .ghn-wait-bar::after {{ content: ""; display: block; width: 40%; height: 100%; border-radius: 4px;
                            background: {ACCENT}; animation: ghnSlide 1.1s ease-in-out infinite; }}
    @keyframes ghnSlide {{ 0% {{ transform: translateX(-100%); }} 100% {{ transform: translateX(250%); }} }}
    @keyframes ghnPulse {{ 0%, 100% {{ opacity: 1; }} 50% {{ opacity: .72; }} }}
    /* phòng trang lỗi giữa chừng: sau 25 giây màn chờ tự mờ, không kẹt màn hình trắng */
    @keyframes ghnHide {{ to {{ opacity: 0; visibility: hidden; pointer-events: none; }} }}
    [data-testid="stStatusWidget"] {{ display: none !important; }}
    </style><div class="ghn-wait"><div>{_logo_cho}</div><div class="ghn-wait-bar"></div></div>""",
                      unsafe_allow_html=True)
st.session_state["_da_vao"] = True

if True:      # (khối tải dữ liệu, giữ thụt lề cũ)
    prefetch_sheets()
    # Dựng lại các bảng số liệu chỉ khi sheet có bản mới (hoặc lỗi đọc đổi); nếu không thì dùng lại,
    # khỏi tốn CPU mỗi lần bấm. Bản sao nông để không lượt chạy nào sửa được bảng dùng chung.
    _ver = (tuple(sorted((k, v[0]) for k, v in _SHEET_CACHE.items())),
            tuple(sorted(st.session_state.get("load_errors", {}))))
    _fs = _frames_store()
    if _fs["ver"] != _ver:
        _fs["frames"], _fs["ver"] = _build_frames(), _ver
    _fr = {k: v.copy(deep=False) for k, v in _fs["frames"].items()}
    M_GTC = _fr["M_GTC"]
    M_GAN = _fr["M_GAN"]
    M_GAN_TTS = _fr["M_GAN_TTS"]
    M_LEAD = _fr["M_LEAD"]
    M_CA = _fr["M_CA"]
    M_TRA = _fr["M_TRA"]
    M_GTB = _fr["M_GTB"]
    M_TTS = _fr["M_TTS"]
    M_ODR = _fr["M_ODR"]
    M_OPR = _fr["M_OPR"]
    M_DT = _fr["M_DT"]
    DF_KPI = _fr["DF_KPI"]
    DF_KHM = _fr["DF_KHM"]
    DF_PHEU = _fr["DF_PHEU"]
    DF_LUONG = _fr["DF_LUONG"]
    DF_NSGTC = _fr["DF_NSGTC"]
    DF_NS_PREV = _fr["DF_NS_PREV"]
    DF_LUONG_NGAY = _fr["DF_LUONG_NGAY"]
    DF_TRUY_THU = _fr["DF_TRUY_THU"]


def only_bc(df: pd.DataFrame, bc: str) -> pd.DataFrame:
    """Giữ đúng các dòng của một bưu cục. Bảng không có cột bưu cục (hoặc là số liệu chung toàn vùng)
    thì trả bảng rỗng: thà thiếu còn hơn lộ dữ liệu bưu cục khác."""
    # Ưu tiên cột "Bưu Cục" đã chuẩn hóa (bỏ mã bưu cục); cột gốc của sheet có thể còn kèm mã.
    col = "Bưu Cục" if "Bưu Cục" in df.columns else next((c for c in df.columns if norm(c) == "buu cuc"), None)
    if col is None:
        return df.iloc[0:0]
    return df[df[col].map(norm) == norm(bc)]


if USER_BC:
    M_GTC, M_GAN, M_GAN_TTS, M_LEAD, M_CA, M_TRA, M_GTB, M_TTS, M_ODR, M_OPR, M_DT = (
        only_bc(f, USER_BC) for f in (M_GTC, M_GAN, M_GAN_TTS, M_LEAD, M_CA, M_TRA, M_GTB,
                                      M_TTS, M_ODR, M_OPR, M_DT))
    DF_KPI, DF_KHM, DF_PHEU, DF_LUONG, DF_NSGTC, DF_NS_PREV, DF_LUONG_NGAY, DF_TRUY_THU = (
        only_bc(f, USER_BC) for f in (DF_KPI, DF_KHM, DF_PHEU, DF_LUONG, DF_NSGTC, DF_NS_PREV,
                                      DF_LUONG_NGAY, DF_TRUY_THU))

# Lưu vào session_state để tab AI cố vấn đọc được
st.session_state["dataframes"] = {
    "GTC tổng": M_GTC, "Tỷ lệ trả hàng": M_TRA, "GTB thu tiền": M_GTB,
    "GTC TikTok": M_TTS, "ODR TikTok": M_ODR, "OPR TikTok": M_OPR, "Sản lượng theo ca": M_CA,
    "Doanh thu": M_DT, "Khách hàng mới": DF_KHM, "Phễu khách hàng": DF_PHEU,
    "Lương nhân viên": DF_LUONG, "Lương theo ngày": DF_LUONG_NGAY, "Truy thu": DF_TRUY_THU, "Năng suất GTC": DF_NSGTC, "KPI": DF_KPI,
}

# Danh sách bưu cục lấy từ số liệu vận hành và nhân sự. Không lấy từ sheet doanh thu: cột Vùng ở đó có "TTB"
# (cấp vùng, không phải bưu cục) nên chọn vào thì mọi ô thành "—".
_bc_vh = bc_options(M_GTC, DF_LUONG, DF_NSGTC)
# màu cố định từng bưu cục theo danh sách ĐẦY ĐỦ (không theo quyền xem) để mọi người thấy cùng một màu
BC_COLOR.clear()
BC_COLOR.update({norm(b): CAT[i % 3] for i, b in enumerate(x for x in _bc_vh if x != "Tất cả")})
ALL_BC = (_bc_vh if len(_bc_vh) > 1 else bc_options(M_GTC, M_DT, DF_LUONG, DF_NSGTC)) if not USER_BC else [USER_BC]



def nghi_viec_luong(ref) -> dict[str, str] | None:
    """Mã NV -> tên của người từ RANK_INACTIVE_DAYS ngày liên tục trở lên KHÔNG PHÁT SINH LƯƠNG tính tới `ref`
    (sheet Lương theo ngày, Tổng lương > 0). Mốc tính = ngày cuối kỳ đang xem, nhưng không quá ngày mới nhất của
    sheet Lương (sheet cập nhật chậm thì không coi cả bưu cục là nghỉ). Lương cuối 28/11, xem tới 03/12 -> 5 ngày
    không lương (29/11–03/12) -> loại. None nếu sheet Lương không phủ tới mốc này (dùng cách cũ theo đơn gán)."""
    L = DF_LUONG_NGAY
    if L is None or L.empty or "Ngày" not in L.columns:
        return None
    c_nv, c_tong = pick_col(L, [["nhan vien"]]), pick_col(L, [["tong luong"]])
    if not (c_nv and c_tong) or not L["Ngày"].notna().any():
        return None
    moc = min(pd.Timestamp(ref).normalize(), L["Ngày"].max())
    if L["Ngày"].min() > moc - pd.Timedelta(days=RANK_INACTIVE_DAYS):
        return None
    d = L[L["Ngày"] <= moc]
    d = pd.DataFrame({"MaNV": d[c_nv].map(staff_id), "Tên": d[c_nv].astype(str), "Ngày": d["Ngày"],
                      "L": pd.to_numeric(_as_series(d[c_tong]), errors="coerce").fillna(0)})
    d = d[d["MaNV"].astype(str).str.len() > 0]
    last = d[d["L"] > 0].groupby("MaNV")["Ngày"].max()
    names = d.sort_values("Ngày").groupby("MaNV")["Tên"].last().map(staff_label)
    return {ma: names[ma] for ma in names.index
            if ma not in last.index or (moc - last[ma]).days >= RANK_INACTIVE_DAYS}


def nghi_viec(ref) -> dict[str, str]:
    """Danh sách nghỉ việc / không làm tính tới ngày cuối của kỳ đang xem: từ 5 ngày liên tục không phát sinh lương.
    Kỳ cũ hơn dữ liệu sheet Lương thì dùng cách cũ (không có đơn gán từ 5 ngày)."""
    x = nghi_viec_luong(ref)
    return x if x is not None else inactive_staff(hr_daily(DF_NSGTC), ref)

def today_vn() -> pd.Timestamp:
    """Ngày hiện tại theo giờ Việt Nam (UTC+7), không phụ thuộc múi giờ máy chủ.
    Render chạy theo UTC nên nếu dùng datetime.now() thì từ 17h VN trở đi sẽ lệch 1 ngày."""
    return (pd.Timestamp.now('UTC') + timedelta(hours=7)).normalize().tz_localize(None)


TODAY_VN = today_vn()
YESTERDAY_VN = TODAY_VN - timedelta(days=1)

# Ngày mới nhất có trong dữ liệu — quét TOÀN BỘ 12 sheet, không chỉ vài sheet.
# Trước đây chỉ quét 3 khung nên nếu một sheet đọc sai ngày là cả dashboard lệch theo.
_ALL_FRAMES = [M_GTC, M_CA, M_TRA, M_GTB, M_TTS, M_ODR, M_OPR, M_DT,
               DF_KHM, DF_PHEU, DF_LUONG, DF_NSGTC]
# Bỏ qua ngày tương lai (gõ nhầm năm/tháng) và sheet Khách hàng mới / Phễu: một dòng ghi trước
# ngày số liệu vận hành sẽ làm mọi ô "Ngày" ở Tổng quan thành "—".
_dates = [f.loc[f["Ngày"] <= TODAY_VN, "Ngày"].max() for f in _ALL_FRAMES
          if f is not None and f is not DF_KHM and f is not DF_PHEU and not f.empty
          and "Ngày" in f.columns and (f["Ngày"] <= TODAY_VN).any()]
REF_DATE = max(_dates) if _dates else TODAY_VN
# Ngày nhỏ nhất chỉ tính trên số liệu vận hành, lương: sheet Khách hàng mới / Phễu có vài dòng rất cũ
# làm ô chọn ngày cho lùi về những ngày không có số vận hành nào.
_mins = [f["Ngày"].min() for f in _ALL_FRAMES if f is not DF_KHM and f is not DF_PHEU
         if f is not None and not f.empty and "Ngày" in f.columns and f["Ngày"].notna().any()]
DATA_MIN = min(_mins) if _mins else REF_DATE - timedelta(days=90)

# Mốc mặc định cho bộ lọc: N-1 theo giờ Việt Nam, nhưng không vượt quá khoảng
# ngày thực có trong dữ liệu (nếu vượt thì st.date_input sẽ báo lỗi).
def clamp(d: pd.Timestamp) -> pd.Timestamp:
    return min(max(pd.to_datetime(d), DATA_MIN), REF_DATE)


DEFAULT_N1 = clamp(YESTERDAY_VN)

# Mặc định 7 ngày gần nhất theo giờ Việt Nam: từ N-7 đến N-1.
# Kẹp lại trong khoảng ngày thực có trong dữ liệu để st.date_input không báo lỗi.
QUICK_OPTIONS = ["Ngày", "Tuần", "Tháng"]   # bộ lọc "Chọn nhanh" của tab Vận hành, Kinh doanh
QUICK_NS = ["Kỳ lương", "Ngày", "Tuần", "Tháng"]   # Chọn nhanh của trang Năng suất & Lương (mặc định kỳ lương như cũ)
DEFAULT_7D_END = clamp(YESTERDAY_VN)
DEFAULT_7D_START = clamp(YESTERDAY_VN - timedelta(days=6))
if DEFAULT_7D_START > DEFAULT_7D_END:
    DEFAULT_7D_START = DEFAULT_7D_END


SHEET_LABELS = {
    "gtc_tong": "GTC tổng", "sl_theo_ca": "Sản lượng theo ca", "tra_hang": "Tỷ lệ trả hàng",
    "gtb_thu_tien": "GTB thu tiền", "gtc_tts": "GTC TikTok", "odr_tts": "ODR TikTok",
    "opr_tts": "OPR TikTok",
    "kpi": "KPI", "kpi_cty": "KPI công ty", "doanh_thu": "Doanh thu", "kh_moi": "Khách hàng mới",
    "pheu_kh": "Phễu khách hàng", "ns_luong": "Lương nhân viên", "ns_gtc": "Năng suất GTC",
    "luong": "Lương theo ngày", "truy_thu": "Truy thu", "ns_ca": "Năng suất nhân viên theo ca",
}


_KPI_MEMO: dict = {}


def kpi_target(keys, fallback: float, exclude=(), bc="Tất cả", when=None) -> float:
    """Như _kpi_target_tinh nhưng nhớ kết quả: mốc KPI chỉ phụ thuộc chỉ số, bưu cục và THÁNG xem, mà hàm được gọi
    cho từng dòng số liệu ở vài biểu đồ / cảnh báo (trước đây chiếm hơn nửa thời gian mỗi lần trang chạy lại).
    Bộ nhớ tự xóa khi sheet KPI có bản mới."""
    w = pd.to_datetime(when if when is not None else REF_DATE)
    k = (id(DF_KPI), repr(keys), float(fallback), tuple(exclude), str(bc), w.year, w.month)
    if _KPI_MEMO.get("_df") != id(DF_KPI):
        _KPI_MEMO.clear()
        _KPI_MEMO["_df"] = id(DF_KPI)
    if k not in _KPI_MEMO:
        _KPI_MEMO[k] = _kpi_target_tinh(keys, fallback, exclude, bc, when)
    return _KPI_MEMO[k]


def _kpi_target_tinh(keys, fallback: float, exclude=(), bc="Tất cả", when=None) -> float:
    """Đọc mốc KPI từ sheet KPI (Tháng | Bưu cục | %GTC Tổng | %GTC TTS | %Trả hàng | Doanh thu).
    Lấy mốc của THÁNG ĐANG XEM (`when` = ngày cuối của bộ lọc), không phải tháng mới nhất: xem tháng 10
    thì phải so với mốc tháng 10. Tháng đó chưa có dòng nào thì dùng tháng gần nhất trước nó.
    Sheet có thể còn trống — khi bạn điền số vào là dashboard tự nhận, không phải sửa code."""
    if DF_KPI.empty:
        return float(fallback)
    df = DF_KPI
    # Sheet có cột "Năm" thì lọc đúng năm trước (tránh lẫn mốc tháng 11/2026 với 11/2027).
    ycol = pick_col(df, [["nam"]], exclude=["thang"])
    if ycol is not None:
        years = pd.to_numeric(df[ycol], errors="coerce")
        y_want = pd.to_datetime(when if when is not None else REF_DATE).year
        if (years == y_want).any():
            df = df[years == y_want]
    mcol = pick_col(df, [["thang"]])
    if mcol is not None:
        months = pd.to_numeric(df[mcol], errors="coerce")
        want = pd.to_datetime(when if when is not None else REF_DATE).month
        have = sorted(m for m in months.dropna().unique() if m <= want) or sorted(months.dropna().unique())
        if have:
            df = df[months == (want if want in have else have[-1])]
    if "Bưu Cục" in df.columns:
        pick = (df[df["Bưu Cục"].map(norm) == norm(bc)] if bc != "Tất cả"
                else df[df["Bưu Cục"].map(is_total_row)])
        if not pick.empty:
            df = pick
    col = pick_col(df, keys, exclude=exclude)
    if col is None:
        return float(fallback)
    vals = rescale_pct(_as_series(df[col])).dropna()
    return float(vals.iloc[-1]) if not vals.empty else float(fallback)


# ═══════════════════════════════════════════════════════════════════════
# 9. BANNER & THANH BÊN
# ═══════════════════════════════════════════════════════════════════════
_logo_html = (f'<div class="ghn-logo-plate"><img src="{logo_uri()}" alt="GiaoHangNhanh"></div>'
              if logo_uri() else "")
# Giờ đồng bộ theo giờ Việt Nam (máy chủ Render chạy UTC nên datetime.now() lệch 7 tiếng).
# Lấy giờ tải sheet CŨ NHẤT đang dùng (không phải giờ vẽ trang): số liệu trên màn hình mới tới mức đó.
_t_tai = [v[0] for v in list(_SHEET_CACHE.values()) if isinstance(v, tuple) and v]
_sync_vn = (pd.Timestamp(min(_t_tai), unit="s", tz="UTC") if _t_tai else pd.Timestamp.now("UTC")) \
    .tz_localize(None) + timedelta(hours=7)
_stale = (TODAY_VN - REF_DATE).days >= 2
st.markdown(f"""
<div class="ghn-banner">
  <div class="ghn-banner-row">{_logo_html}
    <div class="ghn-banner-text">
      <h1>Trung Tâm Vận Hành - Kinh Doanh</h1>
      <div class="ghn-sub">
        <div class="ghn-slogan">Kỷ luật là sức mạnh</div>
        <div class="ghn-status{' stale' if _stale else ''}"
             title="{'Dữ liệu chưa cập nhật từ 2 ngày trở lên' if _stale else 'Dữ liệu mới nhất'}">
          📅 Dữ liệu đến {REF_DATE:%d/%m} · Đồng bộ {_sync_vn:%H:%M}
        </div>
      </div>
    </div>
  </div>
</div>""", unsafe_allow_html=True)

NAV_PAGES = [
    ("tong_quan", "Tổng quan", ":material/dashboard:"),
    ("van_hanh", "Vận hành", ":material/local_shipping:"),
    ("van_hanh_event", "Capacity & Dự báo nhân sự", ":material/local_fire_department:"),
    ("kinh_doanh", "Kinh doanh", ":material/payments:"),
    ("kpi", "Tiến độ KPI", ":material/speed:"),
    ("nang_suat", "Năng suất & Lương", ":material/badge:"),
    ("canh_bao_ns", "Cảnh báo nhân sự", ":material/notification_important:"),
    ("thi_dua", "Thi đua", ":material/emoji_events:"),
    ("truy_thu", "Truy thu", ":material/receipt_long:"),
    ("kiem_soat_hang", "Kiểm soát hàng", ":material/inventory_2:"),
    ("ai", "AI cố vấn", ":material/smart_toy:"),
]
if USER_BC:   # số liệu kinh doanh là của cả vùng, không tách theo bưu cục
    NAV_PAGES = [x for x in NAV_PAGES if x[0] != "kinh_doanh"]
_nav_keys = [k for k, _, _ in NAV_PAGES]
_nav_label = {k: f"{i} {t}" for k, t, i in NAV_PAGES}
# Mở lại đúng mục đang xem khi tải lại trang (lưu trên địa chỉ ?p=...)
if st.session_state.get("nav_page") not in _nav_keys:
    st.session_state["nav_page"] = (st.query_params.get("p") if st.query_params.get("p") in _nav_keys
                                    else _nav_keys[0])

with st.sidebar:
    st.markdown("<div class='nav-head'>MENU</div>", unsafe_allow_html=True)
    PAGE = st.radio("Menu", _nav_keys, format_func=_nav_label.get, key="nav_page",
                    label_visibility="collapsed",
                    on_change=lambda: st.session_state.update(_nav_changed=time.time()))
    if st.query_params.get("p") != PAGE:
        st.query_params["p"] = PAGE
    st.divider()
    st.markdown(f"### {AUTH['id']}")
    if USER_BC:
        st.caption(f"{ACCOUNTS[AUTH['id']]['name']} · NVXL {USER_BC}")
    elif ACCOUNTS.get(AUTH["id"], {}).get("name"):
        st.caption(f"{ACCOUNTS[AUTH['id']]['name']} · {ACCOUNTS[AUTH['id']]['title']}")
    else:
        st.caption(f"Vai trò: {AUTH['role']}")
    st.divider()
    if st.button("Làm mới dữ liệu", width="stretch", key="sb_refresh"):
        st.cache_data.clear()
        clear_sheet_cache()
        st.rerun()
    if st.button("Đăng xuất", width="stretch", key="sb_logout"):
        st.session_state.auth = None
        st.session_state["_logged_out"] = True        # không tự đăng nhập lại bằng cookie trong phiên này
        st.session_state["_clear_auth_cookie"] = True
        st.rerun()
    if not IN_APP:
        with st.expander("📱 Cài lên điện thoại"):
            st.markdown(APP_INSTALL_GUIDE)
    if APP_VERSION:
        st.caption(f"Phiên bản: {APP_VERSION}")
    cau_hinh_loi = _kiem_tra_nguon()
    if cau_hinh_loi:
        st.divider()
        st.error("Khai báo nguồn dữ liệu sai:\n\n"
                 + "\n".join(f"- {e}" for e in cau_hinh_loi))
    errs = st.session_state.get("load_errors", {})
    if errs:
        st.divider()
        st.error(f"{len(errs)} nguồn chưa đọc được:\n\n"
                 + "\n".join(f"- **{SHEET_LABELS.get(k, k)}**: {v}" for k, v in errs.items()))

# Tab đang ẩn không vẽ widget nên Streamlit sẽ xóa giá trị bộ lọc của tab đó.
# Ghi lại giá trị ở đầu mỗi lượt chạy để bộ lọc còn nguyên khi quay lại tab.
_FILTER_KEY_PREFIXES = ("bc_", "quick_", "lh_", "nv_", "role_", "date_", "kpi_", "num_dt_", "rank_",
                        "td_", "hr_", "bcw_")
for _k in list(st.session_state.keys()):
    if isinstance(_k, str) and _k.startswith(_FILTER_KEY_PREFIXES):
        st.session_state[_k] = st.session_state[_k]

# Thứ tự tab: tổng quan → kết quả vận hành, kinh doanh → tiến độ KPI (tổng hợp cả hai)
# → nhóm nhân viên (năng suất, cảnh báo, thi đua) → AI.
# Mục đang mở do menu bên trái quyết định (PAGE). Chỉ chạy nội dung của mục đó cho nhanh.
if st.session_state.pop("_nav_changed", None):
    # Điện thoại: chọn xong mục thì tự đóng menu để thấy nội dung (máy tính giữ menu mở).
    st.html(f"""<script>/*{time.time()}*/
    if (window.innerWidth <= 640) {{
      var b = document.querySelector('[data-testid="stSidebarCollapseButton"] button');
      if (b) b.click();
    }}
    </script>""", unsafe_allow_javascript=True)


# ═══════════════════════════════════════════════════════════════════════
# TAB 1 — TỔNG QUAN
# ═══════════════════════════════════════════════════════════════════════
if PAGE == "tong_quan":
    with st.container():
        with st.columns([1.1, 2.9])[0]:
            bc_ov = st.selectbox("Phạm vi báo cáo", ALL_BC, key="bc_ov")

        g_gtc = scope(M_GTC, bc_ov)
        g_tra = scope(M_TRA, bc_ov)
        g_gtb = scope(M_GTB, bc_ov)
        g_tts = scope(M_TTS, bc_ov)
        g_odr = scope(M_ODR, bc_ov)
        g_opr = scope(M_OPR, bc_ov)
        g_dt = scope(M_DT, bc_ov)

        t_gtc_ov = kpi_target([["kpi", "gtc"], ["% gtc"], ["gtc"]], 70.0,
                              exclude=["tts", "tiktok"], bc=bc_ov)
        t_tts_ov = kpi_target([["gtc tts"], ["tts"], ["tiktok"]], 80.0, bc=bc_ov)
        t_tra_ov = kpi_target([["tra hang"], ["tra"]], 5.0, bc=bc_ov)
        t_odr_ov = kpi_target([["odr"]], 98.0, bc=bc_ov)
        t_opr_ov = kpi_target([["opr"]], 100.0, bc=bc_ov)

        p_gtc = get_period_data(g_gtc, REF_DATE)
        p_tra = get_period_data(g_tra, REF_DATE)
        p_gtb = get_period_data(g_gtb, REF_DATE)
        t_gtb_ov = kpi_target([["gtb"]], 0.0, bc=bc_ov)   # chưa có cột GTB ở sheet KPI thì không ghi mốc
        p_tts = get_period_data(g_tts, REF_DATE)
        p_odr = get_period_data(g_odr, REF_DATE)
        p_opr = get_period_data(g_opr, REF_DATE)
        p_dt = get_period_data(g_dt, REF_DATE, "sum")
        # Khung sản lượng: lấy chính cột Trọng Số làm giá trị để cộng dồn.
        # LƯU Ý: phải GHI ĐÈ đúng cột "Giá Trị" sẵn có. Nếu tạo cột tạm rồi rename,
        # khung sẽ có HAI cột cùng tên "Giá Trị", khiến df["Giá Trị"] trả về DataFrame
        # và float() báo lỗi "must be a real number, not 'Series'".
        if g_gtc.empty:
            vol_frame = g_gtc
        else:
            vol_frame = g_gtc.copy()
            vol_frame["Giá Trị"] = vol_frame["Trọng Số"]
        p_vol = get_period_data(vol_frame, REF_DATE, "sum")

        # key cố định: đổi bộ lọc làm trang vẽ thêm/bớt dòng phía trên thì vẫn giữ tab đang xem
        _sub_tab1 = st.tabs(['Tổng hợp', 'Bưu cục diện đỏ', 'Diễn biến 30 ngày', 'Nhận định AI'],
                            key="tabs_ov")
        with _sub_tab1[0]:
            # Hai khối có key: trên điện thoại khối Cảnh báo được đẩy lên trước khối ô số (CSS order).
            box_cards, box_alerts = st.container(key="ov_cards"), st.container(key="ov_alerts")
            with box_cards:
                section(f"Chỉ số nổi bật ngày {REF_DATE:%d/%m/%Y} (N-1)")
            # Bấm vào ô nào thì sang đúng trang/tab chi tiết của chỉ số đó, giữ bưu cục đang xem.
            o_bc = bc_ov
            def ov_card(title, p, fmt, unit, hib=True, sub="", accent=False, key="n", spark=None, target=None):
                """Ô chỉ số Tổng quan; kỳ không có dòng dữ liệu thì ghi "—", không ghi 0.
                Mỗi ô ghi rõ ngày của con số và kỳ được so sánh."""
                ky = period_ky(REF_DATE, key)
                if not p.get(f"has_{key}"):
                    return metric_card(title, NO_DATA, None, unit, hib, False, sub="chưa có số liệu", ky=ky,
                                       spark=spark)
                return metric_card(title, fmt(p[key]), p[key] - p[f"{key}1"], unit, hib, p[f"has_{key}1"],
                                   sub=sub, accent=accent, ky=ky, spark=spark, target=target or None,
                                   actual=p[key])

            pct = lambda v: f"{v:,.2f}%"   # noqa: E731
            # %Gán luôn có (cả khi xem "Tất cả"); Doanh thu chỉ có ở cấp vùng nên chỉ hiện khi sheet có số.
            card_gan = ("gan", ov_card("%Gán", get_period_data(scope(M_GAN, bc_ov), REF_DATE), pct, "%",
                                       spark=spark_of(scope(M_GAN, bc_ov), REF_DATE)),
                        "van_hanh", "GTC tổng")
            card_dt = (("dt", ov_card("Doanh thu tháng (VNĐ)", p_dt, fmt_money, "đ", key="m",
                                      spark=spark_period(g_dt, REF_DATE, "sum", "M")), "kinh_doanh", "Doanh thu")
                       if not g_dt.empty else None)
            cards = [card_gan] + ([card_dt] if card_dt else []) + [
                ("vol", ov_card("Sản lượng (đơn)", p_vol, fmt_int, "đơn", accent=True,
                                spark=spark_of(vol_frame, REF_DATE, "sum")),
                 "van_hanh", "GTC tổng"),
                ("gtc", ov_card("%GTC tổng", p_gtc, pct, "%", spark=spark_of(g_gtc, REF_DATE), target=t_gtc_ov), "van_hanh", "GTC tổng"),
                ("tts", ov_card("%GTC TikTok", p_tts, pct, "%", spark=spark_of(g_tts, REF_DATE), target=t_tts_ov), "van_hanh", "TikTok Shop"),
                ("odr", ov_card("ODR TikTok", p_odr, pct, "%", spark=spark_of(g_odr, REF_DATE), target=t_odr_ov), "van_hanh", "TikTok Shop"),
                ("opr", ov_card("OPR TikTok", p_opr, pct, "%", spark=spark_of(g_opr, REF_DATE), target=t_opr_ov), "van_hanh", "TikTok Shop"),
                # Trả hàng: càng thấp càng tốt nên tăng là xấu (đỏ)
                ("tra", ov_card("Tỷ lệ trả hàng", p_tra, pct, "%", False, spark=spark_of(g_tra, REF_DATE), target=t_tra_ov),
                 "van_hanh", "Trả hàng & GTB"),
                ("gtb", ov_card("GTB - Thu tiền", p_gtb, pct, "%", spark=spark_of(g_gtb, REF_DATE), target=t_gtb_ov),
                 "van_hanh", "Trả hàng & GTB"),
            ]
            # Gom ô theo nhóm có tiêu đề nhỏ, thứ tự CỐ ĐỊNH: Sản lượng → %Gán → %GTC → các chỉ số khác.
            # Nhóm 5 ô xếp 5 cột, còn lại 4 cột/hàng và tự xuống hàng (trước đây ô thứ 5 bị bỏ mất).
            nhom = [("Vận hành", ("vol", "gan", "gtc", "tra", "gtb")), ("TikTok Shop", ("tts", "odr", "opr")),
                    ("Kinh doanh", ("dt",))]
            by_key = {c[0]: c for c in cards}
            with box_cards:
                for ten_nhom, keys in nhom:
                    ds = [by_key[k] for k in keys if k in by_key]
                    if not ds:
                        continue
                    st.markdown(f"<div class='card-group'>{esc(ten_nhom)}</div>", unsafe_allow_html=True)
                    n_cot = 5 if len(ds) == 5 else 4        # 5 ô vận hành nằm gọn một hàng
                    for i in range(0, len(ds), n_cot):
                        for col, (k, html, page, tab) in zip(st.columns(n_cot), ds[i:i + n_cot]):
                            with col:
                                link_box(html, f"ov_{k}", page, tab, o_bc)

            with box_alerts:
                section("Cảnh báo — chỉ số chưa đạt KPI")
                # Chỉ số nào ngày đó không có dòng dữ liệu (vd. bưu cục không có đơn OPR) thì không xét,
                # tránh báo "0% — CẦN XỬ LÝ" sai.
                checks = [c for c, has in (
                    (("GTC tổng", p_gtc["n"], t_gtc_ov, True, "tỷ lệ giao thành công toàn khu vực"), p_gtc["has_n"]),
                    (("GTC TikTok", p_tts["n"], t_tts_ov, True, "đơn sàn TikTok Shop"), p_tts["has_n"]),
                    (("ODR TikTok", p_odr["n"], t_odr_ov, True, "cam kết đúng hạn với sàn, thấp là bị phạt"), p_odr["has_n"]),
                    (("OPR TikTok", p_opr["n"], t_opr_ov, True, "lấy hàng đúng hạn với sàn"), p_opr["has_n"]),
                    (("Tỷ lệ trả hàng", p_tra["n"], t_tra_ov, False, "đơn quay đầu về kho"), p_tra["has_n"]),
                    # Ô GTB có mốc KPI và tô đỏ khi thiếu, nên cảnh báo cũng phải xét GTB.
                    (("GTB thu tiền", p_gtb["n"], t_gtb_ov, True, "đơn giao thất bại vẫn thu được tiền"), p_gtb["has_n"]),
                ) if has]
                # Mỗi chỉ số: khung số liệu theo bưu cục và cách đọc mốc KPI riêng của từng bưu cục,
                # để cảnh báo ghi rõ bưu cục nào kéo chỉ số chung xuống.
                nguon_bc = {
                    "GTC tổng": (M_GTC, lambda b: kpi_target([["kpi", "gtc"], ["% gtc"], ["gtc"]], 70.0,
                                                             exclude=["tts", "tiktok"], bc=b)),
                    "GTC TikTok": (M_TTS, lambda b: kpi_target([["gtc tts"], ["tts"], ["tiktok"]], 80.0, bc=b)),
                    "ODR TikTok": (M_ODR, lambda b: kpi_target([["odr"]], 98.0, bc=b)),
                    "OPR TikTok": (M_OPR, lambda b: kpi_target([["opr"]], 100.0, bc=b)),
                    "Tỷ lệ trả hàng": (M_TRA, lambda b: kpi_target([["tra hang"], ["tra"]], 5.0, bc=b)),
                    "GTB thu tiền": (M_GTB, lambda b: kpi_target([["gtb"]], 0.0, bc=b)),
                }

                def bc_note(name: str, hib: bool) -> str:
                    """Câu ghi rõ bưu cục kém nhất của chỉ số `name` (chỉ khi xem 'Tất cả')."""
                    if bc_ov != "Tất cả" or name not in nguon_bc:
                        return ""
                    frame, tgt = nguon_bc[name]
                    ds = bc_keo_xuong(frame, REF_DATE, hib, tgt)
                    if not ds:
                        return ""
                    # Chỉ ghi bưu cục có tỷ lệ kém nhất (thấp nhất; riêng trả hàng là cao nhất).
                    x = min(ds, key=lambda z: z["v"]) if hib else max(ds, key=lambda z: z["v"])
                    txt = f" Bưu cục {'thấp nhất' if hib else 'cao nhất'}: <b>{esc(x['bc'])}</b> ({x['v']:,.2f}%)."
                    return txt
                tab_of = {"GTC tổng": "GTC tổng", "GTC TikTok": "TikTok Shop", "ODR TikTok": "TikTok Shop",
                          "OPR TikTok": "TikTok Shop", "Tỷ lệ trả hàng": "Trả hàng & GTB",
                          "GTB thu tiền": "Trả hàng & GTB"}
                issues = []
                for name, actual, target, hib, why in checks:
                    if not target:
                        continue
                    gap = (actual - target) if hib else (target - actual)
                    if gap < 0:
                        issues.append((abs(gap) / target, name, actual, target, gap, why, hib))
                issues.sort(reverse=True)

                if issues:
                    for sev, name, actual, target, gap, why, hib in issues:
                        tag = "tag-danger" if sev > 0.05 else "tag-warn"
                        label = "CẦN XỬ LÝ" if sev > 0.05 else "THEO DÕI"
                        cls = "danger" if sev > 0.05 else ""
                        link_box(
                            f"<div class='ghn-alert {cls}'><span class='a-tag {tag}'>{label}</span>"
                            f"<b>{esc(name)}</b> <b>{actual:,.2f}%</b> · KPI vận hành {'' if hib else 'tối đa '}{target:,.2f}% · "
                            f"lệch <b>{abs(gap):,.2f}%</b>.{bc_note(name, hib)}</div>",
                            f"ovw_{norm(name).replace(' ', '_')}", "van_hanh", tab_of.get(name), o_bc)
                else:
                    st.markdown(
                        "<div class='ghn-alert ok'><span class='a-tag tag-ok'>ĐẠT KPI</span>"
                        "Mọi chỉ số đạt KPI.</div>",
                        unsafe_allow_html=True)

                # NV quá tải ngày mai: điền ở cuối file vì cần hàm dự báo nhân sự khai báo phía sau.
                _canh_bao_them = st.container()

                # Tóm tắt cảnh báo nhân sự (chi tiết ở tab riêng), dùng ngưỡng đang chỉnh bên tab đó
                hr_day_ov = hr_daily(DF_NSGTC)
                hr_ov = pd.DataFrame()
                if bc_ov != "Tất cả" and not hr_day_ov.empty:
                    hr_day_ov = hr_day_ov[hr_day_ov["Bưu cục"].map(norm) == norm(bc_ov)]
                if not hr_day_ov.empty:
                    ss = st.session_state
                    hr_ov = hr_warnings(hr_day_ov, hr_day_ov["Ngày"].max(),
                                        ss.get("hr_low", HR_DEFAULTS["low"]), int(ss.get("hr_streak", HR_DEFAULTS["streak"])),
                                        ss.get("hr_drop", HR_DEFAULTS["drop"]), int(ss.get("hr_absent", HR_DEFAULTS["absent"])),
                                        ss.get("hr_ratio", HR_DEFAULTS["ratio"]))
                    if not hr_ov.empty:
                        n_cao_ov = int((hr_ov["Mức"] == "Cao").sum())
                        # Bấm vào dòng này để sang trang Cảnh báo nhân sự (không cần câu hướng dẫn).
                        link_box(
                            f"<div class='ghn-alert {'danger' if n_cao_ov else ''}'>"
                            f"<span class='a-tag {'tag-danger' if n_cao_ov else 'tag-warn'}'>NHÂN SỰ</span>"
                            f"<b>{len(hr_ov)}</b> nhân viên cần chú ý"
                            + (f" (<b>{n_cao_ov}</b> mức Cao)" if n_cao_ov else "") + ":"
                            + "".join(f"<br>• <b>{esc(str(r['Nhân viên']).split(' · ')[-1])}</b>"
                                      f"{' (' + esc(str(r['Bưu cục']).replace('(QBI) ', '')) + ')' if bc_ov == 'Tất cả' else ''}"
                                      f": {esc(str(r['_tags']).replace('|', ', '))}"
                                      for _, r in hr_ov.head(8).iterrows())
                            + (f"<br>… và {len(hr_ov) - 8} người khác." if len(hr_ov) > 8 else "") + "</div>",
                            "ovw_nhan_su", "canh_bao_ns", None, o_bc)

        with _sub_tab1[1]:
            # ── Cảnh báo bưu cục %GTC thấp liên tục ────────────────────────────
            section("Cảnh báo bưu cục — %GTC thấp liên tục")
            with st.columns([1.1, 2.9])[0]:
                bcw_days = st.number_input("Dưới KPI từ (ngày liên tiếp)", 2, 14, 3, 1, key="bcw_days")
            gtc_day = bc_daily(M_GTC)
            gan_day = bc_daily(M_GAN)
            if bc_ov != "Tất cả" and not gtc_day.empty:
                gtc_day = gtc_day[gtc_day["Bưu Cục"].map(norm) == norm(bc_ov)]
            targets_bc = {b: kpi_target([["kpi", "gtc"], ["% gtc"], ["gtc"]], 70.0, exclude=["tts", "tiktok"], bc=b)
                          for b in gtc_day["Bưu Cục"].unique()}
            bw = bc_warnings(gtc_day, gan_day, targets_bc, int(bcw_days))
            if gtc_day.empty:
                note("Chưa có số liệu %GTC theo từng bưu cục.")
            elif bw.empty:
                st.markdown(
                    "<div class='ghn-alert ok'><span class='a-tag tag-ok'>ỔN ĐỊNH</span>"
                    f"Không có bưu cục nào dưới KPI %GTC từ {int(bcw_days)} ngày liên tiếp.</div>",
                    unsafe_allow_html=True)
                # Vẫn cho thấy bưu cục nào đang tiến gần ngưỡng: số ngày liên tiếp dưới KPI hiện tại / ngưỡng.
                gan_nguong = bc_warnings(gtc_day, gan_day, targets_bc, 1)
                hang = []
                for b_ in sorted(gtc_day["Bưu Cục"].unique()):
                    x_ = gtc_day[gtc_day["Bưu Cục"] == b_].sort_values("Ngày")
                    r_ = gan_nguong[gan_nguong["Bưu cục"] == b_]
                    run_ = int(r_["Số ngày liên tiếp dưới KPI"].iloc[0]) if not r_.empty else 0
                    hang.append([esc(b_), f"{float(x_['Giá Trị'].iloc[-1]):.2f}%",
                                 f"{kpi_txt(targets_bc.get(b_, 70.0))}%",
                                 f"<span class='{'down' if run_ else 'up'}'>{run_}/{int(bcw_days)} ngày</span>"])
                st.markdown(html_table(["Bưu cục", "%GTC ngày cuối", "KPI", "Dưới KPI liên tiếp"], hang),
                            unsafe_allow_html=True)
            else:
                n_cao_bc = int((bw["Mức"] == "Cao").sum())
                st.markdown(
                    f"<div class='ghn-alert {'danger' if n_cao_bc else ''}'>"
                    f"<span class='a-tag {'tag-danger' if n_cao_bc else 'tag-warn'}'>"
                    f"{'CẦN XỬ LÝ' if n_cao_bc else 'THEO DÕI'}</span>"
                    f"<b>{len(bw)}</b> bưu cục có %GTC dưới KPI từ {int(bcw_days)} ngày liên tiếp, "
                    f"<b>{n_cao_bc}</b> bưu cục mức Cao.</div>", unsafe_allow_html=True)
                bw_hien, bw_cfg = na_dash(bw.drop(columns=["_tu_ngay", "_score"]),
                                          {"%GTC ngày cuối": "%.2f%%", "%GTC 7 ngày": "%.2f%%",
                                           "%GTC 7 ngày trước": "%.2f%%", "% Gán 7 ngày": "%.2f%%"})
                chon_bc = st.dataframe(
                    vn_so(bw_hien, ("Sản lượng 7 ngày",)), width="stretch", hide_index=True,
                    on_select="rerun", selection_mode="single-row", key="tbl_bc_warn",
                    column_config={
                        "Số ngày liên tiếp dưới KPI": st.column_config.NumberColumn(format="%d ngày"),
                        "%GTC ngày cuối": st.column_config.NumberColumn(format="%.2f%%"),
                        "%GTC 7 ngày": st.column_config.NumberColumn(format="%.2f%%"),
                        "%GTC 7 ngày trước": st.column_config.NumberColumn(format="%.2f%%"),
                        "KPI": st.column_config.NumberColumn(format="%.0f%%"),
                        "% Gán 7 ngày": st.column_config.NumberColumn(format="%.2f%%"),
                        "Ngày dữ liệu cuối": st.column_config.DateColumn(format="DD/MM/YYYY"), **bw_cfg})
                dong_bc = [i for i in chon_bc.selection.rows if 0 <= i < len(bw)]
                if dong_bc:
                    r_bc = bw.iloc[dong_bc[0]]
                    ten_bc, tgt_bc, last_bc = r_bc["Bưu cục"], float(r_bc["KPI"]), r_bc["Ngày dữ liệu cuối"]
                    section(f"Chi tiết bưu cục: {ten_bc}")
                    a30 = last_bc - timedelta(days=29)
                    g_bc = sl(scope(M_GTC, ten_bc), a30, last_bc)
                    gan_bc = sl(scope(M_GAN, ten_bc), a30, last_bc)

                    # Số liệu bổ sung cho hướng dẫn 1:1
                    extra_bc: dict = {}
                    d_bc = gtc_day[gtc_day["Bưu Cục"] == ten_bc]
                    v7 = float(d_bc[d_bc["Ngày"] > last_bc - timedelta(days=7)]["Trọng Số"].sum())
                    vp = float(d_bc[(d_bc["Ngày"] <= last_bc - timedelta(days=7))
                                    & (d_bc["Ngày"] > last_bc - timedelta(days=14))]["Trọng Số"].sum())
                    if vp > 0:
                        extra_bc["vol"] = (f"sản lượng 7 ngày {fmt_int(v7)} đơn, "
                                           f"{'tăng' if v7 >= vp else 'giảm'} {abs(v7 / vp - 1) * 100:.0f}% so với 7 ngày trước")
                        extra_bc["vol_up"] = v7 > vp * 1.1
                    ca7 = sl(scope(M_CA, ten_bc), last_bc - timedelta(days=6), last_bc)
                    if not ca7.empty and "Chiều" in ca7.columns:
                        ca_r = (ca7.assign(_p=ca7["Giá Trị"].fillna(0) * ca7["Trọng Số"]).groupby("Chiều")
                                   .agg(_p=("_p", "sum"), w=("Trọng Số", "sum")))
                        ca_r = ca_r[ca_r["w"] > 0]
                        if len(ca_r) > 1:
                            ca_r["r"] = ca_r["_p"] / ca_r["w"]
                            thap = ca_r["r"].idxmin()
                            extra_bc["ca"] = f"ca có %GTC thấp nhất 7 ngày: {thap} ({ca_r.loc[thap, 'r']:.1f}%)"
                    tts7 = sl(scope(M_TTS, ten_bc), last_bc - timedelta(days=6), last_bc)
                    if not tts7.empty:
                        extra_bc["tts"] = f"%GTC TikTok 7 ngày: {wavg(tts7['Giá Trị'], tts7['Trọng Số']):.1f}%"
                    nv_bc = (hr_ov[hr_ov["Bưu cục"].map(norm) == norm(ten_bc)] if not hr_ov.empty else hr_ov)
                    if nv_bc is not None and not nv_bc.empty:
                        cao = nv_bc[nv_bc["Mức"] == "Cao"]["Nhân viên"].head(5).tolist()
                        extra_bc["staff"] = (f"{len(nv_bc)} nhân viên đang bị cảnh báo"
                                             + (f" (mức Cao: {', '.join(cao)})" if cao else ""))

                    b1, b2, b3, b4 = st.columns(4)
                    p7b, ppb = r_bc["%GTC 7 ngày"], r_bc["%GTC 7 ngày trước"]
                    co7, cop = p7b is not None and pd.notna(p7b), ppb is not None and pd.notna(ppb)
                    with b1:
                        st.markdown(metric_card("%GTC ngày cuối", f"{r_bc['%GTC ngày cuối']:.2f}%",
                                                None, "%", True, True, target=tgt_bc, actual=r_bc["%GTC ngày cuối"],
                                                ky=fmt_ky(last_bc, last_bc),
                                                spark=spark_of(scope(M_GTC, ten_bc), last_bc)),
                                    unsafe_allow_html=True)
                    with b2:
                        st.markdown(metric_card("%GTC 7 ngày", f"{p7b:.2f}%" if co7 else "—",
                                                (p7b - ppb) if co7 and cop else None, "%", True, cop,
                                                sub="so với 7 ngày trước",
                                                ky=fmt_ky(last_bc - timedelta(days=6), last_bc),
                                                spark=spark_of(scope(M_GTC, ten_bc), last_bc)), unsafe_allow_html=True)
                    with b3:
                        gb = r_bc["% Gán 7 ngày"]
                        st.markdown(metric_card("% Gán đơn 7 ngày",
                                                f"{gb:.2f}%" if gb is not None and pd.notna(gb) else "—", None,
                                                sub=f"sản lượng 7 ngày {fmt_int(r_bc['Sản lượng 7 ngày'])} đơn",
                                                ky=fmt_ky(last_bc - timedelta(days=6), last_bc),
                                                spark=spark_of(scope(M_GAN, ten_bc), last_bc)),
                                    unsafe_allow_html=True)
                    with b4:
                        st.markdown(metric_card("Ngày liên tiếp dưới KPI", f"{int(r_bc['Số ngày liên tiếp dưới KPI'])} ngày",
                                                None, sub=f"từ {pd.Timestamp(r_bc['_tu_ngay']):%d/%m} · mức {r_bc['Mức']}",
                                                accent=r_bc["Mức"] == "Cao", ky=f"Tính đến {pd.Timestamp(last_bc):%d/%m/%Y}"),
                                    unsafe_allow_html=True)
                    combo_chart(g_bc, f"Sản lượng, %GTC và % gán đơn — {ten_bc} (30 ngày)", "Sản lượng", "% GTC",
                                tgt_bc, gan_df=gan_bc)

                    section("Hướng dẫn trao đổi 1:1 với NVXL bưu cục")

                    def bc_prompt() -> str:
                        g_d, gan_d = daily(g_bc).tail(14), daily(gan_bc)
                        gan_map = dict(zip(gan_d["Ngày"], gan_d["Giá Trị"]))
                        ngay_txt = "\n".join(
                            f"  {x['Ngày']:%d/%m}: {fmt_int(x['Trọng Số'])} / {x['Giá Trị']:.1f}% / "
                            + (f"{gan_map[x['Ngày']]:.1f}%" if x["Ngày"] in gan_map else "—")
                            for _, x in g_d.iterrows())
                        return bc_1on1_prompt(r_bc, extra_bc, ngay_txt)

                    one_on_one_panel("bc", ten_bc, bc_1on1_guide(r_bc, extra_bc), bc_prompt,
                                     f"trao_doi_1_1_NVXL_{re.sub(r'[^a-z0-9]+', '_', norm(ten_bc)).strip('_')}.txt")

        with _sub_tab1[2]:
            w30 = REF_DATE - timedelta(days=29)
            section(f"Diễn biến các chỉ số vận hành — 30 ngày gần nhất ({fmt_ky(w30, REF_DATE)})")
            # Small multiples 2×2: mỗi chỉ số một ô riêng, trục phóng riêng, đường KPI riêng; nhãn chỉ ở điểm cuối,
            # cao nhất, thấp nhất và các ngày không đạt KPI (ODR ~99% và trả hàng ~6% không còn chung một trục).
            series = [("%GTC tổng", daily(sl(g_gtc, w30, REF_DATE)), COL_MAIN, t_gtc_ov, True),
                      ("%GTC TikTok", daily(sl(g_tts, w30, REF_DATE)), COL_MAIN, t_tts_ov, True),
                      ("ODR TikTok", daily(sl(g_odr, w30, REF_DATE)), COL_MAIN, t_odr_ov, True),
                      ("Tỷ lệ trả hàng (càng thấp càng tốt)", daily(sl(g_tra, w30, REF_DATE)), DANGER, t_tra_ov, False)]
            series = [x for x in series if not x[1].empty]
            # KPI theo đúng tháng của từng ngày (30 ngày có thể vắt qua 2 tháng, mỗi tháng một mốc).
            k_thang = {
                "%GTC tổng": lambda w: kpi_target([["kpi", "gtc"], ["% gtc"], ["gtc"]], 70.0,
                                                  exclude=["tts", "tiktok"], bc=bc_ov, when=w),
                "%GTC TikTok": lambda w: kpi_target([["gtc tts"], ["tts"], ["tiktok"]], 80.0, bc=bc_ov, when=w),
                "ODR TikTok": lambda w: kpi_target([["odr"]], 98.0, bc=bc_ov, when=w),
                "Tỷ lệ trả hàng (càng thấp càng tốt)": lambda w: kpi_target([["tra hang"], ["tra"]], 5.0,
                                                                            bc=bc_ov, when=w),
            }
            if series:
                fig_ov = make_subplots(rows=2, cols=2, shared_xaxes=True, vertical_spacing=0.16,
                                       horizontal_spacing=0.08, subplot_titles=[x[0] for x in series])
                for i, (name, d, color, tgt, hib) in enumerate(series):
                    r_, c_ = i // 2 + 1, i % 2 + 1
                    fig_ov.add_trace(go.Scatter(x=d["Ngày"], y=d["Giá Trị"], name=name, mode="lines+markers+text",
                                                line=dict(color=color, width=2.5), marker=dict(size=5),
                                                hovertemplate="%{x|%d/%m}<br>%{y:.2f}%<extra>" + name + "</extra>",
                                                text=key_labels(d["Giá Trị"], pct_label, tgt, hib),
                                                textposition="top center", cliponaxis=False,
                                                textfont=dict(color=color, **LABEL_FONT)), row=r_, col=c_)
                    ys = list(d["Giá Trị"])
                    if tgt:
                        _kc: dict = {}
                        kd = [_kc.setdefault((x.year, x.month), k_thang[name](x)) for x in d["Ngày"]]
                        ys += kd
                        fig_ov.add_trace(go.Scatter(x=d["Ngày"], y=kd, mode="lines+text", line_shape="hv",
                                                    line=KPI_LINE, hoverinfo="skip", showlegend=False,
                                                    text=[""] * (len(kd) - 1) + [f"{kpi_ten()} {kpi_txt(kd[-1])}%"],
                                                    textposition="bottom left",
                                                    textfont=dict(size=10, color=KPI_LINE["color"])),
                                         row=r_, col=c_)
                    rng = zoom_range(ys, True)
                    fig_ov.update_yaxes(ticksuffix="%", row=r_, col=c_, **({"range": rng} if rng else {}))
                fig_ov.update_layout(height=560, showlegend=False, margin=dict(t=60, b=60))
                fig_ov.update_annotations(font=dict(size=13, color=PRIMARY))
                plot_chart(fig_ov, ky=fmt_ky(w30, REF_DATE), width="stretch")
                if max(len(x[1]) for x in series) < 2:
                    st.caption("Mới có 1 ngày dữ liệu — biểu đồ sẽ đầy đủ khi sheet tích lũy thêm ngày.")
            else:
                note("Chưa có dữ liệu vận hành trong 30 ngày gần nhất.")

        with _sub_tab1[3]:
            ai_advisor(
                "ov", "Tổng quan",
                f"""Ngày phân tích: {REF_DATE:%d/%m/%Y}. Phạm vi: {bc_ov}.

CHỈ SỐ HÔM NAY (so với hôm trước):
- Sản lượng: {fmt_int(p_vol['n'])} đơn (hôm trước {fmt_int(p_vol['n1'])})
- %GTC tổng: {p_gtc['n']:.2f}% (hôm trước {p_gtc['n1']:.2f}%) — KPI {t_gtc_ov:.2f}%
- %GTC TikTok: {p_tts['n']:.2f}% (hôm trước {p_tts['n1']:.2f}%) — KPI {t_tts_ov:.2f}%
- ODR TikTok: {p_odr['n']:.2f}% (hôm trước {p_odr['n1']:.2f}%) — KPI {t_odr_ov:.2f}%
- Tỷ lệ trả hàng: {p_tra['n']:.2f}% (hôm trước {p_tra['n1']:.2f}%) — KPI tối đa {t_tra_ov:.2f}%

LŨY KẾ THÁNG:
- Doanh thu tháng: {fmt_money(p_dt['m'])} (tháng trước {fmt_money(p_dt['m1'])})

NHỊP TUẦN:
- %GTC tuần này {p_gtc['w']:.2f}% so với tuần trước {p_gtc['w1']:.2f}%
- %Trả hàng tuần này {p_tra['w']:.2f}% so với tuần trước {p_tra['w1']:.2f}%

CHỈ SỐ ĐANG TRƯỢT MỐC (kèm bưu cục kéo chỉ số xuống):
{chr(10).join(f"- {n} ({a:.2f}% / KPI {t:.2f}%).{re.sub('<[^>]+>', '', bc_note(n, h))}"
              for _, n, a, t, _, _, h in issues) if issues else 'không có, mọi chỉ số đạt KPI'}""")


# ═══════════════════════════════════════════════════════════════════════
# TAB 2 — VẬN HÀNH
# ═══════════════════════════════════════════════════════════════════════
if PAGE == "van_hanh":
    with st.container():
        f1, f2, f3 = st.columns([1.1, 1.5, 1.2])
        with f1:
            bc_vh = st.selectbox("Bưu cục", ALL_BC, key="bc_vh")
        with f2:
            if st.session_state.get("quick_vh") not in QUICK_OPTIONS:   # giá trị cũ "7 ngày gần nhất"
                st.session_state.pop("quick_vh", None)
            quick_vh = st.radio("Chọn nhanh", QUICK_OPTIONS, horizontal=True, key="quick_vh")
        if quick_vh == "Ngày":
            a_vh, b_vh = DEFAULT_N1, DEFAULT_N1
        elif quick_vh == "Tuần":
            a_vh, b_vh = REF_DATE - timedelta(days=REF_DATE.weekday()), REF_DATE
        else:  # "Tháng"
            a_vh, b_vh = REF_DATE.replace(day=1), REF_DATE
        with f3:
            # sync_token = lựa chọn Chọn nhanh -> đổi nút là ô ngày tự cập nhật theo.
            a_vh, b_vh = synced_range_picker("Khoảng ngày", a_vh, b_vh, "date_vh",
                                             sync_token=quick_vh)

        # Biểu đồ theo ngày: lọc 1 ngày (hoặc vài ngày) thì vẫn vẽ 7 ngày gần nhất tính đến ngày cuối,
        # nếu không biểu đồ chỉ có 1 điểm, nhìn như không có dữ liệu. Thẻ số và bảng vẫn theo đúng khoảng đã chọn.
        chart_a = a_vh if (b_vh - a_vh).days >= 6 else b_vh - timedelta(days=6)

        def cs(frame):
            return sl(scope(frame, bc_vh), chart_a, b_vh)


        t_gtc_vh = kpi_target([["kpi", "gtc"], ["% gtc"], ["gtc"]], 70.0,
                              exclude=["tts", "tiktok"], bc=bc_vh, when=b_vh)
        t_tts_vh = kpi_target([["gtc tts"], ["tts"], ["tiktok"]], 80.0, bc=bc_vh, when=b_vh)
        t_tra_vh = kpi_target([["tra hang"], ["tra"]], 5.0, bc=bc_vh, when=b_vh)

        s_gtc = sl(scope(M_GTC, bc_vh), a_vh, b_vh)
        s_tra = sl(scope(M_TRA, bc_vh), a_vh, b_vh)
        s_gtb = sl(scope(M_GTB, bc_vh), a_vh, b_vh)
        s_tts = sl(scope(M_TTS, bc_vh), a_vh, b_vh)
        s_odr = sl(scope(M_ODR, bc_vh), a_vh, b_vh)
        s_opr = sl(scope(M_OPR, bc_vh), a_vh, b_vh)
        # Mốc OPR lấy ở sheet KPI nếu có cột OPR; chưa có thì không vẽ đường mốc (không tự đặt số).
        t_opr_vh = kpi_target([["opr"]], 0.0, bc=bc_vh, when=b_vh) or None
        t_odr_vh = kpi_target([["odr"]], 98.0, bc=bc_vh, when=b_vh)
        # KPI riêng từng bưu cục cho biểu đồ "So sánh giữa bưu cục" (mỗi bưu cục một mốc).
        k_gtc_bc = lambda b: kpi_target([["kpi", "gtc"], ["% gtc"], ["gtc"]], 70.0,  # noqa: E731
                                        exclude=["tts", "tiktok"], bc=b, when=b_vh)
        k_tts_bc = lambda b: kpi_target([["gtc tts"], ["tts"], ["tiktok"]], 80.0, bc=b, when=b_vh)  # noqa: E731
        k_tra_bc = lambda b: kpi_target([["tra hang"], ["tra"]], 5.0, bc=b, when=b_vh)  # noqa: E731
        k_opr_bc = lambda b: kpi_target([["opr"]], 0.0, bc=b, when=b_vh) or None  # noqa: E731
        s_gan = sl(scope(M_GAN, bc_vh), a_vh, b_vh)
        s_gan_tts = sl(scope(M_GAN_TTS, bc_vh), a_vh, b_vh)
        s_lead = sl(scope(M_LEAD, bc_vh), a_vh, b_vh)
        s_ca = sl(scope(M_CA, bc_vh), a_vh, b_vh)

        _tabs_vh = ['GTC tổng', 'Theo ca', 'TikTok Shop', 'Trả hàng & GTB', 'Nhận định AI']
        _sub_tab2 = st.tabs(_tabs_vh, key="tabs_vh", default=goto_tab("van_hanh", _tabs_vh))
        with _sub_tab2[0]:
            # 2.1 GTC tổng
            section("Báo cáo GTC tổng")
            period_cards(scope(M_GTC, bc_vh), b_vh, "%", True, "wavg", "%GTC", target=t_gtc_vh)
            _nn = nguyen_nhan_gtc(bc_vh, min(pd.Timestamp(b_vh), REF_DATE))
            if _nn:
                st.markdown(_nn, unsafe_allow_html=True)
            cA, cB = st.columns([1.6, 1])
            with cA:
                combo_chart(cs(M_GTC), "Sản lượng, %GTC và % gán đơn theo ngày", "Sản lượng", "% GTC", t_gtc_vh,
                            gan_df=cs(M_GAN))
            with cB:
                bc_bar_chart(sl(M_GTC, a_vh, b_vh), k_gtc_bc, True, "So sánh giữa bưu cục", ky=fmt_ky(a_vh, b_vh), key="gtc")

        with _sub_tab2[1]:
            # 2.2 Sản lượng và %GTC theo ca
            section("Sản lượng và %GTC theo ca làm việc")
            lh_options = (sorted({x for x in M_CA["Chiều"].dropna().astype(str).str.strip().unique()
                                  if x and x.lower() != "nan"})
                          if "Chiều" in M_CA.columns else [])
            lh_pick = st.multiselect("Loại hàng / ca làm việc", lh_options, default=lh_options, key="lh_vh")
            def ca_daily(d):
                if lh_pick and "Chiều" in d.columns:
                    d = d[d["Chiều"].isin(lh_pick)]
                if d.empty or "Chiều" not in d.columns:
                    return pd.DataFrame()
                g = (d.assign(_p=d["Giá Trị"].fillna(0) * d["Trọng Số"])
                      .groupby(["Ngày", "Chiều"], as_index=False)
                      .agg(_p=("_p", "sum"), w=("Trọng Số", "sum")))
                g["r"] = np.where(g["w"] > 0, g["_p"] / g["w"], np.nan)
                return g

            g_ca = ca_daily(s_ca)            # ô số liệu: đúng khoảng đã chọn
            g_ca_chart = ca_daily(cs(M_CA))  # biểu đồ: ít nhất 7 ngày
            pa_ca, pb_ca = cung_ky(a_vh, b_vh)
            g_ca_ck = ca_daily(sl(scope(M_CA, bc_vh), pa_ca, pb_ca))   # cùng kỳ tháng trước, cùng bộ lọc
            ky_ck_ca = f"{pa_ca:%d/%m}–{pb_ca:%d/%m}"
            if not g_ca.empty:
                # ca / loại hàng: xanh dương, tím, hồng đậm (đều cho chữ trắng đọc rõ trong cột chồng)
                palette = [CAT[0], CAT[3], CAT[5]]

                def tong_ca(g, ca=None):
                    """(sản lượng, %GTC bình quân gia quyền) của một ca, hoặc mọi ca đã chọn khi ca=None."""
                    if g.empty:
                        return 0.0, np.nan
                    x = g if ca is None else g[g["Chiều"] == ca]
                    w = float(x["w"].sum())
                    return w, (wavg(x["r"], x["w"]) if w else np.nan)

                # Ô số liệu: %GTC từng ca so với KPI công ty (viền xanh/đỏ) và cùng kỳ tháng trước (▲▼)
                ca_list_ky = sorted(g_ca["Chiều"].unique())
                muc = [("Tất cả ca đã chọn", None)] + [(c, c) for c in ca_list_ky]
                so_cot = min(len(muc), 5)
                for i0 in range(0, len(muc), so_cot):
                    cot = st.columns(so_cot)
                    for col, (ten, ca) in zip(cot, muc[i0:i0 + so_cot]):
                        w, r = tong_ca(g_ca, ca)
                        w_ck, r_ck = tong_ca(g_ca_ck, ca)
                        if pd.notna(r_ck) and w_ck:
                            delta = r - r_ck
                            sub = f"so với cùng kỳ {ky_ck_ca} ({kpi_txt(round(r_ck, 2))}%)"
                        else:
                            delta, sub = None, f"chưa có số cùng kỳ {ky_ck_ca}"
                        ky_txt = fmt_ky(a_vh, b_vh) + f" · {fmt_int(w)} đơn"
                        if w_ck:
                            ky_txt += f" ({(w - w_ck) / w_ck * 100:+.1f}% SL)"
                        with col:
                            st.markdown(metric_card(f"%GTC · {ten}", f"{r:,.2f}%", delta, "%", True,
                                                    delta is not None, sub=sub, ky=ky_txt,
                                                    target=t_gtc_vh, actual=r), unsafe_allow_html=True)

                # So sánh từng ca: kỳ này / cùng kỳ / KPI công ty
                cE, cF = st.columns(2)
                with cE:
                    fig_ss = go.Figure()
                    nay = [tong_ca(g_ca, c)[1] for c in ca_list_ky]
                    truoc = [tong_ca(g_ca_ck, c)[1] for c in ca_list_ky]
                    fig_ss.add_trace(go.Bar(x=ca_list_ky, y=nay, name=f"Kỳ này {fmt_ky(a_vh, b_vh)}",
                                            marker_color=COL_GTC, text=[pct_label(v) if pd.notna(v) else ""
                                                                        for v in nay],
                                            textposition="inside", insidetextanchor="end",
                                            textfont=dict(color="#FFFFFF", **LABEL_FONT)))
                    fig_ss.add_trace(go.Bar(x=ca_list_ky, y=truoc, name=f"Cùng kỳ {ky_ck_ca}",
                                            marker_color=COL_PREV, text=[pct_label(v) if pd.notna(v) else ""
                                                                          for v in truoc],
                                            textposition="inside", insidetextanchor="end",
                                            textfont=dict(color="#1F2A44", **LABEL_FONT)))
                    if t_gtc_vh:
                        # Không ghi chữ trên đường KPI (đè lên nhãn số ở đỉnh cột khi cột sát KPI): tên KPI ở chú thích.
                        # layer="below": đường KPI nằm dưới cột, không gạch ngang qua nhãn số trong cột.
                        fig_ss.add_hline(y=t_gtc_vh, line_color=DANGER, line_dash="dash", layer="below")
                        fig_ss.add_trace(go.Scatter(x=[None], y=[None], mode="lines", hoverinfo="skip",
                                                    name=f"{kpi_ten()} {kpi_txt(t_gtc_vh)}%",
                                                    line=dict(color=DANGER, dash="dash")))
                    vals = [v for v in nay + truoc if pd.notna(v)] + ([t_gtc_vh] if t_gtc_vh else [])
                    fig_ss.update_layout(barmode="group", height=430, title="%GTC theo ca: kỳ này · cùng kỳ · KPI",
                                         legend=dict(orientation="h", y=-0.15))
                    # Biểu đồ CỘT phải bắt đầu từ 0: cắt trục ở 35% làm cột 51% trông chỉ bằng 1/3 cột 83%.
                    fig_ss.update_yaxes(ticksuffix="%", range=[0, min(105, max(vals) + 8) if vals else 100])
                    plot_chart(fig_ss, width="stretch")
                with cF:
                    fig_sl = go.Figure()
                    sl_nay = [tong_ca(g_ca, c)[0] for c in ca_list_ky]
                    sl_truoc = [tong_ca(g_ca_ck, c)[0] for c in ca_list_ky]
                    fig_sl.add_trace(go.Bar(x=ca_list_ky, y=sl_nay, name=f"Kỳ này {fmt_ky(a_vh, b_vh)}",
                                            marker_color=COL_GTC, text=[num_label(v) for v in sl_nay],
                                            textposition="outside", cliponaxis=False))
                    fig_sl.add_trace(go.Bar(x=ca_list_ky, y=sl_truoc, name=f"Cùng kỳ {ky_ck_ca}",
                                            marker_color=COL_PREV, text=[num_label(v) if v else ""
                                                                          for v in sl_truoc],
                                            textposition="outside", cliponaxis=False))
                    fig_sl.update_layout(barmode="group", height=430, title="Sản lượng theo ca: kỳ này · cùng kỳ",
                                         legend=dict(orientation="h", y=-0.15))
                    plot_chart(fig_sl, width="stretch")

                cC, cD = st.columns(2)
                with cC:
                    fig_ca1 = go.Figure()
                    for i, ca in enumerate(sorted(g_ca_chart["Chiều"].unique())):
                        sub_ca = g_ca_chart[g_ca_chart["Chiều"] == ca]
                        fig_ca1.add_trace(go.Bar(x=sub_ca["Ngày"], y=sub_ca["w"], name=ca,
                                                 marker_color=palette[i % len(palette)],
                                                 marker_line_width=0,
                                                 hoverinfo="x+y+name", text=point_labels(sub_ca["w"], num_label),
                                                 textposition="inside", insidetextanchor="middle",
                                                 textfont=dict(color="#FFFFFF", **LABEL_FONT)))
                    fig_ca1.update_layout(barmode="stack", title="Sản lượng theo ca từng ngày", height=430)
                    fig_ca1.update_xaxes(tickformat="%d/%m")
                    plot_chart(fig_ca1, width="stretch")
                with cD:
                    fig_ca2 = go.Figure()
                    ca_list = sorted(g_ca_chart["Chiều"].unique())
                    pos_ca = label_layout([g_ca_chart.loc[g_ca_chart["Chiều"] == ca, "r"] for ca in ca_list])
                    for i, ca in enumerate(ca_list):
                        sub_ca = g_ca_chart[g_ca_chart["Chiều"] == ca]
                        fig_ca2.add_trace(go.Scatter(x=sub_ca["Ngày"], y=sub_ca["r"], name=ca,
                                                     mode="lines+markers+text",
                                                     line=dict(color=palette[i % len(palette)], width=3),
                                                     marker=dict(size=6), hoverinfo="x+y+name",
                                                     text=key_labels(sub_ca["r"], pct_label),
                                                     textposition=pos_ca[i][0], cliponaxis=False,
                                                     textfont=dict(color=palette[i % len(palette)],
                                                                   **LABEL_FONT)))
                    if t_gtc_vh:
                        fig_ca2.add_hline(y=t_gtc_vh, line_color=DANGER, line_dash="dash",
                                          annotation_text=f"{kpi_ten()} {kpi_txt(t_gtc_vh)}%",
                                          annotation_position="bottom right")
                    fig_ca2.update_layout(title="%GTC theo ca từng ngày", height=430)
                    fig_ca2.update_yaxes(ticksuffix="%")
                    fig_ca2.update_xaxes(tickformat="%d/%m")
                    plot_chart(fig_ca2, width="stretch")
            else:
                note("Chưa đọc được cột ca hoặc loại hàng trong sheet Sản lượng theo ca.")

        with _sub_tab2[2]:
            # 2.3 GTC TTS
            section("GTC TikTok Shop")
            period_cards(scope(M_TTS, bc_vh), b_vh, "%", True, "wavg", "%GTC TTS", target=t_tts_vh)
            cG, cH = st.columns([1.6, 1])
            with cG:
                combo_chart(cs(M_TTS), "Sản lượng, %GTC và % gán đơn TikTok Shop", "Sản lượng TTS", "% GTC TTS",
                            t_tts_vh, gan_df=cs(M_GAN_TTS))
            with cH:
                bc_bar_chart(sl(M_TTS, a_vh, b_vh), k_tts_bc, True, "So sánh giữa bưu cục", ky=fmt_ky(a_vh, b_vh), key="tts")

            # 2.4 ODR TTS
            section("ODR TikTok Shop — cam kết giao đúng hạn với sàn")
            period_cards(scope(M_ODR, bc_vh), b_vh, "%", True, "wavg", "ODR", target=t_odr_vh)
            line_chart(cs(M_ODR), "Tỷ lệ ODR theo ngày", COL_MAIN, "%", t_odr_vh)

            # 2.4b OPR TTS
            section("OPR TikTok Shop — lấy hàng đúng hạn")
            period_cards(scope(M_OPR, bc_vh), b_vh, "%", True, "wavg", "OPR", target=t_opr_vh)
            cO, cP = st.columns([1.6, 1])
            with cO:
                combo_chart(cs(M_OPR), "Đơn lấy thành công và %OPR TikTok Shop", "Đơn lấy thành công", "% OPR",
                            t_opr_vh, max_labels=9)
            with cP:
                bc_bar_chart(sl(M_OPR, a_vh, b_vh), k_opr_bc, True, "So sánh giữa bưu cục", ky=fmt_ky(a_vh, b_vh), key="opr")

        with _sub_tab2[3]:
            # 2.5 Trả hàng
            section("Tỷ lệ trả hàng (càng thấp càng tốt)")
            period_cards(scope(M_TRA, bc_vh), b_vh, "%", False, "wavg", "%Trả hàng", target=t_tra_vh)
            cE, cF = st.columns([1.6, 1])
            with cE:
                line_chart(cs(M_TRA), "Tỷ lệ trả hàng theo ngày", DANGER, "%", t_tra_vh, hib=False)
            with cF:
                bc_bar_chart(sl(M_TRA, a_vh, b_vh), k_tra_bc, False, "So sánh giữa bưu cục", ky=fmt_ky(a_vh, b_vh), key="tra")

            # 2.6 GTB thu tiền
            section("Tỷ lệ GTB — giao thất bại nhưng thu được tiền")
            period_cards(scope(M_GTB, bc_vh), b_vh, "%", True, "wavg", "%GTB",
                         target=kpi_target([["gtb"]], 0.0, bc=bc_vh, when=b_vh) or None)
            cQ, cR = st.columns([1.6, 1])
            with cQ:
                line_chart(cs(M_GTB), "Tỷ lệ GTB thu tiền theo ngày", SUCCESS, "%")
            with cR:
                bc_bar_chart(sl(M_GTB, a_vh, b_vh), None, True, "So sánh giữa bưu cục", ky=fmt_ky(a_vh, b_vh))

        with _sub_tab2[4]:
            def _w(d):
                return wavg(d["Giá Trị"], d["Trọng Số"]) if d is not None and not d.empty else 0.0

            ai_advisor(
                "vh", "Vận hành",
                f"""Khoảng ngày: {a_vh:%d/%m/%Y} – {b_vh:%d/%m/%Y}. Bưu cục: {bc_vh}.
Loại hàng đang lọc: {', '.join(lh_pick) if lh_pick else 'tất cả'}.

BÌNH QUÂN TRONG KHOẢNG ĐÃ LỌC:
- %GTC tổng: {_w(s_gtc):.2f}% (KPI {t_gtc_vh:.2f}%)
- %Trả hàng: {_w(s_tra):.2f}% (KPI tối đa {t_tra_vh:.2f}%)
- %GTB thu tiền: {_w(s_gtb):.2f}%
- %GTC TikTok: {_w(s_tts):.2f}% (KPI {t_tts_vh:.2f}%)
- ODR TikTok: {_w(s_odr):.2f}% (KPI {t_odr_vh:.2f}%)
- OPR TikTok (lấy hàng đúng hạn): {_w(s_opr):.2f}%{f" (KPI {t_opr_vh:.2f}%)" if t_opr_vh else ""}
- Tỷ lệ gán: {_w(s_gan):.2f}%
- Leadtime bình quân: {s_lead['Giá Trị'].mean() if not s_lead.empty else 0:.2f} giờ
- Tổng sản lượng: {fmt_int(s_gtc['Trọng Số'].sum() if not s_gtc.empty else 0)} đơn""")


# ═══════════════════════════════════════════════════════════════════════
# TAB 3 — KINH DOANH
# ═══════════════════════════════════════════════════════════════════════
if PAGE == "kinh_doanh":
    with st.container():
        k1, k3, k4 = st.columns([1.1, 1.7, 1.3])
        with k1:
            bc_kd = st.selectbox("Bưu cục", ALL_BC, key="bc_kd")
        with k3:
            if st.session_state.get("quick_kd") not in QUICK_OPTIONS:   # giá trị cũ "7 ngày gần nhất"
                st.session_state.pop("quick_kd", None)
            quick_kd = st.radio("Chọn nhanh", QUICK_OPTIONS, horizontal=True, key="quick_kd")
        if quick_kd == "Ngày":
            a_kd, b_kd = DEFAULT_N1, DEFAULT_N1
        elif quick_kd == "Tuần":
            a_kd, b_kd = REF_DATE - timedelta(days=REF_DATE.weekday()), REF_DATE
        else:  # "Tháng"
            a_kd, b_kd = REF_DATE.replace(day=1), REF_DATE
        with k4:
            a_kd, b_kd = synced_range_picker("Khoảng ngày", a_kd, b_kd, "date_kd",
                                             sync_token=quick_kd)

        dt_scope = scope(M_DT, bc_kd)

        # Sheet doanh thu dùng cột "Vùng" (ví dụ TTB) chứ không phải bưu cục, nên khi
        # lọc theo một bưu cục cụ thể sẽ không khớp dòng nào. Nói rõ thay vì hiện số 0.
        if not M_DT.empty and dt_scope.empty:
            don_vi = ", ".join(M_DT["Bưu Cục"].dropna().astype(str).unique()[:5])
            st.warning(
                f"Sheet doanh thu không có dòng nào thuộc **{bc_kd}**. Sheet này ghi theo đơn vị: "
                f"**{don_vi}** — đây là cấp vùng, không phải cấp bưu cục. "
                "Chọn phạm vi *Tất cả* để xem đúng số, hoặc bổ sung cột Bưu cục vào sheet.",
                icon="⚠️")
        elif M_DT.empty:
            st.warning("Chưa đọc được sheet doanh thu. Kiểm tra lại link và quyền chia sẻ của sheet "
                       "doanh thu.", icon="⚠️")
        else:
            dt_max = dt_scope["Ngày"].max()
            if pd.notna(dt_max) and dt_max.to_period("M") != REF_DATE.to_period("M"):
                st.warning(
                    f"Sheet doanh thu mới có dữ liệu đến **{dt_max:%d/%m/%Y}**, trong khi ngày phân "
                    f"tích là **{REF_DATE:%d/%m/%Y}**. Vì vậy con số 'lũy kế tháng này' đang bằng 0. "
                    "Cập nhật sheet doanh thu là hết.", icon="⚠️")

        _tabs_kd = ['Doanh thu', 'Khách hàng', 'Nhận định AI']
        _sub_tab3 = st.tabs(_tabs_kd, key="tabs_kd", default=goto_tab("kinh_doanh", _tabs_kd))
        with _sub_tab3[0]:
            section("Doanh thu — so sánh N-1, W-1, M-1")
            p_kd = period_cards(dt_scope, b_kd, "đ", True, "sum", "Doanh thu")

            section("Tiến độ doanh thu tháng so với KPI")
            kpi_dt_sheet = kpi_target([["doanh thu"]], 0.0, bc=bc_kd, when=b_kd)
            # Mục tiêu cố định, chỉ hiển thị (không cho chỉnh trên dashboard); muốn đổi thì sửa sheet KPI.
            target_dt = kpi_dt_sheet if kpi_dt_sheet > 0 else 71_000_000.0

            d1, d2 = st.columns([1, 2.2])
            with d1:
                st.markdown(metric_card("Mục tiêu doanh thu tháng (VNĐ)", fmt_money(target_dt), None,
                                        sub="theo sheet KPI" if kpi_dt_sheet > 0 else "KPI mặc định",
                                        ky=f"Tháng {b_kd:%m/%Y}"),
                            unsafe_allow_html=True)

            # Tiến độ tính theo tháng chứa ngày cuối của bộ lọc (khớp ô "Tháng" ở trên).
            m_start = b_kd.replace(day=1)
            days_done = max((b_kd - m_start).days + 1, 1)
            days_total = month_end(m_start).day
            forecast_dt = p_kd["m"] / days_done * days_total

            with d2:
                e1, e2, e3 = st.columns(3)
                with e1:
                    # % hoàn thành mục tiêu so với % thời gian đã qua: biết ngay có kịp về đích không
                    ht = p_kd["m"] / target_dt * 100 if target_dt else 0.0
                    tg = days_done / days_total * 100
                    kip = ht >= tg      # % hoàn thành theo kịp % thời gian đã qua thì xanh, chậm hơn thì đỏ
                    html = metric_card("Lũy kế tháng (VNĐ)", fmt_money(p_kd["m"]), None, "đ",
                                       sub=f"đạt {ht:.1f}% mục tiêu · thời gian đã qua {tg:.0f}% "
                                           f"({days_done}/{days_total} ngày) · {'kịp tiến độ' if kip else 'chậm tiến độ'}",
                                       ky=fmt_ky(m_start, b_kd), spark=spark_of(dt_scope, b_kd, "sum"))
                    k = "ok" if kip else "bad"
                    st.markdown(html.replace("class='metric-card ", f"class='metric-card {k} ", 1)
                                    .replace("class='m-value ", f"class='m-value {k} ", 1), unsafe_allow_html=True)
                with e2:
                    st.markdown(metric_card("Dự kiến cuối tháng (VNĐ)", fmt_money(forecast_dt), None,
                                            sub="theo tốc độ hiện tại", accent=True,
                                            ky=f"Đến {month_end(m_start):%d/%m/%Y}"),
                                unsafe_allow_html=True)
                with e3:
                    chenh = forecast_dt - target_dt
                    tl = forecast_dt / target_dt * 100 if target_dt else 0.0
                    if chenh >= 0:      # dự kiến vượt: không ghi "Còn thiếu 0 đ" gây hiểu nhầm
                        html = metric_card("Dự kiến vượt mục tiêu (VNĐ)", "+" + fmt_money(chenh), None,
                                           sub=f"dự kiến đạt {tl:.0f}% mục tiêu nếu giữ nguyên tốc độ",
                                           ky=f"Tháng {b_kd:%m/%Y}")
                        html = html.replace("class='metric-card ", "class='metric-card ok ", 1) \
                                   .replace("class='m-value ", "class='m-value ok ", 1)
                    else:
                        html = metric_card("Còn thiếu so với mục tiêu (VNĐ)", fmt_money(-chenh), None,
                                           sub=f"dự kiến chỉ đạt {tl:.0f}% mục tiêu nếu giữ nguyên tốc độ",
                                           ky=f"Tháng {b_kd:%m/%Y}")
                        html = html.replace("class='metric-card ", "class='metric-card bad ", 1) \
                                   .replace("class='m-value ", "class='m-value bad ", 1)
                    st.markdown(html, unsafe_allow_html=True)

            section("Biểu đồ doanh thu theo ngày")
            # Lọc 1 ngày / vài ngày thì biểu đồ vẫn vẽ 7 ngày gần nhất để thấy diễn biến.
            kd_chart_a = a_kd if (b_kd - a_kd).days >= 6 else b_kd - timedelta(days=6)
            d_kd_range = sl(dt_scope, kd_chart_a, b_kd)
            if not d_kd_range.empty:
                # Vẽ theo từng ngày trong khoảng đã lọc. Khoảng ngày do bộ lọc "Chọn nhanh"
                # quyết định nên không cần thêm ô "Gộp theo" nữa.
                plot_kd = d_kd_range.groupby("Ngày", as_index=False)["Giá Trị"].sum()
                # Mốc tham chiếu: mục tiêu tháng chia đều cho số ngày trong tháng; cột thấp hơn mốc tô nhạt đỏ.
                muc_ngay = target_dt / days_total if target_dt else 0.0
                mau_kd = [COL_MAIN if (not muc_ngay or v >= muc_ngay) else "#E8A1A8" for v in plot_kd["Giá Trị"]]
                fig_kd = px.bar(plot_kd, x="Ngày", y="Giá Trị", title="Doanh thu theo ngày")
                fig_kd.update_traces(marker_color=mau_kd, marker_line_width=0,
                                     text=point_labels(plot_kd["Giá Trị"], money_label),
                                     textposition="outside", cliponaxis=False,
                                     textfont=dict(color=TEXT, **LABEL_FONT),
                                     hovertemplate="%{x|%d/%m/%Y}<br>%{y:,.0f} đ<extra></extra>")
                if muc_ngay:
                    fig_kd.add_hline(y=muc_ngay, line_dash="dash", line_color=KPI_LINE["color"], line_width=1.5,
                                     annotation_text=f"Mục tiêu/ngày {money_label(muc_ngay)}",
                                     annotation_position="top left", annotation_bgcolor="rgba(255,255,255,0.9)",
                                     annotation_yshift=4,
                                     annotation_font=dict(size=11, color=KPI_LINE["color"]))
                fig_kd.update_xaxes(tickformat="%d/%m", title_text=None)
                y_top = float(max(plot_kd["Giá Trị"].max(), muc_ngay)) * 1.25
                tv = list(np.linspace(0, y_top, 5))
                # trục tiền ghi kiểu Việt Nam ("2,5 tr đ"), không ghi 2,500,000
                fig_kd.update_yaxes(range=[0, y_top], tickvals=tv, ticktext=[money_label(v) for v in tv],
                                    title_text="Doanh thu")
                fig_kd.update_layout(height=380, showlegend=False, margin=dict(t=90, b=70))
                plot_chart(fig_kd, width="stretch")
            else:
                note("Chưa có doanh thu trong khoảng đã chọn.")

        with _sub_tab3[1]:
            section("Phễu tiếp xúc khách hàng mới")
            pheu_df = DF_PHEU.copy()
            pheu_khong_bc = False
            if not pheu_df.empty and bc_kd != "Tất cả":
                loc = (pheu_df[pheu_df["Bưu Cục"].map(norm) == norm(bc_kd)] if "Bưu Cục" in pheu_df.columns
                       else pheu_df.iloc[0:0])
                pheu_khong_bc = loc.empty      # sheet phễu không ghi bưu cục -> báo đúng lý do
                pheu_df = loc
            status_col = pick_col(DF_PHEU, [["trang thai"]])
            if pheu_khong_bc:
                note(f"Sheet phễu khách hàng chưa ghi bưu cục {bc_kd}. Chọn bưu cục 'Tất cả' để xem phễu.")

            fA, fB = st.columns([1, 1.2])
            with fA:
                if not pheu_df.empty and status_col:
                    cnt = (pheu_df.groupby(status_col).size().reset_index(name="Số lượng")
                           .sort_values("Số lượng", ascending=False))
                    top = float(cnt["Số lượng"].max()) or 1.0
                    labels = [f"{st_} · {fmt_int(n)} ({n / top:.0%})"
                              for st_, n in zip(cnt[status_col], cnt["Số lượng"])]
                    fig_funnel = go.Figure(go.Funnel(
                        y=labels, x=cnt["Số lượng"], textinfo="none",
                        # phễu: một tông xanh từ đậm (bước đầu) tới nhạt (bước sau)
                        marker=dict(color=(["#005A8C", "#0077B6", "#3D96CC", "#7DB8DE", "#B5D6EC"]
                                           + ["#B5D6EC"] * max(0, len(cnt) - 5))[:len(cnt)]),
                        connector=dict(line=dict(color=LINE, width=1))))
                    fig_funnel.update_yaxes(tickfont=dict(size=12))
                    fig_funnel.update_layout(title="Phễu trạng thái khách hàng", height=380, funnelgap=0.12, margin=dict(l=20, r=20),
                                             showlegend=False,
                                             hovermode="closest")
                    plot_chart(fig_funnel, width="stretch")
                elif not pheu_khong_bc:
                    note("Chưa đọc được cột Trạng thái trong sheet phễu khách hàng.")
            with fB:
                if not pheu_df.empty and status_col:
                    cnt = (pheu_df.groupby(status_col).size().reset_index(name="Số lượng")
                           .sort_values("Số lượng", ascending=False))
                    st.dataframe(cnt, width="stretch", hide_index=True,
                                 height=min(38 + 35 * len(cnt) + 3, 460))   # vừa đủ số dòng, không thừa dòng trống
                    st.markdown(metric_card("Tổng khách trong phễu", f"{fmt_int(len(pheu_df))}", None,
                                            sub="tất cả trạng thái"), unsafe_allow_html=True)
                else:
                    note("Không có dữ liệu phễu.")

            section("Danh sách khách hàng tiềm năng")
            # Lấy sheet nào CÓ cột Trạng thái: sheet Khách hàng mới không có cột này, sheet phễu thì có.
            kh_src = next((f for f in (DF_KHM, pheu_df) if not f.empty and pick_col(f, [["trang thai"]])), pheu_df)
            kh_status = pick_col(kh_src, [["trang thai"]])
            if not kh_src.empty and kh_status:
                tn = kh_src[kh_src[kh_status].astype(str).map(lambda x: "tiem nang" in norm(x))]
                if not tn.empty:
                    drop_cols = [c for c in tn.columns if tn[c].isna().all()]
                    tn_show = tn.drop(columns=drop_cols)
                    st.markdown(metric_card("Khách hàng tiềm năng chờ chốt", f"{fmt_int(len(tn_show))}",
                                            None, accent=True, sub="đang trong danh sách"),
                                unsafe_allow_html=True)
                    # Ô chữ để trống (vd. khách chưa có SĐT) thì để trống, không để st.dataframe ghi "None".
                    _txt = tn_show.select_dtypes(include="object").columns
                    _tn = tn_show.assign(**{c: tn_show[c].fillna("") for c in _txt})
                    st.dataframe(vn_so(_tn, [c for c in _tn.columns if pd.api.types.is_float_dtype(_tn[c])]),
                                 width="stretch", hide_index=True, height=340)
                    st.download_button("TẢI CSV DANH SÁCH",
                                       tn_show.to_csv(index=False).encode("utf-8-sig"),
                                       "khach_hang_tiem_nang.csv", "text/csv", key="dl_tn", on_click="ignore")
                else:
                    note("Không có dòng nào ở trạng thái 'Khách hàng tiềm năng'.")
            elif not pheu_khong_bc:
                note("Cần cột Trạng thái trong sheet Khách hàng mới hoặc sheet phễu để lọc danh sách tiềm năng.")

            section(f"Khách hàng mới · {fmt_ky(a_kd, b_kd)}")
            khm = DF_KHM
            if not khm.empty and "Ngày" in khm.columns:
                khm = khm[(khm["Ngày"] >= a_kd) & (khm["Ngày"] <= b_kd)]
            if not khm.empty and "Bưu Cục" in khm.columns and bc_kd != "Tất cả":
                khm = khm[khm["Bưu Cục"].map(norm) == norm(bc_kd)]
            if khm.empty:
                note("Không có khách hàng mới trong khoảng ngày đã chọn.")
            else:
                khm = khm.drop(columns=[c for c in khm.columns if khm[c].isna().all()])
                _txt = khm.select_dtypes(include="object").columns
                st.dataframe(khm.assign(**{c: khm[c].fillna("") for c in _txt}),
                             width="stretch", hide_index=True, height=min(72 + 36 * len(khm), 400),
                             column_config={"Ngày": st.column_config.DateColumn(format="DD/MM/YYYY")})

        with _sub_tab3[2]:
            ai_advisor(
                "kd", "Kinh doanh",
                f"""Khoảng ngày: {a_kd:%d/%m/%Y} – {b_kd:%d/%m/%Y}. Bưu cục: {bc_kd}.

DOANH THU:
- Hôm qua: {fmt_money(p_kd['n'])} (hôm kia {fmt_money(p_kd['n1'])})
- Tuần này: {fmt_money(p_kd['w'])} (tuần trước {fmt_money(p_kd['w1'])})
- Lũy kế tháng: {fmt_money(p_kd['m'])} (tháng trước {fmt_money(p_kd['m1'])})

TIẾN ĐỘ THÁNG:
- Mục tiêu tháng: {fmt_money(target_dt)}
- Đã qua {days_done}/{days_total} ngày
- Dự phóng cuối tháng: {fmt_money(forecast_dt)}
- {"Dự kiến vượt mục tiêu" if forecast_dt >= target_dt else "Còn thiếu so với mục tiêu"}: {fmt_money(abs(target_dt - forecast_dt))} (dự kiến đạt {forecast_dt / target_dt * 100 if target_dt else 0:.0f}% mục tiêu)

KHÁCH HÀNG: {len(pheu_df) if not pheu_df.empty else 0} khách trong phễu.""")


# ═══════════════════════════════════════════════════════════════════════
# TAB 8 — CẢNH BÁO NHÂN SỰ
# ═══════════════════════════════════════════════════════════════════════
if PAGE == "canh_bao_ns":
    with st.container():
        with st.columns([1.1, 2.9])[0]:
            bc_hr = st.selectbox("Bưu cục", ALL_BC, key="bc_hr")
        section("Cảnh báo nhân sự")
        with st.expander("Chỉnh ngưỡng cảnh báo nhân sự"):
            h1, h2, h3, h4, h5 = st.columns(5)
            with h1:
                hr_low = st.number_input("%GTC thấp dưới (%)", 0.0, 100.0, HR_DEFAULTS["low"], 1.0,
                                         key="hr_low")
            with h2:
                hr_streak = st.number_input("…số ngày liền", 2, 14, HR_DEFAULTS["streak"], 1, key="hr_streak")
            with h3:
                hr_drop = st.number_input("%GTC giảm từ (điểm)", 1.0, 50.0, HR_DEFAULTS["drop"], 1.0,
                                          key="hr_drop")
            with h4:
                hr_absent = st.number_input("Vắng từ (ngày)", 1, HR_QUIT_DAYS - 1, HR_DEFAULTS["absent"], 1,
                                            key="hr_absent")
            with h5:
                hr_ratio = st.number_input("Gán dưới (% trung vị BC)", 5, 100, HR_DEFAULTS["ratio"], 5,
                                           key="hr_ratio")

        hr_day = hr_daily(DF_NSGTC)
        if bc_hr != "Tất cả" and not hr_day.empty:
            hr_day = hr_day[hr_day["Bưu cục"].map(norm) == norm(bc_hr)]
        if hr_day.empty:
            note("Chưa có dữ liệu Năng suất nhân viên cho phạm vi này.")
        else:
            hr_ref = hr_day["Ngày"].max()
            hr_a = hr_ref - timedelta(days=6)
            hr = hr_warnings(hr_day, hr_ref, hr_low, int(hr_streak), hr_drop, int(hr_absent), hr_ratio)
            n_flag = {k: int(hr["_flags"].map(lambda f, k=k: k in f.split("|")).sum()) if not hr.empty else 0
                      for k in HR_FLAG_COLORS}
            k1, k2, k3, k4 = st.columns(4)
            for col_, k, ttl, sub in (
                    (k1, "low", "%GTC thấp liên tiếp", f"dưới {hr_low:g}% từ {int(hr_streak)} ngày liền"),
                    (k2, "drop", "%GTC giảm mạnh", f"giảm từ {hr_drop:g} điểm so 7 ngày trước"),
                    (k3, "absent", "Vắng / không có đơn",
                     f"{int(hr_absent)}–{HR_QUIT_DAYS - 1} ngày không có đơn"),
                    (k4, "gan", "Sản lượng gán thấp", f"dưới {hr_ratio}% trung vị bưu cục")):
                with col_:
                    st.markdown(metric_card(ttl, f"{n_flag[k]} người", None, sub=sub,
                                            accent=n_flag[k] > 0, ky=f"Tính đến {hr_ref:%d/%m/%Y}"),
                                unsafe_allow_html=True)
            if hr.empty:
                st.markdown(
                    "<div class='ghn-alert ok'><span class='a-tag tag-ok'>ỔN ĐỊNH</span>"
                    "Không có nhân viên nào chạm ngưỡng cảnh báo.</div>", unsafe_allow_html=True)
            else:
                _sub_tab8 = st.tabs(['Danh sách & trao đổi 1:1', 'Ảnh & gửi thông báo'],
                                    key="tabs_hr")
                with _sub_tab8[0]:
                    n_cao = int((hr["Mức"] == "Cao").sum())
                    st.markdown(
                        f"<div class='ghn-alert {'danger' if n_cao else ''}'>"
                        f"<span class='a-tag {'tag-danger' if n_cao else 'tag-warn'}'>"
                        f"{'CẦN XỬ LÝ' if n_cao else 'THEO DÕI'}</span>"
                        f"<b>{len(hr)}</b> nhân viên cần chú ý, trong đó <b>{n_cao}</b> người mức Cao "
                        f"(nhiều cảnh báo cùng lúc hoặc lệch nặng).</div>", unsafe_allow_html=True)
                    # Khóa không bắt đầu bằng "hr_": bảng có chọn dòng không cho gán lại giá trị qua session_state.
                    hr_hien, hr_cfg = na_dash(hr.drop(columns=["_tags", "_flags", "_score", "_ma"]),
                                              {"%GTC 7 ngày": "%.2f%%", "%GTC 7 ngày trước": "%.2f%%",
                                               "Gán TB/ngày": "%.0f"})
                    chon = st.dataframe(
                        hr_hien, width="stretch", hide_index=True,
                        on_select="rerun", selection_mode="single-row", key="tbl_hr_staff",
                        column_config={
                            "%GTC 7 ngày": st.column_config.NumberColumn(format="%.2f%%"),
                            "%GTC 7 ngày trước": st.column_config.NumberColumn(format="%.2f%%"),
                            "Gán TB/ngày": st.column_config.NumberColumn(format="%.0f"),
                            "Ngày làm cuối": st.column_config.DateColumn(format="DD/MM/YYYY"),
                            "Cảnh báo": st.column_config.TextColumn(width="large"), **hr_cfg})
                    dong = [i for i in chon.selection.rows if 0 <= i < len(hr)]
                    if dong:
                        r_nv = hr.iloc[dong[0]]
                        section(f"Chi tiết: {r_nv['Nhân viên']}")
                        fig_nv, d_nv = hr_staff_chart(hr_day, r_nv["_ma"], hr_ref, hr_low)
                        co_lam = d_nv[d_nv["Gán"] > 0]
                        m1, m2, m3, m5, m4 = st.columns(5)
                        p7, p_prev = r_nv["%GTC 7 ngày"], r_nv["%GTC 7 ngày trước"]
                        co_p7, co_prev = p7 is not None and pd.notna(p7), p_prev is not None and pd.notna(p_prev)
                        with m1:
                            st.markdown(metric_card("%GTC 7 ngày", f"{p7:.2f}%" if co_p7 else "—",
                                                    (p7 - p_prev) if co_p7 and co_prev else None, "%", True,
                                                    co_prev, sub="so với 7 ngày trước",
                                                    ky=fmt_ky(hr_ref - timedelta(days=6), hr_ref),
                                                    spark=spark_by_day(d_nv.set_index("Ngày")["r"])),
                                        unsafe_allow_html=True)
                        with m2:
                            tong_gan = float(co_lam["Gán"].sum())
                            st.markdown(metric_card("%GTC 30 ngày",
                                                    f"{co_lam['GTC'].sum() / tong_gan * 100:.2f}%" if tong_gan else "—",
                                                    None, sub=f"{fmt_int(co_lam['GTC'].sum())}/{fmt_int(tong_gan)} đơn",
                                                    ky=fmt_ky(hr_ref - timedelta(days=29), hr_ref),
                                                    spark=spark_by_day(d_nv.set_index("Ngày")["r"])),
                                        unsafe_allow_html=True)
                        with m3:
                            st.markdown(metric_card("Ngày có đơn (30 ngày)", f"{len(co_lam)} ngày", None,
                                                    sub=f"làm gần nhất {pd.Timestamp(r_nv['Ngày làm cuối']):%d/%m}",
                                                    ky=fmt_ky(hr_ref - timedelta(days=29), hr_ref)),
                                        unsafe_allow_html=True)
                        with m5:
                            l30 = (d_nv.set_index("Ngày")["Lương"].dropna() if "Lương" in d_nv
                                   else pd.Series(dtype=float))
                            st.markdown(metric_card("Lương 30 ngày (VNĐ)", fmt_money(l30.sum()) if len(l30) else "—",
                                                    None, "đ",
                                                    sub=(f"TB {fmt_money(l30.mean())}/ngày · {len(l30)} ngày có lương"
                                                         if len(l30) else "chưa có số trong sheet Lương"),
                                                    ky=fmt_ky(hr_ref - timedelta(days=29), hr_ref),
                                                    spark=spark_by_day(l30) if len(l30) else None, spark_fmt="%d/%m"),
                                        unsafe_allow_html=True)
                        with m4:
                            st.markdown(metric_card("Mức cảnh báo", str(r_nv["Mức"]), None,
                                                    sub=r_nv["_tags"].replace("|", " · "), accent=r_nv["Mức"] == "Cao",
                                                    ky=f"Tính đến {hr_ref:%d/%m/%Y}"),
                                        unsafe_allow_html=True)
                        plot_chart(fig_nv, width="stretch", key="chart_hr_staff")

                        section("Hướng dẫn NVXL trao đổi 1:1")
                        def hr_prompt() -> str:
                            ngay_txt = "\n".join(
                                (f"  {x['Ngày']:%d/%m}: {int(x['Gán'])} / {int(x['GTC'])} / {x['r']:.1f}%"
                                 if x["Gán"] > 0 else f"  {x['Ngày']:%d/%m}: không có đơn")
                                + (f" · lương {fmt_money(x['Lương'])}" if pd.notna(x.get("Lương")) else "")
                                for _, x in d_nv.tail(14).iterrows())
                            return hr_1on1_prompt(r_nv, hr_low, ngay_txt)

                        one_on_one_panel("hr", r_nv["_ma"], hr_1on1_guide(r_nv, hr_low), hr_prompt,
                                         f"trao_doi_1_1_{r_nv['_ma']}.txt")

                with _sub_tab8[1]:
                    hr_nguong = (f"%GTC dưới {hr_low:g}% từ {int(hr_streak)} ngày liền; giảm từ {hr_drop:g} điểm; "
                                 f"vắng {int(hr_absent)}–{HR_QUIT_DAYS - 1} ngày; gán dưới {hr_ratio}% trung vị bưu cục")

                    def hr_png() -> bytes:
                        """Vẽ ảnh danh sách cảnh báo — chỉ chạy khi bấm tải, xem trước hoặc gửi."""
                        return render_hr_image(
                            hr[["Mức", "Nhân viên", "Bưu cục", "%GTC 7 ngày", "_tags", "_flags"]],
                            "CẢNH BÁO NHÂN SỰ",
                            f"7 ngày {hr_a:%d/%m} – {hr_ref:%d/%m/%Y}  ·  Bưu cục: {bc_hr}",
                            f"{len(hr)} nhân viên cần chú ý ({n_cao} mức Cao)  ·  "
                            f"Dữ liệu năng suất đến {hr_ref:%d/%m/%Y}",
                            "Ngưỡng: " + hr_nguong)

                    hb1, hb2 = st.columns(2, vertical_alignment="bottom")
                    with hb1:
                        st.download_button("TẢI ẢNH CẢNH BÁO NHÂN SỰ", hr_png,
                                           f"canh_bao_nhan_su_{hr_ref:%Y%m%d}.png", "image/png",
                                           key="dl_hr_img", width="stretch", on_click="ignore")
                    with hb2:
                        dang_xem = st.session_state.get("show_hr_preview", False)
                        st.button("ẨN ẢNH XEM TRƯỚC" if dang_xem else "XEM TRƯỚC ẢNH CẢNH BÁO",
                                  key="btn_hr_preview", width="stretch",
                                  on_click=lambda: st.session_state.update(
                                      show_hr_preview=not st.session_state.get("show_hr_preview", False)))
                    if st.session_state.get("show_hr_preview", False):
                        with st.spinner("Đang vẽ ảnh..."):
                            st.image(hr_png(), width="stretch")

                    st.markdown("**Thông báo cảnh báo gửi quản lý bưu cục (Telegram / GTalk)**")
                    st.session_state.setdefault("hr_msg", "")
                    hr_ctx = f"{hr_ref:%Y%m%d}|{bc_hr}|{hr_nguong}|{len(hr)}|{n_cao}"
                    if st.button("AI VIẾT THÔNG BÁO CẢNH BÁO NHÂN SỰ", key="btn_ai_hr_notice", width="stretch"):
                        cao_txt, nhom_txt = hr_notice_data(hr)
                        tg_mo_ta, _ = describe_period(hr_a, hr_ref)
                        with st.spinner("AI đang soạn thông báo..."):
                            ok_ai, ai_text = ask_ai_checked(hr_notice_prompt(
                                tg_mo_ta, f"{hr_ref:%d/%m/%Y}",
                                "toàn bộ các bưu cục" if bc_hr == "Tất cả" else f"bưu cục {bc_hr}",
                                hr_nguong, cao_txt, nhom_txt, len(hr), n_cao,
                                f"17h ngày {TODAY_VN + timedelta(days=1):%d/%m/%Y}"), quick=True)
                        if ok_ai:
                            st.session_state["hr_msg"] = clean_tele_text(ai_text)
                            st.session_state["hr_msg_ctx"] = hr_ctx
                        else:
                            st.error(ai_text)
                    notice_send_panel("hr", hr_ctx, "AI VIẾT THÔNG BÁO CẢNH BÁO NHÂN SỰ", bc_hr, hr_png,
                                      f"canh_bao_nhan_su_{hr_ref:%Y%m%d}.png")


# ═══════════════════════════════════════════════════════════════════════
# TAB 4 — NĂNG SUẤT VÀ LƯƠNG
# ═══════════════════════════════════════════════════════════════════════
def ca_khung(d: pd.DataFrame, c_tong: str, c_gtc: str, ca: str | None, kieu: str) -> pd.DataFrame:
    """Khung theo ngày (Ngày | Bưu Cục | Giá Trị | Trọng Số) của sheet theo ca để dùng get_period_data /
    period_cards. ca=None: tổng các ca. kieu="pct": Giá Trị = %GTC, Trọng Số = tổng đơn (bình quân gia quyền);
    kieu="gtc": Giá Trị = số đơn GTC (cộng)."""
    x = d if ca is None else d[d["Ca"].astype(str).str.strip() == ca]
    x = x.assign(_t=pd.to_numeric(x[c_tong], errors="coerce").fillna(0),
                 _g=pd.to_numeric(x[c_gtc], errors="coerce").fillna(0))
    g = x.groupby("Ngày").agg(t=("_t", "sum"), gg=("_g", "sum")).reset_index()
    g = g[g["t"] > 0]
    return pd.DataFrame({"Ngày": g["Ngày"], "Bưu Cục": "Tất cả",
                         "Giá Trị": (g["gg"] / g["t"] * 100) if kieu == "pct" else g["gg"],
                         "Trọng Số": g["t"] if kieu == "pct" else 1.0})


def ca_canh_bao(d_all: pd.DataFrame, c_tong: str, c_gtc: str, ca_ds: list[str], ref) -> str:
    """Dòng cảnh báo khi %GTC hoặc sản lượng GTC của từng ca GIẢM so với N-1, W-1, M-1 (khung cùng số ngày)."""
    ten_ky = {"n": ("ngày", "N-1"), "w": ("tuần", "W-1"), "m": ("tháng", "M-1")}
    dong = []
    for ca in ca_ds:
        p_r = get_period_data(ca_khung(d_all, c_tong, c_gtc, ca, "pct"), ref)
        p_g = get_period_data(ca_khung(d_all, c_tong, c_gtc, ca, "gtc"), ref, "sum")
        y = []
        for k, (ky, so) in ten_ky.items():
            if p_r[f"has_{k}"] and p_r[f"has_{k}1"] and p_r[k] < p_r[k + "1"]:
                y.append(f"%GTC {ky} {p_r[k]:.2f}% giảm <b>{p_r[k + '1'] - p_r[k]:.2f}</b> điểm so với {so} "
                         f"({p_r[k + '1']:.2f}%)")
            if p_g[f"has_{k}"] and p_g[f"has_{k}1"] and p_g[k] < p_g[k + "1"] and p_g[k + "1"]:
                y.append(f"sản lượng GTC {ky} {fmt_int(p_g[k])} đơn giảm <b>{fmt_int(p_g[k + '1'] - p_g[k])}</b> đơn "
                         f"({(p_g[k] / p_g[k + '1'] - 1) * 100:+.1f}%) so với {so}")
        if y:
            dong.append(f"<b>{esc(ca)}</b>: " + "; ".join(y))
    if not dong:
        return ("<div class='ghn-alert ok'><span class='a-tag tag-ok'>ỔN</span>%GTC và sản lượng GTC "
                + ("các ca" if len(ca_ds) > 1 else esc(ca_ds[0])) + " không giảm so với N-1, W-1, M-1.</div>")
    return ("<div class='ghn-alert danger'><span class='a-tag tag-danger'>CẢNH BÁO GIẢM</span>"
            f"Tính đến {pd.Timestamp(ref):%d/%m/%Y}, kỳ trước cùng số ngày:" + "".join(f"<br>• {x}" for x in dong)
            + "</div>")


def gtc_theo_ca(d: pd.DataFrame, c_nv: str, c_tong: str, c_gtc: str, ky: str, ca_pick: str,
                d_all: pd.DataFrame | None = None, ref=None, theo_nv: bool = False) -> None:
    """`theo_nv`: đang chọn một bưu cục -> biểu đồ theo từng nhân viên thay vì theo ngày.
    GTC theo ca (sheet Năng suất nhân viên theo ca): ô %GTC từng ca và cả hai ca, biểu đồ sản lượng gán, GTC
    và %GTC từng ngày (theo ca đang chọn, Tất cả ca = tổng). %GTC = tổng GTC ÷ tổng đơn, không lấy trung bình các ngày."""
    d = d.assign(_ca=d["Ca"].astype(str).str.strip(),
                 _t=pd.to_numeric(d[c_tong], errors="coerce").fillna(0),
                 _g=pd.to_numeric(d[c_gtc], errors="coerce").fillna(0))
    d = d[d["_t"] > 0]
    if d.empty:
        return
    section(f"GTC theo ca · {ky}")
    ca_ds = sorted(d["_ca"].unique())
    mau_ca = {c: [CAT[0], CAT[3], CAT[5]][i % 3] for i, c in enumerate(ca_ds)}
    o = [(f"%GTC {c}", d[d["_ca"] == c], c) for c in ca_ds] + [("%GTC cả ngày (các ca)", d, None)]
    co_ss = d_all is not None and not d_all.empty and ref is not None

    def so_sanh(ca) -> str:
        """Dòng chữ so với N-1, W-1, M-1 (tính đến `ref`, kỳ trước cùng số ngày): %GTC (điểm) và sản lượng GTC (đơn)."""
        p_r = get_period_data(ca_khung(d_all, c_tong, c_gtc, ca, "pct"), ref)
        p_g = get_period_data(ca_khung(d_all, c_tong, c_gtc, ca, "gtc"), ref, "sum")

        def mt(v, dv):
            if abs(v) < 1e-9:
                return f"<span style='color:{MUTED}'>= 0 {dv}</span>"
            mau = SUCCESS if v > 0 else DANGER
            so = f"{abs(v):,.2f}" if dv == "điểm" else fmt_int(abs(v))
            return f"<span style='color:{mau}'>{'▲' if v > 0 else '▼'} {so} {dv}</span>"
        dong = []
        for k, ten_k in (("n", "N-1"), ("w", "W-1"), ("m", "M-1")):
            if not (p_r[f"has_{k}"] and p_r[f"has_{k}1"]):
                dong.append(f"<b>{ten_k}</b>: <span style='color:{MUTED}'>chưa có số kỳ trước</span>")
                continue
            dong.append(f"<b>{ten_k}</b>: %GTC {mt(p_r[k] - p_r[k + '1'], 'điểm')} · GTC "
                        f"{mt(p_g[k] - p_g[k + '1'], 'đơn')}")
        return ("<div class='m-ss'>" + "<br>".join(dong) + "</div>")

    for col, (ten, x, ca) in zip(st.columns(len(o)), o):
        t, g = float(x["_t"].sum()), float(x["_g"].sum())
        html = metric_card(ten, f"{g / t * 100:,.2f}%" if t else NO_DATA, None,
                           sub=f"{fmt_int(g)} GTC / {fmt_int(t)} đơn · {x[c_nv].map(staff_id).nunique()} NV",
                           ky=ky, accent=ten.startswith("%GTC cả"))
        if co_ss:       # chèn dòng so sánh vào cuối ô (trước thẻ đóng của ô)
            html = html[:html.rfind("</div>")] + so_sanh(ca) + "</div>"
        with col:
            st.markdown(html, unsafe_allow_html=True)
    if co_ss:
        st.caption(f"So với kỳ trước tính đến {pd.Timestamp(ref):%d/%m/%Y}: N-1 = ngày trước, W-1 / M-1 = cùng số "
                   "ngày của tuần / tháng trước. %GTC tính theo điểm %, GTC theo số đơn.")
        # cảnh báo ca nào giảm (theo ca đang chọn; Tất cả ca = từng ca)
        ca_so = ca_pick if ca_pick in ca_ds else None
        st.markdown(ca_canh_bao(d_all, c_tong, c_gtc, [ca_so] if ca_so else ca_ds, ref), unsafe_allow_html=True)

    # Sản lượng gán, sản lượng GTC (cột) và %GTC (đường) từng ngày: theo ca đang chọn, Tất cả ca = tổng các ca
    x = d if ca_pick not in ca_ds else d[d["_ca"] == ca_pick]
    ten_ca = "tổng các ca" if ca_pick not in ca_ds else ca_pick
    mau_r = mau_ca.get(ca_pick, COL_MAIN)
    if theo_nv:
        # Một bưu cục: mỗi nhân viên một nhóm cột (gán, GTC) + điểm %GTC, xếp %GTC cao -> thấp.
        x = x.assign(_ma=x[c_nv].map(staff_id))
        ng = x.groupby("_ma").agg(t=("_t", "sum"), g=("_g", "sum"), ten=(c_nv, "last")).reset_index()
        ng["r"] = ng["g"] / ng["t"] * 100
        ng = ng.sort_values("r", ascending=False)
        # Trục ghi tên (bỏ mã cho gọn); trùng tên thì thêm 4 số cuối mã để phân biệt.
        ng["nhan"] = ng["ten"].astype(str).map(lambda v: staff_label(v).split(" · ", 1)[-1])
        _trung = ng["nhan"].duplicated(keep=False)
        ng.loc[_trung, "nhan"] = ng.loc[_trung, "nhan"] + " (" + ng.loc[_trung, "_ma"].astype(str).str[-4:] + ")"
        fig = two_row_fig(ng["nhan"], [("Sản lượng gán", ng["t"], COL_VOL), ("Sản lượng GTC", ng["g"], COL_GTC)],
                          [("%GTC", ng["r"], mau_r, "circle")],
                          f"Sản lượng gán, GTC và %GTC theo nhân viên · {ten_ca} · {ky}", 80.0,
                          target_name="Mục tiêu NV (Đạt)", x_date=False, height=560)
        fig.update_xaxes(tickangle=-40, row=2, col=1)
        fig.update_layout(margin=dict(b=150), legend=dict(orientation="h", y=-0.42))
    else:
        ng = x.groupby("Ngày").agg(t=("_t", "sum"), g=("_g", "sum")).reset_index()
        ng["r"] = ng["g"] / ng["t"] * 100
        fig = two_row_fig(ng["Ngày"], [("Sản lượng gán", ng["t"], COL_VOL), ("Sản lượng GTC", ng["g"], COL_GTC)],
                          [("%GTC", ng["r"], mau_r, "circle")], f"Sản lượng gán, GTC và %GTC từng ngày · {ten_ca}",
                          80.0, target_name="Mục tiêu NV (Đạt)")
    plot_chart(fig, width="stretch")
    st.caption("Nguồn: sheet Năng suất nhân viên theo ca. Sản lượng gán = Tổng đơn, sản lượng GTC = Tổng đơn GTC, "
               "%GTC = GTC ÷ gán của "
               + ("cả hai ca cộng lại" if ca_pick not in ca_ds else ca_pick)
               + (" của từng nhân viên trong cả khoảng ngày, xếp %GTC cao → thấp; " if theo_nv
                  else " (mọi nhân viên trong bộ lọc); ")
               + "đường đứt là mức Đạt 80% của nhân viên (khác KPI vận hành của bưu cục).")


if PAGE == "nang_suat":
    with st.container():
        nv_col_luong = pick_col(DF_LUONG, [["nhan vien"]])
        nv_col_gtc = pick_col(DF_NSGTC, [["nhan vien"]])
        nv_col_ln = pick_col(DF_LUONG_NGAY, [["nhan vien"]])

        n1, n2, n_q, n3 = st.columns([0.9, 1.1, 1.9, 1.2])
        with n1:
            bc_ns = st.selectbox("Bưu cục", ALL_BC, key="bc_ns")
        with n_q:
            if st.session_state.get("quick_ns") not in QUICK_NS:
                st.session_state.pop("quick_ns", None)
            quick_ns = st.radio("Chọn nhanh", QUICK_NS, horizontal=True, key="quick_ns",
                                help="Kỳ lương: 01–15 hoặc 16–cuối tháng. Ngày: ngày có số liệu mới nhất. Tuần / "
                                     "Tháng: từ đầu tuần / đầu tháng tới ngày có số liệu mới nhất. Vẫn tự sửa ngày "
                                     "được ở ô Khoảng ngày.")

        # Chọn khoảng ngày TRƯỚC (ô vẫn nằm ở cột thứ 3) để danh sách nhân viên chỉ gồm người có số liệu
        # trong khoảng đó — không hiện người đã nghỉ / chưa vào làm / không có đơn trong kỳ đang xem.
        with n3:
            ns_pa, ns_pb, _, _, _, _ = pay_period(REF_DATE)
            if quick_ns == "Ngày":
                ns_pa, ns_pb = REF_DATE, REF_DATE
            elif quick_ns == "Tuần":
                ns_pa, ns_pb = REF_DATE - timedelta(days=REF_DATE.weekday()), REF_DATE
            elif quick_ns == "Tháng":
                ns_pa, ns_pb = REF_DATE.replace(day=1), REF_DATE
            a_ns, b_ns = synced_range_picker("Khoảng ngày", ns_pa, ns_pb, "date_ns", sync_token=quick_ns)

        # Gom danh sách nhân viên từ các sheet, gộp theo mã để không bị trùng dòng.
        c_gan_ds = pick_col(DF_NSGTC, [["san luong gan"], ["gan"]])
        staff_map: dict[str, str] = {}
        for _df, _col in ((DF_LUONG, nv_col_luong), (DF_NSGTC, nv_col_gtc), (DF_LUONG_NGAY, nv_col_ln)):
            if _col and not _df.empty:
                _scoped = _df if bc_ns == "Tất cả" else _df[_df["Bưu Cục"].map(norm) == norm(bc_ns)]
                if "Ngày" in _scoped.columns:
                    _scoped = _scoped[(_scoped["Ngày"] >= a_ns) & (_scoped["Ngày"] <= b_ns)]
                if _df is DF_NSGTC and c_gan_ds:      # sheet năng suất: chỉ tính ngày có đơn gán
                    _scoped = _scoped[pd.to_numeric(_scoped[c_gan_ds], errors="coerce").fillna(0) > 0]
                for raw in _scoped[_col].dropna().astype(str).str.strip().unique():
                    if not raw or raw == "nan":
                        continue
                    key_id = staff_id(raw)
                    # Giữ bản tên dài hơn (thường đầy đủ hơn) làm nhãn hiển thị
                    if key_id not in staff_map or len(raw) > len(staff_map[key_id]):
                        staff_map[key_id] = raw

        staff_display = {staff_label(v): k for k, v in staff_map.items()}
        nv_opts = ["Tất cả"] + sorted(staff_display)
        if st.session_state.get("nv_ns") not in nv_opts:      # người đang chọn không có số liệu trong khoảng mới
            st.session_state["nv_ns"] = "Tất cả"
        with n2:
            nv_ns = st.selectbox("Nhân viên", nv_opts, key="nv_ns",
                                 help=f"{len(staff_display)} nhân viên có số liệu trong khoảng ngày đã chọn")
        nv_id = staff_display.get(nv_ns)

        def filter_staff(df, col):
            if df is None or df.empty:
                return pd.DataFrame()
            out = df if bc_ns == "Tất cả" else df[df["Bưu Cục"].map(norm) == norm(bc_ns)]
            if nv_ns != "Tất cả" and col and nv_id:
                out = out[out[col].map(staff_id) == nv_id]
            return out

        L = filter_staff(DF_LUONG, nv_col_luong)
        G = filter_staff(DF_NSGTC, nv_col_gtc)

        # ── Kỳ lương GHN ───────────────────────────────────────────────────
        # Dùng chung hàm pay_period() để tên kỳ luôn nhất quán toàn app.
        # Kỳ được gọi theo THÁNG CHI LƯƠNG:
        #   Kỳ 20 tháng M     : dữ liệu 01–15 tháng M,        chi lương 20 tháng M
        #   Kỳ 05 tháng (M+1) : dữ liệu 16–hết tháng M,       chi lương 05 tháng (M+1)
        #
        # Mốc tính lấy theo NGÀY KẾT THÚC của bộ lọc, nên khi đổi bộ lọc ngày thì
        # bảng so sánh bên dưới cũng đổi kỳ theo, không còn cố định theo REF_DATE.
        anchor = b_ns if b_ns is not None else REF_DATE
        cur_a, cur_b, cur_name, prev_a, prev_b, prev_name = pay_period(anchor)

        col_price = pick_col(L, [["don gia"]])
        col_gan = pick_col(G, [["gan giao"], ["so don gan"], ["gan"]])
        col_gtc = pick_col(G, [["giao tinh luong"], ["don gtc"], ["giao thanh cong"], ["gtc"]],
                           exclude=["%"])
        # %GTC lấy thẳng cột "%GTC" của sheet Năng suất nhân viên (gid 1695228663)
        col_pct = pick_col(G, [["% gtc"], ["%gtc"]])
        # Sản lượng GTC = Đơn GTC + Đơn GTBTT, lấy ở sheet Đơn Giá - Lương (gid 2000227799)
        col_don_gtc = pick_col(L, [["don gtc"]], exclude=["lhh", "%"])
        col_don_gtbtt = pick_col(L, [["don gtbtt"], ["gtbtt"]], exclude=["lhh", "%"])
        pay_cols = {k: pick_col(L, [[k.lower()], [k.split()[-1].lower()]]) for k in SALARY_PARTS}
        pay_cols = {k: v for k, v in pay_cols.items() if v}

        def cut(df, a, b):
            if df is None or df.empty or "Ngày" not in df.columns:
                return pd.DataFrame()
            return df[(df["Ngày"] >= a) & (df["Ngày"] <= b)]

        L_cur, L_prev = cut(L, cur_a, cur_b), cut(L, prev_a, prev_b)
        G_cur, G_prev = cut(G, cur_a, cur_b), cut(G, prev_a, prev_b)
        L_range, G_range = cut(L, a_ns, b_ns), cut(G, a_ns, b_ns)

        def avg_price(d):
            """Đơn giá trung bình — giữ nguyên độ chính xác, không làm tròn."""
            if not col_price or d is None or d.empty:
                return 0.0
            s = pd.to_numeric(_as_series(d[col_price]), errors="coerce")
            return float(s.mean()) if s.notna().any() else 0.0

        def sum_gtc(d):
            """Sản lượng GTC = Đơn GTC + Đơn GTBTT (theo sheet Đơn Giá - Lương)."""
            if d is None or d.empty:
                return 0.0
            total = 0.0
            for c in (col_don_gtc, col_don_gtbtt):
                if c and c in d.columns:
                    total += float(pd.to_numeric(_as_series(d[c]), errors="coerce").sum())
            return total

        def pct_gtc(d):
            """%GTC: bình quân có trọng số của cột %GTC, trọng số là sản lượng gán.
        Không lấy trung bình cộng vì người giao 1 đơn đạt 100% sẽ kéo lệch kết quả."""
            if d is None or d.empty:
                return 0.0
            if col_pct and col_gan:
                return wavg(rescale_pct(d[col_pct]), d[col_gan])
            if col_gan and col_gtc:
                total_gan = float(pd.to_numeric(_as_series(d[col_gan]), errors="coerce").sum())
                total_gtc = float(pd.to_numeric(_as_series(d[col_gtc]), errors="coerce").sum())
                return (total_gtc / total_gan * 100) if total_gan > 0 else 0.0
            return 0.0

        def total_salary(d):
            if not pay_cols or d is None or d.empty:
                return 0.0
            cols = [c for c in pay_cols.values() if c in d.columns]
            if not cols:
                return 0.0
            return float(d[cols].apply(pd.to_numeric, errors="coerce").sum().sum())

        _tabs_ns = ['Lương', 'Cảnh báo lương thấp',
                    'Năng Suất Nhân viên', 'Nhận định AI']
        _sub_tab4 = st.tabs(_tabs_ns, key="tabs_ns", default=goto_tab("nang_suat", _tabs_ns))
        with _sub_tab4[0]:
            # cả bưu cục (không lọc nhân viên): để biểu đồ tương quan đặt nhân viên đang chọn cạnh đồng nghiệp
            _ln_bc = DF_LUONG_NGAY if bc_ns == "Tất cả" else DF_LUONG_NGAY[
                DF_LUONG_NGAY["Bưu Cục"].map(norm) == norm(bc_ns)] if not DF_LUONG_NGAY.empty else DF_LUONG_NGAY
            luong_tab(cut(filter_staff(DF_LUONG_NGAY, nv_col_ln), a_ns, b_ns), a_ns, b_ns,
                      bc_ns == "Tất cả", cut(filter_staff(DF_LUONG_NGAY, nv_col_ln), *cung_ky(a_ns, b_ns)),
                      mot_nv=nv_ns != "Tất cả", LN_bc=cut(_ln_bc, a_ns, b_ns),
                      nv_chon=nv_ns if nv_ns != "Tất cả" else None)

        with _sub_tab4[1]:
            luong_low_warning(cut(filter_staff(DF_LUONG_NGAY, nv_col_ln), a_ns, b_ns), a_ns, b_ns)

        with _sub_tab4[2]:
            # ── GTC theo ca (sheet Năng suất nhân viên theo ca) và bộ lọc ca cho phần xếp hạng ──
            CA_DF = safe_load("ns_ca")
            c_nv_ca = pick_col(CA_DF, [["nhan vien"]])
            c_tong_ca = pick_col(CA_DF, [["tong don"]], exclude=["gtc"])
            c_gtc_ca = pick_col(CA_DF, [["tong don gtc"], ["gtc"]], exclude=["%"])
            co_ca = (not CA_DF.empty and "Ca" in CA_DF.columns and bool(c_nv_ca and c_tong_ca and c_gtc_ca))
            ca_list = (sorted(CA_DF["Ca"].dropna().astype(str).str.strip().unique()) if co_ca else [])
            ca_pick = st.radio("Ca", ["Tất cả ca"] + ca_list, horizontal=True, key="rank_ca",
                               help="Tất cả ca: số liệu cả ngày (sheet Năng suất nhân viên). CA1 / CA2: sheet "
                                    "Năng suất nhân viên theo ca.") if co_ca else "Tất cả ca"
            CA_rng = cut(filter_staff(CA_DF, c_nv_ca), a_ns, b_ns) if co_ca else pd.DataFrame()
            if co_ca and not CA_rng.empty:
                _ca_all = filter_staff(CA_DF, c_nv_ca)
                gtc_theo_ca(CA_rng, c_nv_ca, c_tong_ca, c_gtc_ca, fmt_ky(a_ns, b_ns), ca_pick, _ca_all,
                            min(pd.Timestamp(b_ns), CA_rng["Ngày"].max()),
                            theo_nv=bc_ns != "Tất cả" and nv_ns == "Tất cả")
            elif co_ca:
                note("Sheet Năng suất nhân viên theo ca chưa có số liệu trong khoảng ngày đã chọn.")
            # Bảng xếp hạng: Tất cả ca dùng sheet Năng suất nhân viên như trước; chọn một ca thì dùng sheet theo ca
            if ca_pick != "Tất cả ca" and not CA_rng.empty:
                G_rank = CA_rng[CA_rng["Ca"].astype(str).str.strip() == ca_pick].rename(
                    columns={c_nv_ca: nv_col_gtc, c_tong_ca: col_gan, c_gtc_ca: col_gtc})
            else:
                G_rank = G_range
            ca_txt = "" if ca_pick == "Tất cả ca" else f" · {ca_pick}"
            if col_gan and col_gtc and nv_col_gtc and not G_rank.empty:
                section(f"Xếp hạng nhân viên theo %GTC{ca_txt}")
                rank = G_rank.groupby(nv_col_gtc, as_index=False).agg({col_gan: "sum", col_gtc: "sum"})
                _nghi = rank[nv_col_gtc].map(staff_id).isin(nghi_viec(b_ns))
                inactive_note(list(rank.loc[_nghi, nv_col_gtc].map(staff_label)))
                rank = rank[~_nghi]
                # Xếp hạng mọi nhân viên có đơn gán (kể cả người ít đơn). _san (RANK_MIN_GAN_PCT% số đơn gán của người
                # đứng giữa) chỉ còn dùng cho nhãn Bứt phá: kỳ trước phải đủ chừng đó đơn mới so sánh.
                _gan = pd.to_numeric(rank[col_gan], errors="coerce").fillna(0)
                _san = float(_gan[_gan > 0].median()) * RANK_MIN_GAN_PCT / 100 if (_gan > 0).any() else 0.0
                rank = rank[_gan > 0]
                rank["%GTC"] = np.where(rank[col_gan] > 0, rank[col_gtc] / rank[col_gan] * 100, 0.0)
                rank = rank.sort_values("%GTC", ascending=False).reset_index(drop=True)
                medals = ["🥇", "🥈", "🥉"]
                rank.insert(0, "Hạng", [f"{medals[i]} {i+1}" if i < 3 else str(i + 1)
                                        for i in range(len(rank))])
                rank["Đánh giá"] = [xep_loai(v)[0] for v in rank["%GTC"]]
                # ⬆ Bứt phá: BUT_PHA_TOP người tăng %GTC nhiều nhất so với kỳ liền trước cùng số ngày (cùng ca đang lọc).
                # Cả kỳ này và kỳ trước phải đủ _san đơn gán, để không so trên một nền quá nhỏ.
                _n_ngay = (pd.Timestamp(b_ns) - pd.Timestamp(a_ns)).days + 1
                _pb = pd.Timestamp(a_ns) - pd.Timedelta(days=1)
                _pa = _pb - pd.Timedelta(days=_n_ngay - 1)
                if ca_pick != "Tất cả ca" and co_ca:
                    _G_truoc = cut(filter_staff(CA_DF, c_nv_ca), _pa, _pb)
                    _G_truoc = (_G_truoc[_G_truoc["Ca"].astype(str).str.strip() == ca_pick].rename(
                        columns={c_nv_ca: nv_col_gtc, c_tong_ca: col_gan, c_gtc_ca: col_gtc})
                        if not _G_truoc.empty else _G_truoc)
                else:
                    _G_truoc = cut(G, _pa, _pb)
                rank["but_pha"] = np.nan
                if not _G_truoc.empty and not rank.empty:
                    _tr = _G_truoc.groupby(nv_col_gtc)[[col_gan, col_gtc]].sum()
                    _tr.index = _tr.index.map(staff_id)
                    _tr = _tr.groupby(level=0).sum()
                    _tr = _tr[_tr[col_gan] >= max(_san, 1)]
                    _pct_tr = rank[nv_col_gtc].map(staff_id).map(_tr[col_gtc] / _tr[col_gan] * 100)
                    _tang = (rank["%GTC"] - _pct_tr).where(lambda x: x > 0)
                    _tang = _tang.where(pd.to_numeric(rank[col_gan], errors="coerce").fillna(0) >= _san)  # kỳ này cũng đủ đơn
                    _top = _tang.nlargest(BUT_PHA_TOP).index
                    rank.loc[_top, "but_pha"] = _tang[_top]
                # Cột theo ca + cột tổng (sheet Năng suất nhân viên theo ca; tổng = cộng các ca), cho mọi người
                # trong bảng xếp hạng: dùng chung cho bảng trên trang và ảnh bảng xếp hạng.
                ca_full = pd.DataFrame()
                if co_ca and not CA_rng.empty:
                    _c = CA_rng.assign(MaNV=CA_rng[c_nv_ca].map(staff_id), _ca=CA_rng["Ca"].astype(str).str.strip(),
                                       _t=pd.to_numeric(CA_rng[c_tong_ca], errors="coerce").fillna(0),
                                       _g=pd.to_numeric(CA_rng[c_gtc_ca], errors="coerce").fillna(0))
                    _p = _c.groupby(["MaNV", "_ca"])[["_t", "_g"]].sum()
                    ca_full = pd.DataFrame({"Hạng": range(1, len(rank) + 1),
                                            "Nhân viên": rank[nv_col_gtc].astype(str).map(staff_label),
                                            "MaNV": rank[nv_col_gtc].map(staff_id)})
                    for _ca in ca_list:
                        _x = (_p.xs(_ca, level="_ca") if _ca in _p.index.get_level_values("_ca")
                              else pd.DataFrame(columns=["_t", "_g"]))
                        ca_full[f"{_ca}_gan"] = ca_full["MaNV"].map(_x["_t"])
                        ca_full[f"{_ca}_gtc"] = ca_full["MaNV"].map(_x["_g"])
                        ca_full[f"{_ca}_pct"] = (ca_full[f"{_ca}_gtc"]
                                                 / ca_full[f"{_ca}_gan"].where(ca_full[f"{_ca}_gan"] > 0) * 100)
                    _tg = _c.groupby("MaNV")[["_t", "_g"]].sum()
                    ca_full["T_gan"] = ca_full["MaNV"].map(_tg["_t"]).fillna(0)
                    ca_full["T_gtc"] = ca_full["MaNV"].map(_tg["_g"]).fillna(0)
                    ca_full["T_pct"] = (ca_full["T_gtc"] / ca_full["T_gan"].where(ca_full["T_gan"] > 0) * 100).fillna(0)
                    ca_full["dat_pct"] = rank["%GTC"].to_numpy()      # %GTC dùng để xếp hạng (ca đang lọc / cả ngày)
                    ca_full["but_pha"] = rank["but_pha"].to_numpy()
                if not ca_full.empty:
                    bang = pd.DataFrame({"Hạng": rank["Hạng"], "Nhân viên": [
                        f"{t}  ⬆ Bứt phá +{v:.1f}" if pd.notna(v) else t
                        for t, v in zip(ca_full["Nhân viên"], ca_full["but_pha"])]})
                    bang["Đánh giá"] = ["● " + v for v in rank["Đánh giá"]]
                    cfg = {"Hạng": st.column_config.TextColumn("Hạng", pinned=True, width="small"),
                           "Nhân viên": st.column_config.TextColumn("Nhân viên", pinned=True, width="medium"),
                           "Đánh giá": st.column_config.TextColumn("Đánh giá", pinned=True, width="small")}
                    _dinh_dang = {}
                    for _ca in ca_list + ["T"]:
                        ten_n = "Tổng" if _ca == "T" else _ca
                        bang[f"{ten_n} · Gán"] = ca_full[f"{_ca}_gan"]
                        bang[f"{ten_n} · GTC"] = ca_full[f"{_ca}_gtc"]
                        bang[f"{ten_n} · %GTC"] = ca_full[f"{_ca}_pct"]
                        _dinh_dang.update({f"{ten_n} · Gán": fmt_int, f"{ten_n} · GTC": fmt_int,
                                           f"{ten_n} · %GTC": "{:.2f}%" if _ca == "T" else "{:.1f}%"})
                    _mau_xl = {ten: mau for _, ten, mau in XEP_LOAI}
                    # st.dataframe tự ghi ô trống thành "None" (bỏ qua na_rep của Styler), nên đổi sẵn các cột số
                    # thành chữ: ô không làm ca đó ghi "–" như chú thích dưới bảng.
                    _tong_pct = pd.to_numeric(bang["Tổng · %GTC"], errors="coerce")
                    for _col, _f in _dinh_dang.items():
                        _v = pd.to_numeric(bang[_col], errors="coerce")
                        bang[_col] = ["–" if pd.isna(v) else (_f(v) if callable(_f) else _f.format(v)) for v in _v]
                        cfg[_col] = st.column_config.TextColumn(_col, alignment="right")
                    _sty = (bang.style
                            .map(lambda v: f"color: {_mau_xl.get(str(v)[2:], '')}; font-weight: 700",
                                 subset=["Đánh giá"])
                            .apply(lambda s: [f"color: {xep_loai(v)[1]}; font-weight: 700" if pd.notna(v) else ""
                                              for v in _tong_pct], subset=["Tổng · %GTC"])
                            .map(lambda v: "color: #C2255C; font-weight: 600" if "⬆" in str(v) else "",
                                 subset=["Nhân viên"]))
                    st.dataframe(_sty, width="stretch", hide_index=True, column_config=cfg,
                                 height=min(38 + 35 * len(bang) + 3, 720))
                    st.caption(f"Xếp theo {'tổng các ca' if ca_pick == 'Tất cả ca' else ca_pick}. Cột theo ca và "
                               "Tổng lấy từ sheet Năng suất nhân viên theo ca (Tổng = cộng các ca); ô – là không "
                               "làm ca đó. Đánh giá theo %GTC dùng để xếp hạng: ● Xuất sắc ≥ 90% · "
                               "● Đạt 80–90% · ● Cố lên 70–80% · ● Cảnh báo < 70%. ⬆ Bứt phá: "
                               f"{BUT_PHA_TOP} người tăng %GTC nhiều nhất (điểm %) so với {_n_ngay} ngày liền trước "
                               f"({_pa:%d/%m} – {_pb:%d/%m}).")
                else:
                    st.dataframe(vn_so(rank, (col_gan, col_gtc)), width="stretch", hide_index=True,
                                 column_config={
                                     col_gan: st.column_config.NumberColumn("Đơn gán"),
                                     col_gtc: st.column_config.NumberColumn("Đơn GTC"),
                                     "%GTC": st.column_config.ProgressColumn("%GTC", format="%.2f%%",
                                                                             min_value=0, max_value=100)})
                bt1, bt2, bt3 = st.columns([1.3, 1, 1], vertical_alignment="bottom")
                with bt1:
                    n_pick = st.selectbox("Số nhân viên trong ảnh",
                                          ["Tất cả", "Top 10", "Top 20", "Top 50"], key="rank_img_n")
                top_n = {"Top 10": 10, "Top 20": 20, "Top 50": 50}.get(n_pick, len(rank))
                img_rows = pd.DataFrame({
                    "Hạng": range(1, len(rank) + 1),
                    "Nhân viên": rank[nv_col_gtc].astype(str),
                    "Đơn gán": pd.to_numeric(rank[col_gan], errors="coerce").fillna(0),
                    "Đơn GTC": pd.to_numeric(rank[col_gtc], errors="coerce").fillna(0),
                    "%GTC": rank["%GTC"],
                }).head(top_n)
                ca_anh = ca_full.head(top_n) if not ca_full.empty else pd.DataFrame()

                def png() -> bytes:
                    """Vẽ ảnh bảng xếp hạng — chỉ chạy khi cần (bấm tải, xem trước hoặc gửi), không vẽ mỗi lần mở tab."""
                    if not ca_anh.empty:
                        return render_rank_image_ca(
                            ca_anh, ca_list, "BẢNG XẾP HẠNG NHÂN VIÊN THEO %GTC" + ca_txt.upper(),
                            f"{a_ns:%d/%m/%Y} – {b_ns:%d/%m/%Y}  ·  Bưu cục: {bc_ns}  ·  xếp theo "
                            + ("tổng các ca" if ca_pick == "Tất cả ca" else ca_pick),
                            "Đánh giá: Xuất sắc ≥ 90% · Đạt 80–90% · Cố lên 70–80% · Cảnh báo < 70%  ·  Bứt phá: tăng "
                            f"%GTC nhiều nhất so với {_n_ngay} ngày trước  ·  {len(ca_anh)}/{len(rank)} nhân viên  ·  "
                            f"Dữ liệu đến {REF_DATE:%d/%m/%Y}", None if ca_pick == "Tất cả ca" else ca_pick)
                    return render_rank_image(
                        img_rows, "BẢNG XẾP HẠNG NHÂN VIÊN THEO %GTC" + ca_txt.replace(" · ", " · ").upper(),
                        f"{a_ns:%d/%m/%Y} – {b_ns:%d/%m/%Y}  ·  Bưu cục: {bc_ns}" + ca_txt,
                        f"Mục tiêu: %GTC ≥ 80%  ·  {len(img_rows)}/{len(rank)} nhân viên  ·  "
                        f"Dữ liệu đến {REF_DATE:%d/%m/%Y}")
                with bt2:
                    st.download_button("TẢI ẢNH BẢNG XẾP HẠNG", png,
                                       f"xep_hang_gtc{ca_txt.replace(' · ', '_').lower()}_{b_ns:%Y%m%d}.png", "image/png",
                                       key="dl_rank_img", width="stretch", on_click="ignore")
                with bt3:
                    dang_xem = st.session_state.get("show_rank_preview", False)
                    st.button("ẨN ẢNH XEM TRƯỚC" if dang_xem else "XEM TRƯỚC ẢNH BẢNG XẾP HẠNG",
                              key="btn_rank_preview", width="stretch",
                              on_click=lambda: st.session_state.update(
                                  show_rank_preview=not st.session_state.get("show_rank_preview", False)))
                if st.session_state.get("show_rank_preview", False):
                    with st.spinner("Đang vẽ ảnh..."):
                        st.image(png(), width="stretch")

                # ── AI soạn thông báo + gửi ảnh qua Telegram ───────────────────────
                st.markdown("**Thông báo xếp hạng gửi nhân viên (Telegram / GTalk)**")
                st.session_state.setdefault("rank_msg", "")
                ky_txt = f"{a_ns:%d/%m/%Y} – {b_ns:%d/%m/%Y}"
                ctx_sig = f"{ky_txt}|{bc_ns}|{nv_ns}|{ca_pick}|{len(rank)}"
                n_dat_rank = int((rank["%GTC"] >= 80).sum())

                tn1, tn2 = st.columns([1.3, 2], vertical_alignment="bottom")
                with tn1:
                    tone = st.selectbox("Giọng văn thông báo", list(RANK_TONES), key="rank_tone")
                with tn2:
                    viet = st.button("AI VIẾT THÔNG BÁO XẾP HẠNG", key="btn_ai_rank_notice", width="stretch")
                if viet:
                    top_txt = "\n".join(
                        f"  {i}. {staff_label(r[nv_col_gtc])} — %GTC {r['%GTC']:.2f}% "
                        f"({fmt_int(int(r[col_gtc]))} GTC / {fmt_int(int(r[col_gan]))} gán)"
                        for i, (_, r) in enumerate(rank.head(3).iterrows(), start=1))
                    with st.spinner("AI đang soạn thông báo..."):
                        tg_mo_ta, tg_tiep = describe_period(a_ns, b_ns)
                        ok_ai, ai_text = ask_ai_checked(rank_notice_prompt(
                            tone, tg_mo_ta, tg_tiep, ("toàn bộ các bưu cục" if bc_ns == "Tất cả" else f"bưu cục {bc_ns}")
                            + ("" if ca_pick == "Tất cả ca" else f", riêng {ca_pick}"),
                            top_txt, len(rank), n_dat_rank), quick=True)
                    if ok_ai:
                        st.session_state["rank_msg"] = format_rank_notice(clean_tele_text(ai_text))
                        st.session_state["rank_msg_ctx"] = ctx_sig
                    else:
                        st.error(ai_text)

                notice_send_panel("rank", ctx_sig, "AI VIẾT THÔNG BÁO XẾP HẠNG", bc_ns, png,
                                  f"xep_hang_gtc{ca_txt.replace(' · ', '_').lower()}_{b_ns:%Y%m%d}.png")
            elif ca_pick != "Tất cả ca":
                note(f"Không có số liệu {ca_pick} trong khoảng ngày đã chọn để xếp hạng.")

        with _sub_tab4[3]:
            ai_advisor(
                "ns", "Năng suất & Lương",
                f"""Bưu cục: {bc_ns}. Nhân viên: {nv_ns}.
Kỳ đang xét: {cur_name} (dữ liệu {cur_a:%d/%m/%Y} – {cur_b:%d/%m/%Y}).
Kỳ liền trước: {prev_name} (dữ liệu {prev_a:%d/%m/%Y} – {prev_b:%d/%m/%Y}).

SO SÁNH HAI KỲ:
- Đơn giá trung bình: {avg_price(L_cur):,.3f} đ / kỳ trước {avg_price(L_prev):,.3f} đ
- Sản lượng GTC (Đơn GTC + Đơn GTBTT): {fmt_int(sum_gtc(L_cur))} đơn / kỳ trước {fmt_int(sum_gtc(L_prev))} đơn
- %GTC: {pct_gtc(G_cur):.2f}% / kỳ trước {pct_gtc(G_prev):.2f}%
- Tổng lương: {fmt_money(total_salary(L_cur))} / kỳ trước {fmt_money(total_salary(L_prev))}

Mốc thưởng %GTC là 80%.""",
            extra_note="Lưu ý: đơn giá giảm mà sản lượng tăng thường là dấu hiệu cơ cấu đơn đổi "
                       "sang loại đơn giá thấp, cần soi kỹ trước khi kết luận nhân viên làm kém.")


def tham_nien_staff(LN: pd.DataFrame, a, b) -> pd.DataFrame:
    """Nhân viên có ngày làm trong [a, b] (sheet Lương) kèm ngày vào làm và số tháng thâm niên tính tới b.
    Cột: MaNV | Nhân viên | Bưu Cục | Vào làm | Tháng | Trên 3 tháng."""
    cols = ["MaNV", "Nhân viên", "Bưu Cục", "Vào làm", "Tháng", "Trên 3 tháng"]
    if LN is None or LN.empty:
        return pd.DataFrame(columns=cols)
    c_nv, c_vao = pick_col(LN, [["nhan vien"]]), pick_col(LN, [["vao lam"]])
    if not (c_nv and c_vao):
        return pd.DataFrame(columns=cols)
    d = LN[(LN["Ngày"] >= a) & (LN["Ngày"] <= b)]
    if d.empty:
        return pd.DataFrame(columns=cols)
    d = d.assign(MaNV=d[c_nv].map(staff_id), _vao=parse_dates(d[c_vao])).sort_values("Ngày")
    # người từ 5 ngày liên tục không phát sinh lương tính tới b: coi như đã nghỉ, không tính còn làm
    nghi = nghi_viec(b)
    bo = sorted({nghi[m] for m in d["MaNV"].unique() if m in nghi})
    d = d[~d["MaNV"].isin(nghi)]
    if d.empty:
        out = pd.DataFrame(columns=cols)
        out.attrs["bo"] = bo
        return out
    g = d.groupby("MaNV").agg(**{"Nhân viên": (c_nv, "last"), "Bưu Cục": ("Bưu Cục", "last"),
                                 "Vào làm": ("_vao", "first")}).reset_index()
    g = g[g["Vào làm"].notna()]
    moc = pd.Timestamp(b).normalize()
    g["Tháng"] = ((moc - g["Vào làm"]).dt.days / 30.44).round(1)
    # "Trên 3 tháng": tính tới ngày cuối của kỳ đã làm đủ 3 tháng lịch (vd. vào 10/08 -> đủ từ 10/11).
    g["Trên 3 tháng"] = g["Vào làm"] + pd.DateOffset(months=3) <= moc
    g["Nhân viên"] = g["Nhân viên"].map(staff_label)
    out = g[cols].copy()
    out.attrs["bo"] = bo
    return out


# 3 nhóm đơn hàng lỗi (Hư hỏng / Mất hàng / Backlog). Sheet có 2 bảng cạnh nhau:
#  trái  — theo ngày từng bưu cục: Ngày | CapQuanLy | Bưu cục | Volume (số đơn lỗi) | Tỷ lệ lỗi | Giá trị
#  phải  — danh sách đơn lỗi: Mã đơn hàng | Mã shop | Ngày kết luận | Loại rủi ro | Loại lỗi | Nơi vi phạm | ID BC |
#          Giá trị ban đầu | Giá trị điều chỉnh | Đã truy thu
LOI_LINK = "https://docs.google.com/spreadsheets/d/1lJt4ZXVjIPoUYZF73nsPmVfziJSBXBISUWU1ldSxWH4/edit?gid=796427911"


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def loi_data() -> dict:
    """Đọc sheet 3 nhóm đơn hàng lỗi -> {"ngay": bảng theo ngày, "ds": danh sách đơn, "loi": lý do nếu lỗi}."""
    try:
        resp = requests.get(make_csv_url(LOI_LINK), timeout=30)
        resp.raise_for_status()
        raw = pd.read_csv(io.BytesIO(resp.content), dtype=str)
    except Exception as exc:  # noqa: BLE001
        return {"ngay": pd.DataFrame(), "ds": pd.DataFrame(), "loi": f"{type(exc).__name__}"}
    raw.columns = [str(c).strip() for c in raw.columns]
    canon = lambda v: _BC_CANON.get(norm(v), str(v).strip())   # noqa: E731
    c_ngay, c_bc = pick_col(raw, [["ngay"]], exclude=["ket luan"]), pick_col(raw, [["buu cuc"]])
    c_n, c_r, c_v = pick_col(raw, [["volume"]]), pick_col(raw, [["ty le loi"]]), pick_col(raw, [["gia tri"]],
                                                                                          exclude=["ban dau", "dieu chinh"])
    ngay = pd.DataFrame()
    if c_ngay and c_bc and c_n and c_r:
        ngay = pd.DataFrame({"Ngày": parse_dates(raw[c_ngay]), "Bưu Cục": raw[c_bc].map(canon),
                             "n": _parse_num_col(raw[c_n]).fillna(0), "r": _parse_num_col(raw[c_r]),
                             "v": _parse_num_col(raw[c_v]).fillna(0) if c_v else 0.0})
        ngay = ngay.dropna(subset=["Ngày"])
        ngay = ngay[ngay["Bưu Cục"].str.lower() != "nan"]
    c_ma = pick_col(raw, [["ma don hang"]])
    ds = pd.DataFrame()
    if c_ma:
        g = lambda keys, ex=(): pick_col(raw, keys, exclude=ex)   # noqa: E731
        d = raw[raw[c_ma].notna() & (raw[c_ma].str.strip() != "")]
        c_kl, c_rr, c_ll, c_noi = g([["ngay ket luan"]]), g([["loai rui ro"]]), g([["loai loi"]]), g([["noi vi pham"]])
        c_bd, c_dc, c_tt = g([["gia tri ban dau"]]), g([["gia tri dieu chinh"]]), g([["da truy thu"]])
        num = lambda c: _parse_num_col(d[c]).fillna(0) if c else 0.0   # noqa: E731
        ds = pd.DataFrame({"Mã đơn hàng": d[c_ma].str.strip(),
                           "Ngày kết luận": parse_dates(d[c_kl]) if c_kl else pd.NaT,
                           "Nhóm lỗi": d[c_ll].str.strip() if c_ll else "",
                           "Loại rủi ro": d[c_rr].str.strip() if c_rr else "",
                           "Bưu Cục": d[c_noi].map(canon) if c_noi else "",
                           "Giá trị (đ)": num(c_bd) + num(c_dc), "Đã truy thu (đ)": num(c_tt)})
    return {"ngay": ngay, "ds": ds, "loi": None}


def loi_ty_le(ngay: pd.DataFrame, bcs: list[str], a, b):
    """Tỷ lệ đơn lỗi của các bưu cục `bcs` trong [a, b]: tỷ lệ từng ngày của sheet gộp có trọng số theo số đơn
    giao thành công (Volume x %GTC của sheet GTC tổng). Trả (tỷ lệ %, số đơn lỗi, giá trị) hoặc (None, 0, 0)."""
    if ngay is None or ngay.empty:
        return None, 0, 0.0
    d = ngay[(ngay["Ngày"] >= a) & (ngay["Ngày"] <= b) & ngay["Bưu Cục"].map(norm).isin([norm(x) for x in bcs])]
    if d.empty:
        return None, 0, 0.0
    g = M_GTC[~M_GTC["Bưu Cục"].map(is_total_row)]
    w = (g.assign(_w=g["Giá Trị"].fillna(0) * g["Trọng Số"] / 100, _k=g["Bưu Cục"].map(norm))
          .groupby(["Ngày", "_k"])["_w"].sum())
    d = d.assign(_w=[w.get((n, norm(x)), np.nan) for n, x in zip(d["Ngày"], d["Bưu Cục"])])
    d["_w"] = d["_w"].fillna(d["_w"].mean() if d["_w"].notna().any() else 1.0)
    return wavg(d["r"], d["_w"]), int(d["n"].sum()), float(d["v"].sum())


def kpi_cty_bang(thang: int) -> pd.DataFrame:
    """KPI công ty theo bưu cục cho tháng `thang` (sheet KPI công ty, cột ghi '- T11').
    Trả: Bưu Cục | gtc | lost | tra | tham_nien (số người). Thiếu cột tháng đó thì lấy tháng gần nhất có."""
    df = safe_load("kpi_cty")
    cols = ["Bưu Cục", "gtc", "lost", "tra", "tham_nien"]
    if df.empty:
        return pd.DataFrame(columns=cols)
    c_kho = pick_col(df, [["ten kho"], ["buu cuc"]])
    if not c_kho:
        return pd.DataFrame(columns=cols)

    def cot(keys):
        ung = [c for c in df.columns if all(k in norm(c) for k in keys)]
        if not ung:
            return None
        def thang_cua(c):
            # lấy cụm "T11" CUỐI tên cột (tên cột thâm niên có cả ">3T" nên không lấy cụm đầu)
            m = re.findall(r"\bt ?(\d{1,2})\b", norm(c))
            return int(m[-1]) if m else 0
        dung = [c for c in ung if thang_cua(c) == thang]
        if dung:
            return dung[0]
        truoc = sorted((c for c in ung if thang_cua(c) <= thang), key=thang_cua)
        return (truoc or sorted(ung, key=thang_cua))[-1]

    out = pd.DataFrame({"Bưu Cục": df[c_kho].astype(str).str.strip().map(lambda v: _BC_CANON.get(norm(v), v))})
    c_gtc = cot(["gtc"])
    m_dung = re.findall(r"\bt ?(\d{1,2})\b", norm(c_gtc)) if c_gtc else []
    for k, keys in {"gtc": ["gtc"], "lost": ["lost"], "tra": ["fd"], "tham_nien": ["tham nien"]}.items():
        c = cot(keys)
        out[k] = pd.to_numeric(df[c], errors="coerce") if c else np.nan
    # Sheet ghi '85,50%' -> 85.5 (đã bỏ dấu %); không nhân 100 vì Lost Rate thật sự nhỏ (0,04%).
    out = out[~out["Bưu Cục"].map(is_total_row) & (out["Bưu Cục"] != "nan")]
    if USER_BC:
        out = out[out["Bưu Cục"].map(norm) == norm(USER_BC)]
    out = out.reset_index(drop=True)
    out.attrs["thang"] = int(m_dung[-1]) if m_dung else thang     # tháng của cột KPI thực sự dùng
    return out


def don_loi_section(bc: str, a, b, t: pd.DataFrame, ky: str, ld: dict) -> None:
    """Chi tiết 3 nhóm đơn hàng lỗi: số đơn và giá trị theo nhóm, tỷ lệ lỗi từng bưu cục so với KPI Lost Rate,
    danh sách đơn lỗi kết luận trong kỳ."""
    section("3 nhóm đơn hàng lỗi")
    if ld.get("loi"):
        note(f"Chưa đọc được sheet đơn hàng lỗi ({ld['loi']}).")
        return
    ds = ld["ds"]
    if not ds.empty:
        ds = ds[(ds["Ngày kết luận"] >= a) & (ds["Ngày kết luận"] <= b)]
        if bc != "Tất cả":
            ds = ds[ds["Bưu Cục"].map(norm) == norm(bc)]
        if USER_BC:
            ds = ds[ds["Bưu Cục"].map(norm) == norm(USER_BC)]
    cols = st.columns(3)
    for col, nhom in zip(cols, ("Hư hỏng", "Mất hàng", "Backlog")):
        x = ds[ds["Nhóm lỗi"].map(norm) == norm(nhom)] if not ds.empty else ds
        with col:
            st.markdown(metric_card(f"{nhom} (đơn)", fmt_int(len(x)), None, "đơn", False,
                                    sub=f"giá trị sau điều chỉnh {fmt_money(x['Giá trị (đ)'].sum()) if len(x) else '0 đ'}",
                                    ky=f"{ky} · theo ngày kết luận"),
                        unsafe_allow_html=True)
    g1, g2 = st.columns([1, 1.3])
    with g1:
        bc_kpi_bar(t.rename(columns={"loi": "v", "k_lost": "kpi"}), "Tỷ lệ đơn lỗi theo bưu cục (KPI Lost Rate)",
                   False, ky, fmt=lambda v: f"{v:,.3f}%")
    with g2:
        st.markdown(f"**Danh sách đơn lỗi kết luận trong kỳ ({len(ds)} đơn)**")
        if ds.empty:
            note("Không có đơn lỗi nào trong khoảng ngày đã chọn.")
        else:
            st.dataframe(vn_so(ds.sort_values("Ngày kết luận", ascending=False), ("Giá trị (đ)", "Đã truy thu (đ)")),
                         hide_index=True, width="stretch",
                         column_config={"Ngày kết luận": st.column_config.DateColumn(format="DD/MM/YYYY")})


def kpi_cong_ty(bc: str, a, b) -> None:
    """Tab KPI công ty: mọi ô số / biểu đồ trong tab ghi "KPI công ty" (không phải KPI vận hành)."""
    _KPI_TEN[0] = "KPI công ty"
    try:
        _kpi_cong_ty(bc, a, b)
    finally:
        _KPI_TEN[0] = "KPI vận hành"


def _kpi_cong_ty(bc: str, a, b) -> None:
    """Tab KPI công ty (KPI theo sheet KPI công ty, mỗi bưu cục một mức):
    %GTC Sameday (hàng mới ca 1 + ca 2), %FD (tỷ lệ trả hàng), số NV thâm niên trên 3 tháng.
    Lost Rate / 3 nhóm đơn lỗi chưa có số liệu thực tế: ghi chờ bổ sung."""
    b = min(pd.Timestamp(b), REF_DATE)
    ky = fmt_ky(a, b)
    section(f"KPI công ty · {ky}")
    kpi = kpi_cty_bang(b.month)
    if kpi.attrs.get("thang", b.month) != b.month:
        st.caption(f"Sheet KPI công ty chưa có KPI tháng {b.month}, đang so với KPI tháng {kpi.attrs['thang']}.")
    kpi_of = {norm(r["Bưu Cục"]): r for _, r in kpi.iterrows()}
    ds_bc = [x for x in ALL_BC if x != "Tất cả"] if bc == "Tất cả" else [bc]

    def is_ca12(f):
        return f[f["Chiều"].map(norm).str.contains(r"\bca ?[12]\b", regex=True)] if "Chiều" in f.columns else f

    # Số thực tế từng bưu cục trong kỳ
    rows = []
    ln_all = tham_nien_staff(DF_LUONG_NGAY, a, b)
    for x in ds_bc:
        ca = sl(is_ca12(scope(M_CA, x)), a, b)
        tra = sl(scope(M_TRA, x), a, b)
        vol = float(sl(scope(M_GTC, x), a, b)["Trọng Số"].sum())
        tn = ln_all[ln_all["Bưu Cục"].map(norm) == norm(x)]
        k = kpi_of.get(norm(x), {})
        rows.append({"Bưu Cục": x,
                     "gtc": agg(ca, a, b) if not ca.empty else np.nan, "w_ca": float(ca["Trọng Số"].sum()),
                     "tra": agg(tra, a, b) if not tra.empty else np.nan, "w_vol": vol,
                     # bưu cục không có NV nào trong sheet Lương (vd. vùng "TTB") -> để trống, không vẽ dòng 0
                     "tn": float(tn["Trên 3 tháng"].sum()) if len(tn) else np.nan, "tn_n": float(len(tn)),
                     "k_gtc": k.get("gtc", np.nan), "k_tra": k.get("tra", np.nan), "k_tn": k.get("tham_nien", np.nan),
                     "k_lost": k.get("lost", np.nan)})
    t = pd.DataFrame(rows)

    def wv(v, w):
        m = t[v].notna() & (t[w] > 0)
        return float((t.loc[m, v] * t.loc[m, w]).sum() / t.loc[m, w].sum()) if m.any() else None

    if bc == "Tất cả":
        # Toàn khu vực: thực tế lấy dòng tổng của sheet; KPI = KPI từng bưu cục gộp theo sản lượng.
        ca_t, tra_t = sl(is_ca12(scope(M_CA, bc)), a, b), sl(scope(M_TRA, bc), a, b)
        v_gtc = agg(ca_t, a, b) if not ca_t.empty else None
        v_tra = agg(tra_t, a, b) if not tra_t.empty else None
        k_gtc = wv("k_gtc", "w_ca")
        k_tra = wv("k_tra", "w_vol")
        v_tn, n_tn = float(t["tn"].fillna(0).sum()), float(t["tn_n"].sum())
        k_tn = float(t["k_tn"].sum()) if t["k_tn"].notna().any() else None
        w_ca_txt = fmt_int(ca_t["Trọng Số"].sum()) if not ca_t.empty else "0"
    else:
        r = t.iloc[0]
        v_gtc = None if pd.isna(r["gtc"]) else float(r["gtc"])
        v_tra = None if pd.isna(r["tra"]) else float(r["tra"])
        k_gtc = None if pd.isna(r["k_gtc"]) else float(r["k_gtc"])
        k_tra = None if pd.isna(r["k_tra"]) else float(r["k_tra"])
        v_tn, n_tn = float(0 if pd.isna(r["tn"]) else r["tn"]), float(r["tn_n"])
        k_tn = None if pd.isna(r["k_tn"]) else float(r["k_tn"])
        w_ca_txt = fmt_int(r["w_ca"])

    def card(name, value, target, hib, unit, sub, spark, fmtv, dich=""):
        val = fmtv(value) if value is not None else NO_DATA
        sub = (sub + " · " if sub and dich else sub) + dich
        if target is not None and value is not None:
            # viền + màu số theo đạt/chưa KPI, dòng "KPI ≥ x · thiếu y" do metric_card ghi
            html = metric_card(name, val, None, unit, hib, sub=sub, ky=ky, spark=spark, target=target, actual=value)
        else:
            # có KPI mà chưa có số thực tế (vd. sheet chưa ghi tháng đó) thì ghi đúng lý do, không ghi "chưa có KPI"
            thieu = "chưa có số liệu thực tế" if value is None else "chưa có KPI"
            html = metric_card(name, val, None, unit, hib, sub=(sub + " · " if sub else "") + thieu,
                               ky=ky, spark=spark)
        st.markdown(html, unsafe_allow_html=True)

    pct = lambda v: f"{v:,.2f}%"   # noqa: E731
    pct3 = lambda v: f"{v:,.3f}%"   # noqa: E731  (tỷ lệ đơn lỗi rất nhỏ: 0.05%)
    ld = loi_data()
    for i, x in enumerate(t["Bưu Cục"]):
        r_, n_, v_ = loi_ty_le(ld["ngay"], [x], a, b)
        t.loc[i, "loi"], t.loc[i, "loi_n"], t.loc[i, "loi_v"] = (np.nan if r_ is None else r_), n_, v_
    v_loi, n_loi, gt_loi = loi_ty_le(ld["ngay"], ds_bc, a, b)
    if bc == "Tất cả":
        k_loi = wv("k_lost", "w_vol")
    else:
        k_loi = None if pd.isna(t.iloc[0]["k_lost"]) else float(t.iloc[0]["k_lost"])
    c1, c2, c3, c4 = st.columns(4)
    with c1:
        card("%GTC Sameday (ca 1 + ca 2)", v_gtc, k_gtc, True, "%", f"{w_ca_txt} đơn hàng mới",
             spark_of(is_ca12(scope(M_CA, bc)), b), pct, ve_dich(is_ca12(scope(M_CA, bc)), b, k_gtc, True, a))
    with c2:
        card("%FD · tỷ lệ trả hàng", v_tra, k_tra, False, "%", "càng thấp càng tốt", spark_of(scope(M_TRA, bc), b), pct,
             ve_dich(scope(M_TRA, bc), b, k_tra, False, a))
    with c3:
        card("NV thâm niên trên 3 tháng (người)", v_tn if n_tn else None, k_tn, True, "người",
             f"trên tổng {fmt_int(n_tn)} NV có làm trong kỳ" if n_tn else "", None, fmt_int)
    with c4:
        sp_loi = None
        if not ld["ngay"].empty:
            # xu hướng tỷ lệ lỗi từng ngày (cùng cách gộp như ô số), 7 ngày có số liệu gần nhất
            ngay_co = sorted(ld["ngay"].loc[ld["ngay"]["Ngày"] <= b, "Ngày"].unique())[-SPARK_DAYS:]
            sp_loi = [(n, loi_ty_le(ld["ngay"], ds_bc, n, n)[0]) for n in ngay_co]
        card("Tỷ lệ 3 nhóm đơn lỗi (Lost Rate)", v_loi, k_loi, False, "%",
             f"{n_loi} đơn lỗi · giá trị ban đầu {fmt_money(gt_loi)}" if v_loi is not None else "", sp_loi, pct3)

    g1, g2 = st.columns(2)
    with g1:
        bc_kpi_bar(t.rename(columns={"gtc": "v", "k_gtc": "kpi"}), "%GTC Sameday theo bưu cục", True, ky)
    with g2:
        bc_kpi_bar(t.rename(columns={"tra": "v", "k_tra": "kpi"}), "%FD (trả hàng) theo bưu cục", False, ky)
    g3, g4 = st.columns(2)
    with g3:
        line_chart(sl(is_ca12(scope(M_CA, bc)), a, b), "Diễn biến %GTC Sameday", COL_MAIN, "%", k_gtc)
    with g4:
        line_chart(sl(scope(M_TRA, bc), a, b), "Diễn biến %FD (trả hàng)", DANGER, "%", k_tra, hib=False)

    don_loi_section(bc, a, b, t, ky, ld)

    section("Thâm niên nhân viên trên 3 tháng")
    inactive_note(ln_all.attrs.get("bo", []))
    if ln_all.empty:
        note("Chưa đọc được ngày vào làm của nhân viên (sheet Lương).")
        return
    # ── Dự báo đến cuối tháng: NV đang làm chưa đủ 3 tháng mà tới cuối tháng sẽ đủ ──
    cuoi_thang = (b + pd.offsets.MonthEnd(0)).normalize()
    tn_xem = ln_all if bc == "Tất cả" else ln_all[ln_all["Bưu Cục"].map(norm) == norm(bc)]
    sap = tn_xem[~tn_xem["Trên 3 tháng"] & (tn_xem["Vào làm"] + pd.DateOffset(months=3) <= cuoi_thang)]
    du_bao_tn = v_tn + len(sap)
    ky_db = f"Đến {cuoi_thang:%d/%m/%Y}"
    d1, d2, d3 = st.columns(3)
    with d1:
        st.markdown(metric_card("Đủ 3 tháng hiện tại (người)", fmt_int(v_tn), None, "người", True,
                                sub=f"tính đến {b:%d/%m/%Y} · trên {fmt_int(n_tn)} NV có làm", ky=ky,
                                target=k_tn, actual=v_tn if k_tn is not None else None), unsafe_allow_html=True)
    with d2:
        ten_sap = ", ".join(f"{x.split(' · ')[-1]} ({d:%d/%m})" for x, d in
                            zip(sap.sort_values("Vào làm")["Nhân viên"],
                                sap.sort_values("Vào làm")["Vào làm"] + pd.DateOffset(months=3)))
        st.markdown(metric_card("Sắp đủ 3 tháng trong tháng (người)", f"+{fmt_int(len(sap))}", None, "người", True,
                                sub=(ten_sap or "không có ai đủ 3 tháng trước cuối tháng"), ky=ky_db),
                    unsafe_allow_html=True)
    with d3:
        # từng bưu cục: hiện tại + sắp đủ so với KPI bưu cục
        tung_bc = []
        if bc == "Tất cả":
            for _, r in t.iterrows():
                if pd.isna(r["tn"]):
                    continue
                n_sap = int((sap["Bưu Cục"].map(norm) == norm(r["Bưu Cục"])).sum())
                db_bc = int(r["tn"]) + n_sap
                dat = "" if pd.isna(r["k_tn"]) else (" ✓" if db_bc >= r["k_tn"] else f" (KPI {fmt_int(r['k_tn'])})")
                tung_bc.append(f"{str(r['Bưu Cục']).replace('(QBI) ', '')} {db_bc}{dat}")
        st.markdown(metric_card("Dự báo cuối tháng (người)", fmt_int(du_bao_tn), None, "người", True,
                                sub=(" · ".join(tung_bc) + " — " if tung_bc else "")
                                + "nếu nhân viên đang làm tiếp tục làm đến cuối tháng", ky=ky_db, accent=True,
                                target=k_tn, actual=du_bao_tn if k_tn is not None else None),
                    unsafe_allow_html=True)
    t1, t2 = st.columns([1, 1.3])
    with t1:
        bc_kpi_bar(t.rename(columns={"tn": "v", "k_tn": "kpi"}), "Số NV thâm niên trên 3 tháng theo bưu cục", True,
                   f"Tính đến {b:%d/%m/%Y} · thanh xám: tổng NV có làm trong kỳ",
                   fmt=lambda v: f"{fmt_int(v)}", x_suffix="", tong_col="tn_n", don_vi="người")
    with t2:
        tn = ln_all if bc == "Tất cả" else ln_all[ln_all["Bưu Cục"].map(norm) == norm(bc)]
        moi = tn[~tn["Trên 3 tháng"]].copy()
        st.markdown(f"**Nhân viên chưa đủ 3 tháng ({len(moi)} người)**")
        if moi.empty:
            note("Mọi nhân viên đều đã làm trên 3 tháng.")
        else:
            moi["Số ngày đã làm"] = (b.normalize() - moi["Vào làm"]).dt.days
            moi["Ngày đủ 3 tháng"] = moi["Vào làm"] + pd.DateOffset(months=3)
            moi["Còn (ngày)"] = (moi["Ngày đủ 3 tháng"] - b.normalize()).dt.days
            moi["Đủ trong tháng"] = np.where(moi["Ngày đủ 3 tháng"] <= cuoi_thang, "✓ đủ trước "
                                            f"{cuoi_thang:%d/%m}", "")
            moi = moi.sort_values("Ngày đủ 3 tháng")
            st.dataframe(moi[["Nhân viên", "Bưu Cục", "Vào làm", "Số ngày đã làm", "Ngày đủ 3 tháng", "Còn (ngày)",
                              "Đủ trong tháng"]], hide_index=True, width="stretch",
                         column_config={"Vào làm": st.column_config.DateColumn(format="DD/MM/YYYY"),
                                        "Ngày đủ 3 tháng": st.column_config.DateColumn(format="DD/MM/YYYY"),
                                        "Số ngày đã làm": st.column_config.NumberColumn(format="%d ngày"),
                                        "Còn (ngày)": st.column_config.NumberColumn(format="%d ngày")})
            st.caption(f"Số ngày đã làm tính từ ngày vào làm đến {b:%d/%m/%Y}. Đủ 3 tháng = cùng ngày của 3 tháng "
                       "sau ngày vào làm (vào 18/11 thì đủ từ 18/02).")


# ═══════════════════════════════════════════════════════════════════════
# TAB 5 — TIẾN ĐỘ HOÀN THÀNH KPI
# ═══════════════════════════════════════════════════════════════════════
if PAGE == "kpi":
    with st.container():
        q1, q2 = st.columns([1.1, 2])
        with q1:
            bc_kpi = st.selectbox("Bưu cục", ALL_BC, key="bc_kpi")
        with q2:
            # Mặc định: từ ngày đầu tháng hiện tại đến ngày hiện tại (giờ Việt Nam)
            a_kpi, b_kpi = date_range_picker(
                "Khoảng ngày (tháng này)", min(TODAY_VN, REF_DATE).replace(day=1), TODAY_VN, "date_kpi")

        t_gtc = kpi_target([["kpi", "gtc"], ["% gtc"], ["gtc"]], 70.0,
                           exclude=["tts", "tiktok"], bc=bc_kpi, when=b_kpi)
        t_tts = kpi_target([["gtc tts"], ["tts"], ["tiktok"]], 80.0, bc=bc_kpi, when=b_kpi)
        t_tra = kpi_target([["tra hang"], ["tra"]], 5.0, bc=bc_kpi, when=b_kpi)
        t_odr = kpi_target([["odr"]], 98.0, bc=bc_kpi, when=b_kpi)
        t_opr = kpi_target([["opr"]], 100.0, bc=bc_kpi, when=b_kpi)

        if DF_KPI.empty or DF_KPI.select_dtypes("number").notna().sum().sum() == 0:
            st.warning("Sheet KPI chưa có số liệu, đang dùng KPI mặc định. Điền KPI vào sheet KPI là dashboard "
                       "tự nhận.", icon="⚠️")

        def agg_kpi(frame):
            """Khoảng không có dòng số liệu nào thì trả None (hiện "—"), không tính thành 0%."""
            f = scope(frame, bc_kpi)
            return agg(f, a_kpi, b_kpi) if not sl(f, a_kpi, b_kpi).empty else None

        a_gtc, a_tts, a_tra, a_odr, a_opr = (agg_kpi(f) for f in (M_GTC, M_TTS, M_TRA, M_ODR, M_OPR))

        with st.expander("Hai bộ KPI: KPI công ty và KPI vận hành khác nhau thế nào?", key="exp_hai_kpi"):
            st.markdown(
                "| | **KPI công ty** (tab đầu) | **KPI vận hành** (tab thứ hai) |\n|---|---|---|\n"
                "| Nguồn | Sheet **KPI công ty**, mỗi bưu cục một mức | Sheet **KPI**, theo tháng và bưu cục |\n"
                "| Cách chấm | Theo **tháng**: lũy kế tháng so với mốc | Theo **ngày / kỳ đang xem** (N-1, tuần, tháng) |\n"
                "| Chỉ số | %GTC Sameday (hàng mới ca 1 + ca 2), %FD (trả hàng), Lost Rate, NV thâm niên trên 3 tháng"
                " | %GTC tổng, %GTC TikTok, ODR, OPR, tỷ lệ trả hàng, GTB, doanh thu |\n"
                "| Dùng ở | Tab KPI công ty | Tổng quan, Vận hành, tab KPI vận hành |\n\n"
                "Hai bộ khác mốc vì khác cách tính: %GTC Sameday chỉ tính hàng mới ca 1 + ca 2 (không gồm hàng tồn) "
                "nên mốc khác %GTC tổng; %FD là mốc trả hàng công ty chấm theo tháng. Mỗi ô số ghi rõ "
                "**KPI vận hành** hay **KPI công ty**; rê chuột vào dấu ⓘ để xem định nghĩa.")
        _sub_tab5 = st.tabs(['KPI công ty', 'KPI vận hành', 'Nhận định AI'], key="tabs_kpi")
        with _sub_tab5[0]:
            kpi_cong_ty(bc_kpi, a_kpi, b_kpi)
        with _sub_tab5[1]:
            section(f"Thực tế so với KPI vận hành · {fmt_ky(a_kpi, min(b_kpi, REF_DATE))}")
            tom_tat = st.empty()
            b_dich = min(pd.Timestamp(b_kpi), REF_DATE)
            kq = [kpi_progress("%GTC tổng", a_gtc, t_gtc, True,
                               ve_dich(scope(M_GTC, bc_kpi), b_dich, t_gtc, True, a_kpi)),
                  kpi_progress("%GTC TikTok Shop", a_tts, t_tts, True,
                               ve_dich(scope(M_TTS, bc_kpi), b_dich, t_tts, True, a_kpi)),
                  kpi_progress("Tỷ lệ trả hàng (càng thấp càng tốt)", a_tra, t_tra, False,
                               ve_dich(scope(M_TRA, bc_kpi), b_dich, t_tra, False, a_kpi)),
                  kpi_progress("ODR TikTok Shop", a_odr, t_odr, True,
                               ve_dich(scope(M_ODR, bc_kpi), b_dich, t_odr, True, a_kpi)),
                  kpi_progress("OPR TikTok Shop", a_opr, t_opr, True,
                               ve_dich(scope(M_OPR, bc_kpi), b_dich, t_opr, True, a_kpi))]
            co_so = [k for k in kq if k is not None]
            n_dat = sum(1 for k in co_so if k)
            tom_tat.markdown(
                f"<div class='ghn-alert {'ok' if n_dat == len(co_so) else 'danger' if n_dat < len(co_so) / 2 else ''}'>"
                f"<span class='a-tag {'tag-ok' if n_dat == len(co_so) else 'tag-warn'}'>TIẾN ĐỘ</span>"
                f"Đạt <b>{n_dat}/{len(co_so)}</b> chỉ tiêu KPI. Thanh màu là số thực tế, vạch đen là KPI; "
                f"nền xanh là vùng đạt, nền đỏ là vùng chưa đạt.</div>", unsafe_allow_html=True)

        with _sub_tab5[2]:
            def kpi_ai(name, actual, target, hib) -> str:
                moc = "KPI tối thiểu" if hib else "KPI tối đa"
                if actual is None:
                    return f"- {name}: chưa có số liệu trong khoảng này / {moc} {target:.2f}%"
                ok = actual >= target if hib else actual <= target
                return f"- {name}: thực tế {actual:.2f}% / {moc} {target:.2f}% -> {'ĐẠT' if ok else 'CHƯA ĐẠT'}"

            ai_advisor(
                "kpi", "Tiến độ KPI",
                f"""Khoảng ngày: {a_kpi:%d/%m/%Y} – {b_kpi:%d/%m/%Y}. Bưu cục: {bc_kpi}.

ĐỐI CHIẾU VỚI MỐC KPI:
{kpi_ai("%GTC tổng", a_gtc, t_gtc, True)}
{kpi_ai("%GTC TikTok", a_tts, t_tts, True)}
{kpi_ai("%Trả hàng", a_tra, t_tra, False)}
{kpi_ai("ODR TikTok", a_odr, t_odr, True)}
{kpi_ai("OPR TikTok", a_opr, t_opr, True)}

Đã qua {(b_kpi - a_kpi).days + 1} ngày trong kỳ theo dõi.""",
            extra_note="Hãy ước lượng khả năng về đích của từng chỉ số nếu giữ nguyên tốc độ hiện tại, "
                       "và nói rõ cần kéo thêm bao nhiêu % (ghi chênh lệch tỷ lệ bằng %).")


# ═══════════════════════════════════════════════════════════════════════
# TAB 7 — THI ĐUA GIAO THÀNH CÔNG THÁNG
# ═══════════════════════════════════════════════════════════════════════
if PAGE == "thi_dua":
    with st.container():
        # Tiêu đề mục thường (không dùng banner thứ hai, tránh lặp kiểu banner chính và chiếm chỗ)
        section(f"Bảng xếp hạng thi đua giao thành công {st.session_state.get('td_mode', 'Tháng').lower()}")

        r1, r2, r3 = st.columns([1.2, 1, 1.4])
        with r1:
            bc_td = st.selectbox("Bưu cục", ALL_BC, key="bc_td")
        with r2:
            td_mode = st.radio("Thi đua theo", ["Tháng", "Tuần"], horizontal=True, key="td_mode")
        theo_thang = td_mode == "Tháng"

        # ── Gom dữ liệu theo nhân viên cho từng tháng ──────────────────────
        # ── Chuẩn hóa từng nguồn về một khung chung ────────────────────────
        def chuan_hoa(df: pd.DataFrame, ten_nguon: str) -> tuple[pd.DataFrame, dict]:
            """Đưa một sheet năng suất về khung: MaNV | Nhân Viên | Bưu Cục | Kỳ | Gán | GTC.

        Trả kèm nhật ký chẩn đoán để biết chính xác vì sao một nguồn không ra số,
        thay vì âm thầm hiện 0.
        """
            cols = ["MaNV", "Nhân Viên", "Bưu Cục", "Ngày", "Gán", "GTC"]
            log = {"Nguồn": ten_nguon, "Số dòng đọc được": 0, "Cột nhân viên": "—",
                   "Cột gán": "—", "Cột GTC": "—", "Khoảng ngày": "—",
                   "Số nhân viên": 0, "Tình trạng": ""}

            if df is None or df.empty:
                log["Tình trạng"] = "Không đọc được sheet hoặc sheet rỗng"
                return pd.DataFrame(columns=cols), log

            log["Số dòng đọc được"] = len(df)
            nv_c = pick_col(df, [["nhan vien"]])
            gan_c = pick_col(df, [["san luong gan"], ["gan giao"], ["so don gan"], ["gan"]])
            gtc_c = pick_col(df, [["san luong gtc"], ["don gtc"], ["giao thanh cong"], ["gtc"]],
                             exclude=["%"])
            log["Cột nhân viên"] = nv_c or "KHÔNG TÌM THẤY"
            log["Cột gán"] = gan_c or "KHÔNG TÌM THẤY"
            log["Cột GTC"] = gtc_c or "KHÔNG TÌM THẤY"

            if not (nv_c and gan_c and gtc_c):
                log["Tình trạng"] = "Thiếu cột bắt buộc"
                return pd.DataFrame(columns=cols), log

            d = df.copy()
            if "Ngày" in d.columns and d["Ngày"].notna().any():
                log["Khoảng ngày"] = f"{d['Ngày'].min():%d/%m/%Y} – {d['Ngày'].max():%d/%m/%Y}"
            else:
                log["Tình trạng"] = "Không đọc được cột ngày nên không xác định được tháng"
                return pd.DataFrame(columns=cols), log

            out = pd.DataFrame({
                "MaNV": d[nv_c].map(staff_id),
                "Nhân Viên": d[nv_c].astype(str).str.strip(),
                "Bưu Cục": d["Bưu Cục"] if "Bưu Cục" in d.columns else "Chưa phân loại",
                "Ngày": d["Ngày"],
                "Gán": pd.to_numeric(_as_series(d[gan_c]), errors="coerce").fillna(0),
                "GTC": pd.to_numeric(_as_series(d[gtc_c]), errors="coerce").fillna(0),
            }).dropna(subset=["Ngày"])

            log["Số nhân viên"] = out["MaNV"].nunique()
            log["Tình trạng"] = "Bình thường" if not out.empty else "Không còn dòng nào sau xử lý"
            return out, log

        raw_now, log_now = chuan_hoa(DF_NSGTC, "Năng suất nhân viên (tháng này)")
        raw_prev, log_prev = chuan_hoa(DF_NS_PREV, "Năng suất tháng trước")

        def nguon_loi_td() -> str:
            """Lý do ngắn gọn của nguồn nào đang không đọc được (thay cho bảng chẩn đoán đã bỏ)."""
            ly_do = [f"{lg['Nguồn']}: {lg['Tình trạng']}" for lg in (log_now, log_prev)
                     if lg["Tình trạng"] != "Bình thường"]
            return ("Nguyên nhân: " + "; ".join(ly_do) + ".") if ly_do else ""

        # Gộp CẢ HAI nguồn rồi mới tách theo tháng. Nhờ vậy nếu một sheet chứa sẵn dữ liệu
        # của cả hai tháng, hoặc một sheet hỏng, phần còn lại vẫn dùng được.
        # Ngày nào của một nhân viên đã có ở sheet tháng này thì bỏ dòng trùng ở sheet tháng trước.
        # (Trước đây khử trùng theo tháng + số đơn, nên hai NGÀY khác nhau có cùng số gán/GTC
        # bị coi là trùng và mất một ngày.)
        if not raw_now.empty and not raw_prev.empty:
            da_co = pd.MultiIndex.from_frame(raw_now[["MaNV", "Ngày"]])
            raw_prev = raw_prev[~pd.MultiIndex.from_frame(raw_prev[["MaNV", "Ngày"]]).isin(da_co)]
        # Bỏ khung rỗng trước khi gộp: khung rỗng có cột Ngày kiểu chữ sẽ kéo cả cột về kiểu chữ
        # (ví dụ khi sheet "Năng Suất Tháng 07" đã xóa hết dữ liệu) và .dt báo lỗi.
        _parts = [f for f in (raw_now, raw_prev) if not f.empty]
        kho = (pd.concat(_parts, ignore_index=True) if _parts else raw_now.copy())
        kho["Ngày"] = pd.to_datetime(kho["Ngày"], errors="coerce")
        kho["Kỳ"] = (kho["Ngày"].dt.to_period("M" if theo_thang else "W-SUN")
                     if not kho.empty else pd.Series(dtype="object"))

        def ten_ky(k) -> str:
            """'Tháng 09/2026' hoặc 'Tuần 22/09–28/09/2026' (tuần tính từ thứ Hai đến Chủ nhật)."""
            if theo_thang:
                return f"Tháng {k.month:02d}/{k.year}"
            return f"Tuần {k.start_time:%d/%m}–{k.end_time:%d/%m/%Y}"

        co_du_lieu_goc = not kho.empty
        if bc_td != "Tất cả" and not kho.empty:
            kho = kho[kho["Bưu Cục"].map(norm) == norm(bc_td)]
        chi_thieu_buu_cuc = co_du_lieu_goc and kho.empty

        if chi_thieu_buu_cuc:
            note(f"Bưu cục {bc_td} không có nhân viên nào trong dữ liệu năng suất. "
                 "Chọn bưu cục khác hoặc 'Tất cả'.")
        elif kho.empty:
            note("Chưa gộp được dữ liệu thi đua. " + nguon_loi_td())
        else:
            # Không dùng st.stop(): lệnh đó dừng CẢ TRANG (mất chân trang, các phần sau),
            # chứ không chỉ riêng tab này.
            ky_list = sorted(kho["Kỳ"].dropna().unique(), reverse=True)
            with r3:
                ky_now = st.selectbox("Kỳ thi đua", ky_list, format_func=ten_ky,
                                      key=f"td_ky_{td_mode}")
            ky_prev = ky_now - 1
            # Loại người nghỉ việc tính tới NGÀY CUỐI CỦA KỲ ĐANG XEM, không phải ngày mới nhất của dữ liệu.
            _nv_nghi = nghi_viec(min(pd.Timestamp(ky_now.end_time).normalize(), kho["Ngày"].max()))
            _nghi = kho["MaNV"].isin(_nv_nghi)
            inactive_note([_nv_nghi[m] for m in kho.loc[_nghi, "MaNV"].unique()])
            kho = kho[~_nghi]

            def gom_ky(ky) -> pd.DataFrame:
                """Gộp theo nhân viên trong một kỳ (tuần hoặc tháng).
        %GTC kỳ = tổng GTC / tổng gán, không lấy trung bình cộng %GTC từng ngày."""
                d = kho[kho["Kỳ"] == ky]
                if d.empty:
                    return pd.DataFrame(columns=["MaNV", "Nhân Viên", "Bưu Cục", "Gán", "GTC", "%GTC"])
                g = d.groupby("MaNV", as_index=False).agg(
                    **{"Nhân Viên": ("Nhân Viên", lambda x: max(x.astype(str), key=len)),
                       "Bưu Cục": ("Bưu Cục", "first"),
                       "Gán": ("Gán", "sum"),
                       "GTC": ("GTC", "sum")})
                g["%GTC"] = np.where(g["Gán"] > 0, g["GTC"] / g["Gán"] * 100, 0.0)
                return g

            cur_td = gom_ky(ky_now)
            prev_td = gom_ky(ky_prev)
            ten_n, ten_n1 = ten_ky(ky_now), ten_ky(ky_prev)
            ten_n_th, ten_n1_th = ten_n[0].lower() + ten_n[1:], ten_n1[0].lower() + ten_n1[1:]
            ky_slug = (f"thang_{ky_now.year}_{ky_now.month:02d}" if theo_thang
                       else f"tuan_{ky_now.start_time:%Y%m%d}")

            if prev_td.empty:
                st.warning(
                    f"Không có dữ liệu **{ten_n1_th}** trong cả hai sheet, nên cột %GTC kỳ trước "
                    f"đang bằng 0 và mức cải thiện bị thổi phồng đúng bằng %GTC {ten_n_th}. "
                    + nguon_loi_td(), icon="⚠️")
            else:
                khop = cur_td["MaNV"].isin(prev_td["MaNV"]).sum()

            if cur_td.empty:
                note("Chưa đọc được dữ liệu năng suất kỳ này. " + nguon_loi_td())
            else:
                # ── Ghép hai tháng theo MÃ nhân viên ───────────────────────────
                bxh = cur_td.merge(
                    prev_td[["MaNV", "%GTC"]].rename(columns={"%GTC": f"%GTC {ten_n1}"}),
                    on="MaNV", how="left")
                col_now = f"%GTC {ten_n}"
                col_prev = f"%GTC {ten_n1}"
                bxh = bxh.rename(columns={"%GTC": col_now})
                bxh["Có Kỳ Trước"] = bxh[col_prev].notna()
                bxh[col_prev] = bxh[col_prev].fillna(0.0)
                bxh["Tỷ Lệ Cải Thiện"] = bxh[col_now] - bxh[col_prev]

                # ── Ba tiêu chí xếp hạng, hạng nhỏ là tốt ──────────────────────
                bxh["Xếp Hạng Gán"] = bxh["Gán"].rank(ascending=False, method="min").astype(int)
                bxh["Xếp Hạng %GTC"] = bxh[col_now].rank(ascending=False, method="min").astype(int)
                # Người chưa có kỳ trước (NV mới) không có mức cải thiện: xếp cuối tiêu chí này, không coi
                # kỳ trước = 0% (nếu không họ chiếm hạng cải thiện #1 và đẩy cả bảng tụt hạng).
                bxh["Xếp Hạng Cải Thiện"] = (bxh["Tỷ Lệ Cải Thiện"].where(bxh["Có Kỳ Trước"])
                                             .rank(ascending=False, method="min", na_option="bottom").astype(int))
                bxh["Tổng Điểm"] = (bxh["Xếp Hạng Gán"] + bxh["Xếp Hạng %GTC"]
                                    + bxh["Xếp Hạng Cải Thiện"]) / 3

                # Tổng điểm càng NHỎ càng tốt. Hoà điểm thì ai %GTC cao hơn xếp trước.
                bxh = bxh.sort_values(["Tổng Điểm", col_now], ascending=[True, False]).reset_index(drop=True)
                bxh["Xếp Hạng Tổng"] = np.arange(1, len(bxh) + 1)

                # ── Điều kiện thưởng: %GTC tháng N từ 80% trở lên ──────────────
                # Giải thưởng trao cho 3 người ĐỦ ĐIỀU KIỆN xếp cao nhất, không phải 3 hạng
                # đầu bảng. Nếu hạng 1 không đạt mốc 80% thì suất thưởng chuyển xuống người
                # đủ điều kiện kế tiếp.
                bxh["Đủ ĐK (≥80%)"] = np.where(bxh[col_now] >= 80, "Đạt", "Chưa")
                THUONG = {1: 1_000_000, 2: 500_000, 3: 300_000}

                def thuong_txt(h) -> str:
                    """Thưởng tiền là cơ cấu HÀNG THÁNG; xếp theo tuần thì chỉ vinh danh."""
                    return fmt_money(THUONG[int(h)]) if theo_thang else f"Vinh danh hạng {int(h)}"

                du_dk = bxh[bxh[col_now] >= 80].sort_values("Xếp Hạng Tổng")
                ma_thuong = {ma: pos for pos, ma in enumerate(du_dk["MaNV"].head(3), start=1)}

                bxh["Hạng Thưởng"] = bxh["MaNV"].map(ma_thuong)
                bxh["Thưởng"] = [
                    thuong_txt(h) if pd.notna(h) else
                    ("Không đủ ĐK" if r <= 3 else "—")
                    for h, r in zip(bxh["Hạng Thưởng"], bxh["Xếp Hạng Tổng"])
                ]

                _sub_tab7 = st.tabs(['Vinh danh top 3', 'Bảng xếp hạng', 'Mức cải thiện', 'Thể lệ', 'Nhận định AI'],
                                    key="tabs_td")
                with _sub_tab7[0]:
                    # ── Bục vinh danh ──────────────────────────────────────────────
                    section("Vinh danh top 3")
                    # Ghi rõ tiêu chí: người %GTC thấp hơn vẫn có thể đứng trên nhờ gán nhiều / cải thiện nhiều.
                    st.markdown(
                        "<div class='note-box' style='text-align:left'><b>Cách xếp hạng:</b> điểm xếp hạng = trung bình "
                        "3 thứ hạng (sản lượng gán, %GTC, mức cải thiện so với kỳ trước), <b>điểm càng nhỏ càng tốt</b>; "
                        "bằng điểm thì ai %GTC cao hơn xếp trên. <b>Điều kiện nhận thưởng:</b> %GTC kỳ này từ 80% trở lên "
                        "— chưa đạt thì suất thưởng chuyển cho người đủ điều kiện kế tiếp.</div>",
                        unsafe_allow_html=True)
                    top3 = bxh[bxh["Hạng Thưởng"].notna()].sort_values("Hạng Thưởng")
                    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
                    pcols = st.columns(3)
                    if top3.empty:
                        with pcols[0]:
                            st.markdown(f"""
                    <div class="metric-card" style="border-left-color:{DANGER};text-align:center;">
                        <div class="m-title">Chưa có ai đủ điều kiện</div>
                        <div class="m-value" style="color:{DANGER};">0</div>
                        <div class="m-delta down">Không ai đạt mốc %GTC 80% {ten_n_th}</div>
                    </div>""", unsafe_allow_html=True)
                    for i, (_, row) in enumerate(top3.iterrows()):
                        with pcols[i]:
                            hang_thuong = int(row["Hạng Thưởng"])
                            hang_tong = int(row["Xếp Hạng Tổng"])
                            # Nếu hạng thưởng khác hạng tổng thì nói rõ, tránh người xem thắc mắc
                            # vì sao người xếp hạng 4 lại lên bục.
                            ghi_chu = (f"hạng tổng {hang_tong}" if hang_thuong != hang_tong
                                       else "dẫn đầu bảng xếp hạng")
                            st.markdown(f"""
                    <div class="metric-card" style="border-left-color:{SUCCESS};text-align:center;">
                        <div style="font-size:calc(35.75px * var(--fs));line-height:1;">{medals[hang_thuong]}</div>
                        <div class="m-title" style="margin-top:6px;">{esc(staff_label(row['Nhân Viên']))}</div>
                        <div class="m-value">{row['Tổng Điểm']:.2f} <span style="font-size:0.45em">điểm</span></div>
                        <div class="m-delta up">{thuong_txt(hang_thuong)}</div>
                        <div style="font-size:calc(14px * var(--fs));color:{TEXT};margin-top:6px;font-weight:700;">
                            Gán #{int(row['Xếp Hạng Gán'])} · %GTC #{int(row['Xếp Hạng %GTC'])}
                            · Cải thiện #{int(row['Xếp Hạng Cải Thiện'])}
                        </div>
                        <div style="font-size:calc(14px * var(--fs));color:{MUTED};margin-top:4px;">
                            %GTC {row[col_now]:.2f}% · {fmt_int(row['Gán'])} đơn gán · {fmt_int(row['GTC'])} đơn GTC
                            · cải thiện {row['Tỷ Lệ Cải Thiện']:+.2f}% · {ghi_chu}
                        </div>
                    </div>""", unsafe_allow_html=True)

                    n_dat = int((bxh[col_now] >= 80).sum())
                    m1, m2, m3 = st.columns(3)
                    with m1:
                        st.markdown(metric_card("Số nhân viên dự thi (người)", f"{fmt_int(len(bxh))}", None,
                                                ky=ten_n), unsafe_allow_html=True)
                    with m2:
                        st.markdown(metric_card("Đạt điều kiện ≥80% (người)", f"{fmt_int(n_dat)}", None,
                                                sub=f"trên tổng {len(bxh)} người",
                                                accent=True, ky=ten_n), unsafe_allow_html=True)
                    with m3:
                        # Tổng thưởng = cộng đúng các suất đã trao (theo Hạng Thưởng), không
                        # cộng theo hạng tổng vì hạng tổng có thể rơi vào người chưa đủ điều kiện.
                        tong_thuong = (sum(THUONG[int(h)] for h in bxh["Hạng Thưởng"].dropna())
                                       if theo_thang else 0)
                        st.markdown(metric_card("Tổng tiền thưởng phải chi (VNĐ)",
                                                fmt_money(tong_thuong) if theo_thang else "—", None,
                                                sub="theo kết quả hiện tại" if theo_thang
                                                else "thưởng tiền chỉ tính theo tháng", ky=ten_n),
                                    unsafe_allow_html=True)

                    pham_vi = f"Bưu cục: {bc_td}"
                    if not top3.empty:
                        podium_cards = [
                            dict(rank=int(r["Hạng Thưởng"]), name=staff_label(r["Nhân Viên"]),
                                 pct=float(r[col_now]), prize=thuong_txt(r["Hạng Thưởng"]),
                                 detail=f"{fmt_int(r['Gán'])} đơn gán · {fmt_int(r['GTC'])} đơn GTC")
                            for _, r in top3.iterrows()]
                        podium_foot = (f"{len(bxh)} nhân viên dự thi  ·  {n_dat} người đạt điều kiện  ·  "
                                       f"Dữ liệu đến {kho['Ngày'].max():%d/%m/%Y}")

                        def podium_png() -> bytes:
                            return render_podium_image(
                                podium_cards, f"VINH DANH TOP 3 THI ĐUA — {ten_n.upper()}",
                                f"{pham_vi}  ·  Điều kiện: %GTC ≥ 80%", podium_foot)

                        pv1, pv2 = st.columns([1, 1], vertical_alignment="bottom")
                        with pv1:
                            st.download_button("TẢI ẢNH VINH DANH TOP 3", podium_png,
                                               f"vinh_danh_top3_{ky_slug}.png", "image/png",
                                               key="dl_td_podium", width="stretch", on_click="ignore")
                        with pv2:
                            show_pod = st.session_state.get("show_td_podium", False)
                            st.button("ẨN ẢNH XEM TRƯỚC" if show_pod else "XEM TRƯỚC ẢNH VINH DANH",
                                      key="btn_td_prev_podium", width="stretch",
                                      on_click=lambda: st.session_state.update(
                                          show_td_podium=not st.session_state.get("show_td_podium", False)))
                        if st.session_state.get("show_td_podium", False):
                            with st.spinner("Đang vẽ ảnh..."):
                                st.image(podium_png(), width="stretch")

                    # ── Bảng xếp hạng đầy đủ ───────────────────────────────────────
                with _sub_tab7[1]:
                    section("Bảng xếp hạng chi tiết")
                    show = bxh.copy()
                    show["Nhân Viên"] = show["Nhân Viên"].map(staff_label)
                    show["Hạng Thưởng"] = show["Hạng Thưởng"].map(
                        lambda h: f"{medals[int(h)]} {int(h)}" if pd.notna(h) else "—")
                    # Tiêu chí xếp hạng (Tổng điểm và 3 thứ hạng thành phần) đứng ngay sau tên: trước đây nằm
                    # khuất bên phải nên người hạng 6 có %GTC 96% trông như bị xếp sai so với hạng 1 có 89%.
                    cols_order = ["Xếp Hạng Tổng", "Nhân Viên", "Tổng Điểm",
                                  "Xếp Hạng %GTC", "Xếp Hạng Cải Thiện", "Xếp Hạng Gán",
                                  "Đủ ĐK (≥80%)", "Hạng Thưởng", "Thưởng", "Bưu Cục",
                                  col_now, col_prev, "Tỷ Lệ Cải Thiện", "Gán", "GTC"]
                    show = show[cols_order]
                    st.caption("Xếp theo **Tổng điểm** = trung bình thứ hạng của 3 tiêu chí (%GTC · Cải thiện · Số đơn "
                               "gán); điểm **càng nhỏ càng tốt**, hòa điểm thì ai %GTC cao hơn đứng trước. "
                               "Chi tiết ở tab Thể lệ.")
                    st.dataframe(
                        vn_so(show, ("Gán", "GTC")), width="stretch", hide_index=True, height=560,
                        column_config={
                            "Xếp Hạng Tổng": st.column_config.NumberColumn("Hạng", format="%d", width="small",
                                                                           pinned=True),
                            "Nhân Viên": st.column_config.TextColumn("Nhân Viên", pinned=True),
                            "Xếp Hạng %GTC": st.column_config.NumberColumn("Hạng %GTC", format="%d"),
                            "Xếp Hạng Cải Thiện": st.column_config.NumberColumn("Hạng Cải Thiện", format="%d"),
                            "Xếp Hạng Gán": st.column_config.NumberColumn("Hạng Số Gán", format="%d"),
                            "Gán": st.column_config.NumberColumn("Tổng Đơn Gán"),
                            "GTC": st.column_config.NumberColumn("Tổng Đơn GTC"),
                            col_now: st.column_config.NumberColumn(col_now, format="%.2f%%"),
                            col_prev: st.column_config.NumberColumn(col_prev, format="%.2f%%"),
                            "Tỷ Lệ Cải Thiện": st.column_config.NumberColumn("Cải Thiện", format="%+.2f%%"),
                            "Tổng Điểm": st.column_config.NumberColumn("Tổng Điểm", format="%.2f", pinned=True),
                        })
                    ti1, ti2, ti3 = st.columns([1.3, 1, 1], vertical_alignment="bottom")
                    with ti1:
                        td_n = st.selectbox("Số nhân viên trong ảnh",
                                            ["Tất cả", "Top 10", "Top 20", "Top 50"], key="td_img_n")
                    top_n_td = {"Top 10": 10, "Top 20": 20, "Top 50": 50}.get(td_n, len(bxh))
                    img_td = pd.DataFrame({
                        "Hạng": bxh["Xếp Hạng Tổng"],
                        "Nhân viên": bxh["Nhân Viên"].map(staff_label),
                        "Bưu cục": bxh["Bưu Cục"].astype(str),
                        "Gán": bxh["Gán"], "GTC": bxh["GTC"],
                        "Now": bxh[col_now], "Prev": bxh[col_prev],
                        "Cải thiện": bxh["Tỷ Lệ Cải Thiện"], "Điểm": bxh["Tổng Điểm"],
                        "ĐK": bxh["Đủ ĐK (≥80%)"], "Thưởng": bxh["Thưởng"],
                        "Hạng thưởng": bxh["Hạng Thưởng"],
                    }).head(top_n_td)
                    def table_png() -> bytes:
                        return render_td_table_image(
                            img_td, f"BẢNG XẾP HẠNG THI ĐUA — {ten_n.upper()}",
                            f"{pham_vi}  ·  So với {ten_n1_th}  ·  Xếp theo tổng điểm 3 tiêu chí",
                            f"{len(img_td)}/{len(bxh)} nhân viên  ·  Tổng điểm càng nhỏ càng tốt  ·  "
                            f"Dữ liệu đến {kho['Ngày'].max():%d/%m/%Y}",
                            f"%GTC {ten_n}" if theo_thang else "%GTC kỳ này",
                            f"%GTC {ten_n1}" if theo_thang else "%GTC kỳ trước",
                            "THƯỞNG" if theo_thang else "VINH DANH")
                    with ti2:
                        st.download_button("TẢI ẢNH BẢNG XẾP HẠNG", table_png,
                                           f"bang_xep_hang_thi_dua_{ky_slug}.png", "image/png",
                                           key="dl_td_img", width="stretch", on_click="ignore")
                    with ti3:
                        st.download_button("TẢI CSV BẢNG XẾP HẠNG",
                                           show.to_csv(index=False).encode("utf-8-sig"),
                                           f"thi_dua_{ky_slug}.csv", "text/csv",
                                           key="dl_td", width="stretch", on_click="ignore")
                    show_tbl = st.session_state.get("show_td_table", False)
                    st.button("ẨN ẢNH XEM TRƯỚC" if show_tbl else "XEM TRƯỚC ẢNH BẢNG XẾP HẠNG",
                              key="btn_td_prev_table", width="stretch",
                              on_click=lambda: st.session_state.update(
                                  show_td_table=not st.session_state.get("show_td_table", False)))
                    if show_tbl:
                        with st.spinner("Đang vẽ ảnh..."):
                            st.image(table_png(), width="stretch")

                with _sub_tab7[2]:
                    # ── Biểu đồ cải thiện ──────────────────────────────────────────
                    section(f"Mức cải thiện %GTC so với {ten_n1_th}")
                    chart_td = bxh.sort_values("Tỷ Lệ Cải Thiện")
                    fig_td = go.Figure(go.Bar(
                        x=chart_td["Tỷ Lệ Cải Thiện"],
                        y=chart_td["Nhân Viên"].map(staff_label),
                        orientation="h",
                        marker=dict(color=[SUCCESS if v >= 0 else DANGER
                                           for v in chart_td["Tỷ Lệ Cải Thiện"]]),
                        text=[f"{v:+.2f}" for v in chart_td["Tỷ Lệ Cải Thiện"]],
                        textposition="outside", textfont=dict(size=12), cliponaxis=False,
                        hovertemplate="%{y}<br>Cải thiện %{x:+.2f}%<extra></extra>"))
                    fig_td.add_vline(x=0, line_color=MUTED, line_width=1)
                    lim = float(max(abs(chart_td["Tỷ Lệ Cải Thiện"].min()),
                                    abs(chart_td["Tỷ Lệ Cải Thiện"].max()), 1)) * 1.35
                    fig_td.update_xaxes(range=[-lim, lim], title_text="Điểm phần trăm")
                    fig_td.update_yaxes(automargin=True, tickfont=dict(size=12))
                    fig_td.update_layout(height=max(360, 60 * len(chart_td) + 140),
                                         margin=dict(l=20, r=90, t=60, b=70), showlegend=False)
                    plot_chart(fig_td, ky=f"{ten_n} so với {ten_n1}", width="stretch")

                    # ── Ảnh mức cải thiện ──────────────────────────────────────────
                    section("Ảnh mức cải thiện & AI đánh giá, nhận xét")
                    ci = bxh.assign(_imp=np.where(bxh["Có Kỳ Trước"], bxh["Tỷ Lệ Cải Thiện"], np.nan))
                    ci = ci.sort_values("_imp", ascending=False, na_position="last").reset_index(drop=True)
                    img_ci = pd.DataFrame({
                        "Hạng": np.arange(1, len(ci) + 1),
                        "Nhân viên": ci["Nhân Viên"].map(staff_label),
                        "Bưu cục": ci["Bưu Cục"].astype(str),
                        "Prev": ci[col_prev].astype(object).where(ci["Có Kỳ Trước"], None),
                        "Now": ci[col_now],
                        "Cải thiện": ci["_imp"].astype(object).where(ci["_imp"].notna(), None),
                    })
                    ci_up = int((ci["_imp"] > 0).sum())
                    ci_down = int((ci["_imp"] < 0).sum())

                    def improve_png() -> bytes:
                        return render_improve_image(
                            img_ci, f"MỨC CẢI THIỆN %GTC — {ten_n.upper()}",
                            f"{pham_vi}  ·  Kỳ này: {ten_n_th}  ·  Kỳ trước: {ten_n1_th}",
                            f"{ci_up} người tăng · {ci_down} người giảm  ·  "
                            f"Dữ liệu đến {kho['Ngày'].max():%d/%m/%Y}",
                            now_label="Kỳ này", prev_label="Kỳ trước")

                    ci1, ci2 = st.columns(2, vertical_alignment="bottom")
                    with ci1:
                        st.download_button("TẢI ẢNH MỨC CẢI THIỆN", improve_png,
                                           f"muc_cai_thien_{ky_slug}.png", "image/png",
                                           key="dl_ci_img", width="stretch", on_click="ignore")
                    with ci2:
                        show_ci = st.session_state.get("show_ci_img", False)
                        st.button("ẨN ẢNH XEM TRƯỚC" if show_ci else "XEM TRƯỚC ẢNH MỨC CẢI THIỆN",
                                  key="btn_ci_prev", width="stretch",
                                  on_click=lambda: st.session_state.update(
                                      show_ci_img=not st.session_state.get("show_ci_img", False)))
                    if st.session_state.get("show_ci_img", False):
                        with st.spinner("Đang vẽ ảnh..."):
                            st.image(improve_png(), width="stretch")

                    # ── AI viết đánh giá, nhận xét ─────────────────────────────────
                    st.session_state.setdefault("ci_msg", "")
                    ci_ctx = f"{ky_slug}|{bc_td}|{len(ci)}|{ci_up}|{ci_down}|{ci['_imp'].sum():.4f}"
                    if st.button("AI VIẾT ĐÁNH GIÁ, NHẬN XÉT", key="btn_ai_ci", width="stretch"):
                        def ten_ci(x):
                            return re.sub(r"^\d+\s*·\s*", "", staff_label(x))

                        def dong(r):
                            return (f"  - {ten_ci(r['Nhân Viên'])} ({r['Bưu Cục']}): {r['_imp']:+.2f}% "
                                    f"({r[col_prev]:.2f}% → {r[col_now]:.2f}%)")
                        co = ci[ci["_imp"].notna()]
                        tang = co[co["_imp"] > 0].head(5)
                        giam = co[co["_imp"] < 0].sort_values("_imp").head(5)
                        moi = ci[ci["_imp"].isna()]
                        with st.spinner("AI đang viết đánh giá..."):
                            ok_ai, ai_text = ask_ai_checked(improve_notice_prompt(
                                ten_n_th, ten_n1_th,
                                "toàn bộ các bưu cục" if bc_td == "Tất cả" else f"bưu cục {bc_td}",
                                len(co), ci_up, ci_down, float(co["_imp"].mean()) if len(co) else 0.0,
                                "\n".join(dong(r) for _, r in tang.iterrows()),
                                "\n".join(dong(r) for _, r in giam.iterrows()),
                                ", ".join(ten_ci(x) for x in moi["Nhân Viên"])), quick=True)
                        if ok_ai:
                            st.session_state["ci_msg"] = clean_tele_text(ai_text)
                            st.session_state["ci_msg_ctx"] = ci_ctx
                        else:
                            st.error(ai_text)
                    notice_send_panel("ci", ci_ctx, "AI VIẾT ĐÁNH GIÁ, NHẬN XÉT", bc_td, improve_png,
                                      f"muc_cai_thien_{ky_slug}.png")

                    # ── Thể lệ ─────────────────────────────────────────────────────
                with _sub_tab7[3]:
                    section("Thể lệ chương trình")
                    c_left, c_right = st.columns(2)
                    with c_left:
                        st.markdown(f"""
                <div class="ghn-alert">
                <b>CƠ CẤU THƯỞNG HÀNG THÁNG</b><br><br>
                🥇 Hạng 1 — <b>{fmt_money(1_000_000)}</b><br>
                🥈 Hạng 2 — <b>{fmt_money(500_000)}</b><br>
                🥉 Hạng 3 — <b>{fmt_money(300_000)}</b><br><br>
                <b>ĐIỀU KIỆN XÉT THƯỞNG</b><br>
                Tỷ lệ GTC tháng phải từ <b>80%</b> trở lên.<br><br>
                Giải trao cho <b>3 người đủ điều kiện xếp cao nhất</b>. Nếu người dẫn đầu bảng
                không đạt mốc 80% thì suất thưởng chuyển xuống người đủ điều kiện kế tiếp.
                </div>""", unsafe_allow_html=True)
                    with c_right:
                        st.markdown("""
                <div class="ghn-alert">
                <b>CÁCH TÍNH XẾP HẠNG</b><br><br>
                Xếp hạng riêng theo 3 tiêu chí, người tốt nhất mỗi tiêu chí được hạng 1:<br>
                1. <b>Số đơn gán</b> — gán nhiều nhất hạng 1<br>
                2. <b>Tỷ lệ GTC</b> — GTC cao nhất hạng 1<br>
                3. <b>Tỷ lệ cải thiện</b> — cải thiện nhiều nhất so với kỳ trước hạng 1<br><br>
                <b>Tổng điểm</b> = trung bình cộng thứ hạng của 3 tiêu chí.
                Tổng điểm càng <b>nhỏ</b> thì xếp hạng càng cao.<br>
                Nếu tổng điểm bằng nhau, ai có <b>%GTC cao hơn</b> xếp trước.
                </div>""", unsafe_allow_html=True)

                with _sub_tab7[4]:
                    # ── Cố vấn AI ──────────────────────────────────────────────────
                    top_txt = "\n".join(
                        f"- Hạng {int(r['Xếp Hạng Tổng'])}: {staff_label(r['Nhân Viên'])} "
                        f"({r['Bưu Cục']}) — gán {fmt_int(r['Gán'])}, GTC {fmt_int(r['GTC'])}, "
                        f"%GTC {r[col_now]:.2f}%, cải thiện {r['Tỷ Lệ Cải Thiện']:+.2f}%, "
                        f"tổng điểm {r['Tổng Điểm']:.2f}, "
                        f"{'ĐƯỢC THƯỞNG hạng ' + str(int(r['Hạng Thưởng'])) if pd.notna(r['Hạng Thưởng']) else ('đủ điều kiện nhưng ngoài top 3' if r[col_now] >= 80 else 'CHƯA đủ điều kiện 80%')}"
                        for _, r in bxh.head(10).iterrows())
                    cuoi_txt = "\n".join(
                        f"- Hạng {int(r['Xếp Hạng Tổng'])}: {staff_label(r['Nhân Viên'])} "
                        f"— %GTC {r[col_now]:.2f}%, cải thiện {r['Tỷ Lệ Cải Thiện']:+.2f}%"
                        for _, r in bxh.tail(5).iterrows())

                    ai_advisor(
                        "td", "Thi đua",
                        f"""Bảng xếp hạng thi đua giao thành công {ten_n_th}, so với {ten_n1_th}.
Phạm vi: {bc_td}. Tổng {len(bxh)} nhân viên dự thi, {n_dat} người đạt mốc %GTC từ 80%.

TOP 10:
{top_txt}

NHÓM CUỐI BẢNG:
{cuoi_txt}

{"Tổng tiền thưởng phải chi theo kết quả hiện tại: " + fmt_money(tong_thuong) + "." if theo_thang else "Xếp theo tuần: chỉ vinh danh, thưởng tiền tính theo tháng."}""",
                    extra_note="Cơ cấu thưởng tháng: 1.000.000 đ, 500.000 đ và 300.000 đ trao cho BA NGƯỜI "
                               "ĐỦ ĐIỀU KIỆN (%GTC kỳ từ 80% trở lên) xếp cao nhất. Nếu người dẫn đầu "
                               "bảng không đạt mốc 80% thì suất thưởng chuyển xuống người kế tiếp đủ điều kiện. "
                               "Xếp hạng dựa trên trung bình thứ hạng của 3 tiêu chí: số đơn gán, "
                               "tỷ lệ GTC, và mức cải thiện so với kỳ trước. Tổng điểm càng nhỏ càng tốt. "
                               "Hãy nêu rõ ai xứng đáng tuyên dương, ai đang tụt hạng cần kèm cặp, "
                               "và có trường hợp nào xếp hạng cao nhưng trượt điều kiện 80% không.")

# ═══════════════════════════════════════════════════════════════════════
# TAB 6 — AI CỐ VẤN
# ═══════════════════════════════════════════════════════════════════════
# ═══════════════════════════════════════════════════════════════════════
# TRUY THU
# ═══════════════════════════════════════════════════════════════════════
def truy_thu_page() -> None:
    """Trang Truy thu: số tiền truy thu từng nhân viên và loại truy thu nhiều nhất (sheet Truy thu)."""
    tt = DF_TRUY_THU
    c = {k: pick_col(tt, keys, exclude=ex) for k, (keys, ex) in {
        "nv": ([["nhan vien"]], ()), "loai": ([["loai truy thu"]], ()),
        "hinh_thuc": ([["hinh thuc"]], ()), "ban_dau": ([["so tien ban dau"]], ()),
        "dieu_chinh": ([["dieu chinh"]], ()), "da": ([["da truy thu"]], ()),
        "con": ([["can truy thu them"]], ()), "hoan": ([["can hoan"]], ()),
        "ma_don": ([["ma don hang"]], ()), "nghi": ([["ngay nghi viec"]], ()),
    }.items()}
    if tt.empty or not (c["nv"] and c["loai"] and c["ban_dau"]):
        note("Chưa đọc được sheet Truy thu (cần các cột Nhân viên, Loại truy thu, Số tiền ban đầu).")
        return

    r1, r2, r3 = st.columns([1.1, 1.3, 1.3])
    with r1:
        bc_tt = st.selectbox("Bưu cục", ALL_BC, key="bc_tt")
    d = tt if bc_tt == "Tất cả" else tt[tt["Bưu Cục"].map(norm) == norm(bc_tt)]
    d = d.assign(MaNV=d[c["nv"]].map(staff_id))
    with r3:      # chọn khoảng ngày trước để danh sách nhân viên chỉ gồm người có khoản truy thu trong khoảng đó
        tt_max = tt["Ngày"].max() if tt["Ngày"].notna().any() else REF_DATE
        a_tt, b_tt = date_range_picker("Khoảng ngày kết luận truy thu", tt_max.replace(day=1), tt_max,
                                       "date_tt", max_d=tt_max)
    d = d[(d["Ngày"] >= a_tt) & (d["Ngày"] <= b_tt)]
    ten_nv = d.groupby("MaNV")[c["nv"]].last().map(staff_label)
    tt_opts = ["Tất cả"] + sorted(ten_nv)
    if st.session_state.get("nv_tt") not in tt_opts:
        st.session_state["nv_tt"] = "Tất cả"
    with r2:
        nv_tt = st.selectbox("Nhân viên", tt_opts, key="nv_tt",
                             help=f"{len(ten_nv)} nhân viên có khoản truy thu trong khoảng ngày đã chọn")
    if nv_tt != "Tất cả":
        d = d[d["MaNV"].map(ten_nv) == nv_tt]

    num = lambda k: (pd.to_numeric(d[c[k]], errors="coerce").fillna(0) if c[k]   # noqa: E731
                     else pd.Series(0.0, index=d.index))
    d = d.assign(_phai=num("ban_dau") + num("dieu_chinh"), _da=num("da"), _con=num("con"),
                 _loai=d[c["loai"]].astype(str).str.strip())
    if d.empty:
        note(f"Không có khoản truy thu nào từ {a_tt:%d/%m/%Y} đến {b_tt:%d/%m/%Y}.")
        return

    section(f"Tổng quan truy thu {a_tt:%d/%m/%Y} – {b_tt:%d/%m/%Y}")
    by_loai = (d.groupby("_loai").agg(so_vu=("_phai", "size"), tien=("_phai", "sum"))
               .sort_values(["tien", "so_vu"], ascending=False))
    top_loai = by_loai.index[0]
    k1, k2, k3 = st.columns(3)
    tt_ngay = d.groupby(d["Ngày"].dt.normalize())[["_phai", "_da", "_con"]].sum()
    for col, (t, v, sub, acc, sp, hib) in zip((k1, k2, k3), (
            ("Tổng phải truy thu (VNĐ)", fmt_money(d["_phai"].sum()),
             f"{len(d)} khoản · {d['MaNV'].nunique()} nhân viên", True, spark_by_day(tt_ngay["_phai"]), False),
            ("Đã truy thu (VNĐ)", fmt_money(d["_da"].sum()),
             f"{d['_da'].sum() / d['_phai'].sum() * 100:.0f}% số phải thu" if d["_phai"].sum() else "", False,
             spark_by_day(tt_ngay["_da"]), True),
            ("Còn phải truy thu (VNĐ)", fmt_money(d["_con"].sum()),
             f"{int((d['_con'] > 0).sum())} khoản chưa thu đủ", False, spark_by_day(tt_ngay["_con"]), False))):
        with col:
            # Truy thu: tiền phải thu / còn nợ tăng là xấu (đỏ); tiền đã thu tăng là tốt.
            st.markdown(metric_card(t, v, None, "đ", hib, sub=sub, accent=acc, ky=fmt_ky(a_tt, b_tt), spark=sp),
                        unsafe_allow_html=True)

    # Hàng dưới: loại truy thu nhiều tiền nhất và nhiều khoản nhất (tên loại dài nên để ô rộng).
    loai_khoan = by_loai["so_vu"].idxmax()
    tong_phai = d["_phai"].sum()
    l1, l2 = st.columns(2)
    for col, (t, ten, sub) in zip((l1, l2), (
            ("Loại truy thu nhiều tiền nhất", top_loai,
             f"{fmt_money(by_loai['tien'].iloc[0])} · {int(by_loai['so_vu'].iloc[0])} khoản"
             + (f" · {by_loai['tien'].iloc[0] / tong_phai * 100:.0f}% tổng tiền" if tong_phai else "")),
            ("Loại truy thu nhiều khoản nhất", loai_khoan,
             f"{int(by_loai.loc[loai_khoan, 'so_vu'])} khoản · {fmt_money(by_loai.loc[loai_khoan, 'tien'])}"))):
        with col:
            st.markdown(metric_card(t, f"<span style='font-size:calc(24px * var(--fs))'>{esc(ten)}</span>",
                                    None, sub=sub), unsafe_allow_html=True)

    cL, cR = st.columns([1.3, 1])
    with cL:
        g = by_loai.sort_values("tien")
        fig_loai = go.Figure(go.Bar(
            x=g["tien"], y=g.index, orientation="h", marker_color=DANGER,
            text=[f"{money_label(v)} · {n} khoản" for v, n in zip(g["tien"], g["so_vu"])],
            textposition="outside", cliponaxis=False,
            hovertemplate="%{y}<br>%{x:,.0f} đ<extra></extra>"))
        fig_loai.update_layout(title="Số tiền truy thu theo loại", height=max(340, 42 * len(g) + 120),
                               margin=dict(l=10, r=130, t=60, b=40), showlegend=False)
        fig_loai.update_xaxes(title_text="VNĐ")
        fig_loai.update_yaxes(automargin=True)
        plot_chart(fig_loai, ky=fmt_ky(a_tt, b_tt), width="stretch")
    with cR:
        g_nv = (d.groupby("MaNV")["_phai"].sum().sort_values(ascending=False).head(10)
                .sort_values())
        fig_nv = go.Figure(go.Bar(
            x=g_nv.values, y=[ten_nv.get(m, m) for m in g_nv.index], orientation="h",
            marker_color=COL_MAIN, text=[money_label(v) for v in g_nv.values],
            textposition="outside", cliponaxis=False,
            hovertemplate="%{y}<br>%{x:,.0f} đ<extra></extra>"))
        fig_nv.update_layout(title="Top 10 nhân viên bị truy thu nhiều nhất",
                             height=max(340, 42 * len(g_nv) + 120),
                             margin=dict(l=10, r=90, t=60, b=40), showlegend=False)
        fig_nv.update_xaxes(title_text="VNĐ")
        fig_nv.update_yaxes(automargin=True)
        plot_chart(fig_nv, ky=fmt_ky(a_tt, b_tt), width="stretch")

    def ds_ma_don(by: str) -> pd.Series:
        """Các mã đơn hàng (không lặp) của từng nhóm, nối bằng dấu phẩy."""
        ma = d[c["ma_don"]].astype(str).str.strip()
        return (d.assign(_ma=ma)[~ma.isin(["", "nan", "-"])]
                .groupby(by)["_ma"].agg(lambda x: ", ".join(dict.fromkeys(x))))

    section("Số tiền truy thu theo nhân viên")
    loai_nv = d.groupby(["MaNV", "_loai"])["_phai"].sum().reset_index().sort_values("_phai")
    loai_chinh = loai_nv.groupby("MaNV")["_loai"].last()
    agg_cols = {"Bưu cục": ("Bưu Cục", "last"), "Số khoản": ("_phai", "size"),
                "Phải truy thu (đ)": ("_phai", "sum"), "Đã truy thu (đ)": ("_da", "sum"),
                "Còn phải thu (đ)": ("_con", "sum")}
    if c["nghi"]:
        agg_cols["Ngày nghỉ việc"] = (c["nghi"], "last")
    t = d.groupby("MaNV").agg(**agg_cols)
    t.insert(0, "Nhân viên", t.index.map(lambda m: ten_nv.get(m, m)))
    t["Loại nhiều nhất"] = t.index.map(loai_chinh)
    if c["ma_don"]:
        t["Mã đơn hàng"] = ds_ma_don("MaNV").reindex(t.index).fillna("")
    t = t.sort_values("Phải truy thu (đ)", ascending=False).reset_index(drop=True)
    if "Ngày nghỉ việc" in t.columns:
        t["Ngày nghỉ việc"] = t["Ngày nghỉ việc"].replace({"-": "", "nan": ""})
    cot = ["Nhân viên", "Phải truy thu (đ)", "Còn phải thu (đ)", "Đã truy thu (đ)", "Số khoản", "Bưu cục"]
    t = t[cot + [k for k in t.columns if k not in cot]]
    st.dataframe(vn_so(t, ("Số khoản", "Phải truy thu (đ)", "Đã truy thu (đ)", "Còn phải thu (đ)")),
                 hide_index=True, width="stretch",
                 column_config={"Nhân viên": st.column_config.TextColumn(pinned=True)})

    section("Theo loại truy thu")
    hinh = (d.pivot_table(index="_loai", columns=c["hinh_thuc"], values="_phai", aggfunc="sum",
                          fill_value=0) if c["hinh_thuc"] else pd.DataFrame(index=by_loai.index))
    bl = by_loai.rename(columns={"so_vu": "Số khoản", "tien": "Phải truy thu (đ)"})
    bl["Tỷ trọng"] = bl["Phải truy thu (đ)"] / bl["Phải truy thu (đ)"].sum() * 100
    bl = bl.join(hinh.add_prefix("Hình thức: ").add_suffix(" (đ)"))
    if c["ma_don"]:
        bl["Mã đơn hàng"] = ds_ma_don("_loai").reindex(bl.index).fillna("")
    bl.insert(0, "Loại truy thu", bl.index)
    st.dataframe(vn_so(bl.reset_index(drop=True), [k for k in bl.columns if k.endswith("(đ)") or k == "Số khoản"]),
                 hide_index=True, width="stretch",
                 column_config={"Tỷ trọng": st.column_config.NumberColumn(format="%.1f%%")})

    section(f"Chi tiết {len(d)} khoản truy thu")
    cols = ["Ngày", c["nv"], "_phai", "_con", "_da", c["ma_don"], "Bưu Cục", c["loai"], c["hinh_thuc"]]
    ct = (d[[x for x in cols if x]].sort_values("Ngày", ascending=False)
          .rename(columns={"Ngày": "Ngày kết luận", "Bưu Cục": "Bưu cục", "_phai": "Phải truy thu (đ)",
                           "_da": "Đã truy thu (đ)", "_con": "Còn phải thu (đ)"}))
    ct[c["nv"]] = ct[c["nv"]].map(staff_label)
    st.dataframe(vn_so(ct, [k for k in ct.columns if k.endswith("(đ)")]), hide_index=True, width="stretch",
                 column_config={"Ngày kết luận": st.column_config.DateColumn(format="DD/MM/YYYY"),
                                c["nv"]: st.column_config.TextColumn(pinned=True)})


if PAGE == "truy_thu":
    with st.container():
        truy_thu_page()


# ═══════════════════════════════════════════════════════════════════════
# KIỂM SOÁT HÀNG
# ═══════════════════════════════════════════════════════════════════════
# Sheet kiểm soát hàng: NGÀY | TÊN NHÂN VIÊN (tên gọi, vd. "Như") | MÃ ĐƠN | COD | TRẠNG THÁI | GHI CHÚ | note.
# Mỗi dòng là một đơn được ghi kiểm soát trong ngày; cùng mã đơn ghi ở nhiều ngày là đơn còn tồn nhiều ngày.
# Sheet chưa có cột bưu cục: mọi tên nhân viên đều khớp nhân viên (QBI) Đồng Thuận nên gán bưu cục đó.
# Sheet có thêm cột "Bưu cục" thì dashboard tự lấy theo cột đó.
KSH_LINK = "https://docs.google.com/spreadsheets/d/1tq_tuyeSePUs2vtVMINEnfiiDr4qsZDCyTwEdU1qQZ8/edit?gid=0"
KSH_BC = "(QBI) Đồng Thuận"


def ksh_ngay(raw: pd.Series) -> pd.Series:
    """Ngày của sheet kiểm soát hàng LUÔN là ngày/tháng/năm ("01/11/2026"). Không dùng parse_dates chung:
    hàm đó thử tháng/ngày trước, nên khi sheet mới có ngày 1–12 thì "01/11" bị đọc thành 11/01.
    Ô thiếu năm ("22/11"), ngày không có thật ("31/11/2026") hoặc năm vô lý -> NaT (báo riêng)."""
    s = raw.fillna("").astype(str).str.strip()
    p = pd.to_datetime(s, format="%d/%m/%Y", errors="coerce")
    for fmt in ("%d/%m/%y", "%d-%m-%Y", "%Y-%m-%d"):
        p = p.fillna(pd.to_datetime(s, format=fmt, errors="coerce"))
    hop_ly = p.dt.year.between(2020, TODAY_VN.year + 1)
    return p.where(hop_ly)


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def ksh_data() -> dict:
    """Đọc sheet kiểm soát hàng, giữ nguyên chữ (mã đơn, trạng thái, ghi chú).
    Trả {"d": các dòng có mã đơn và ngày đọc được, "loi_ngay": dòng có mã đơn nhưng ngày không đọc được,
    "loi": lý do nếu không đọc được sheet}."""
    rong = {"d": pd.DataFrame(), "loi_ngay": pd.DataFrame(), "loi": None}
    try:
        resp = requests.get(make_csv_url(KSH_LINK), timeout=30)
        resp.raise_for_status()
        raw = pd.read_csv(io.BytesIO(resp.content), dtype=str)
    except Exception as exc:  # noqa: BLE001
        return {**rong, "loi": type(exc).__name__}
    raw.columns = [str(c).strip() for c in raw.columns]
    g = lambda keys, ex=(): pick_col(raw, keys, exclude=ex)   # noqa: E731
    c_ngay, c_nv, c_ma = g([["ngay"]]), g([["nhan vien"], ["ten"]]), g([["ma don"], ["ma"]])
    if not (c_ngay and c_nv and c_ma):
        return {**rong, "loi": "thiếu cột NGÀY / TÊN NHÂN VIÊN / MÃ ĐƠN"}
    c_cod, c_tt, c_gc, c_note, c_bc = g([["cod"]]), g([["trang thai"]]), g([["ghi chu"]]), g([["note"]]), g([["buu cuc"]])
    txt = lambda c: raw[c].fillna("").astype(str).str.strip() if c else pd.Series("", index=raw.index)  # noqa: E731
    d = pd.DataFrame({
        "_i": np.arange(len(raw)), "Ngày": ksh_ngay(raw[c_ngay]), "Ngày ghi": txt(c_ngay), "NV": txt(c_nv),
        # mã đơn: bỏ MỌI khoảng trắng ("AAA 333" = "AAA333"), viết hoa
        "Mã đơn": txt(c_ma).str.replace(r"\s+", "", regex=True).str.upper(),
        "COD": pd.to_numeric(_parse_num_col(raw[c_cod]), errors="coerce") if c_cod else np.nan,
        "Trạng thái": txt(c_tt),
        "Ghi chú": (txt(c_gc) + " " + txt(c_note)).str.strip(),
        "Bưu Cục": (txt(c_bc).map(lambda v: _BC_CANON.get(norm(v), v) or KSH_BC) if c_bc else KSH_BC)})
    d = d[d["Mã đơn"] != ""]        # bỏ dòng tiêu đề ngày ("1/11") và dòng trống
    return {"d": d[d["Ngày"].notna()].reset_index(drop=True),
            "loi_ngay": d[d["Ngày"].isna()].reset_index(drop=True), "loi": None}


_DAU_THANH = {"̀", "́", "̃", "̉", "̣"}     # huyền, sắc, ngã, hỏi, nặng


def ten_co_dau(text: str) -> str:
    """Tên giữ dấu để so khớp: chữ thường, dấu thanh dồn về cuối mỗi chữ nên "Hoạ" = "Họa", "Thuỷ" = "Thủy",
    nhưng "Phương" khác "Phượng", "Họa" khác "Hòa" (bỏ hết dấu thì các cặp này trùng nhau)."""
    out = []
    for w in str(text).lower().split():
        w = unicodedata.normalize("NFD", w)
        thanh = "".join(c for c in w if c in _DAU_THANH)
        out.append(unicodedata.normalize("NFC", "".join(c for c in w if c not in _DAU_THANH)) + thanh)
    return " ".join(out)


def ksh_ten_nv(d: pd.DataFrame) -> dict[tuple[str, str], str]:
    """(bưu cục, tên gọi trên sheet) -> "mã · họ tên" của nhân viên CÙNG bưu cục (sheet Lương / Năng suất).
    Ghép theo từng bưu cục: cùng tên gọi "Phương" ở hai bưu cục là hai người khác nhau.
    - So giữ dấu trước (Phương ≠ Phượng), không ai khớp mới so bỏ dấu.
    - Khớp nhiều người: bỏ người khớp đúng một tên gọi dài hơn có trên sheet ("Sơn" bỏ "Hồ Thanh Sơn" vì có
      "Thanh Sơn"); còn nhiều người thì chọn người có làm trong khoảng ngày của sheet.
    - Vẫn không xác định được: giữ tên gọi, các cách viết khác nhau ("Thuỷ"/"Thủy", "BÌnh") gộp về một cách viết."""
    ds, co_lam = [], set()
    for f in (DF_LUONG_NGAY, DF_NSGTC):
        c = pick_col(f, [["nhan vien"]])
        if not c or f.empty:
            continue
        if "Bưu Cục" in f.columns:
            ds += list(f[[c, "Bưu Cục"]].dropna().itertuples(index=False, name=None))
        if "Ngày" in f.columns and not d.empty:
            m = (f["Ngày"] >= d["Ngày"].min()) & (f["Ngày"] <= d["Ngày"].max())
            co_lam |= set(f.loc[m, c].map(staff_id))
    bo_ma = lambda t: re.sub(r"^\d+\s*[_\-]\s*", "", str(t))   # noqa: E731
    out: dict[tuple[str, str], str] = {}
    for bc in d["Bưu Cục"].unique():
        nv_bc: dict[str, str] = {}
        for ten, b in ds:
            if norm(b) == norm(bc):
                nv_bc.setdefault(staff_id(ten), ten)
        goi_bc = [x for x in d.loc[d["Bưu Cục"] == bc, "NV"].unique() if x.strip()]
        for khoa in (ten_co_dau, norm):
            ngan_k = {khoa(x) for x in goi_bc}
            ho_ten = {t: khoa(bo_ma(t)) for t in nv_bc.values()}
            for goi in goi_bc:
                k = khoa(goi)
                if not k or (bc, goi) in out:
                    continue
                ung = [t for t, ht in ho_ten.items() if ht.endswith(" " + k)]
                gon = [t for t in ung if not any(o != k and o.endswith(" " + k) and ho_ten[t].endswith(" " + o)
                                                 for o in ngan_k)]
                ung = gon or ung
                if len(ung) > 1:
                    ung = [t for t in ung if staff_id(t) in co_lam] or ung
                if len(ung) == 1:
                    out[(bc, goi)] = staff_label(ung[0])
        # chưa ghép được: gộp các cách viết của cùng một tên gọi, lấy cách viết gặp nhiều nhất
        con = [x for x in d.loc[d["Bưu Cục"] == bc, "NV"] if x.strip() and (bc, x) not in out]
        cach_viet: dict[str, Counter] = {}
        for x in con:
            cach_viet.setdefault(ten_co_dau(x), Counter())[x.strip()] += 1
        for x in set(con):
            cv = cach_viet[ten_co_dau(x)]
            out[(bc, x)] = max(cv, key=lambda v: (cv[v], v == v.title()))
    return out


def _md_text(s: str) -> str:
    """Chữ người dùng gõ đưa vào st.caption/markdown: thoát ký tự định dạng để hiện đúng nguyên văn."""
    return re.sub(r"([\\`*_{}\[\]()#+\-.!<>|~$])", r"\\\1", str(s))


def _csv_an_toan(df: pd.DataFrame) -> bytes:
    """CSV tải về: ô chữ bắt đầu bằng = + - @ thêm dấu ' để Excel không chạy như công thức."""
    out = df.copy()
    for c in out.columns:
        if out[c].dtype == object:
            out[c] = out[c].map(lambda v: "'" + v if isinstance(v, str) and v[:1] in "=+-@" else v)
    return out.to_csv(index=False).encode("utf-8-sig")


def _gop_trung(d: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Cùng mã đơn ghi nhiều lần trong MỘT ngày (cùng bưu cục) là nhập trùng: gộp thành 1 dòng.
    Trạng thái lấy dòng có trạng thái ghi SAU CÙNG trên sheet; COD lấy ô đầu tiên có số; ghi chú gộp lại;
    nhân viên lấy người ghi đầu tiên (cột "Người ghi" liệt kê đủ). Trả (bảng đã gộp, bảng các nhóm trùng)."""
    d = d.sort_values("_i")
    khoa = ["Bưu Cục", "Ngày", "Mã đơn"]
    noi = lambda s: ", ".join(dict.fromkeys(x for x in s if x))   # noqa: E731
    g = d.groupby(khoa, sort=False).agg(
        _i=("_i", "min"), NV=("NV", "first"), **{"Nhân viên": ("Nhân viên", "first")},
        **{"Người ghi": ("Nhân viên", noi)},
        **{"Trạng thái": ("Trạng thái", lambda s: next((x for x in reversed(list(s)) if x), ""))},
        COD=("COD", "first"), **{"Ghi chú": ("Ghi chú", noi)}, **{"Số lần nhập": ("_i", "size")}).reset_index()
    g["_lk"] = g["Trạng thái"].map(lambda v: "luu kho" in norm(v))
    return g, g[g["Số lần nhập"] > 1]


def kiem_soat_page() -> None:
    """Trang Kiểm soát hàng: số đơn ghi kiểm soát theo ngày, theo nhân viên, đơn tồn nhiều ngày, lưu kho chờ trả."""
    kq = ksh_data()
    if kq["loi"]:
        note(f"Chưa đọc được sheet kiểm soát hàng ({kq['loi']}).")
        return
    d, loi_ngay = kq["d"], kq["loi_ngay"]
    if USER_BC:
        d = d[d["Bưu Cục"].map(norm) == norm(USER_BC)]
        loi_ngay = loi_ngay[loi_ngay["Bưu Cục"].map(norm) == norm(USER_BC)]
    if d.empty:
        note(f"Sheet kiểm soát hàng chưa có số liệu{' của ' + USER_BC if USER_BC else ''}. "
             f"Hiện sheet đang ghi cho {KSH_BC}.")
        return
    ten = ksh_ten_nv(d)
    d = d.assign(**{"Nhân viên": [ten.get((b, x), x.strip()) for b, x in zip(d["Bưu Cục"], d["NV"])]})

    r1, r2, r3 = st.columns([1.1, 1.3, 1.3])
    with r1:
        bc_k = st.selectbox("Bưu cục", ALL_BC, key="bc_ksh")
    if bc_k != "Tất cả":
        d = d[d["Bưu Cục"].map(norm) == norm(bc_k)]
        loi_ngay = loi_ngay[loi_ngay["Bưu Cục"].map(norm) == norm(bc_k)]
    if d.empty:
        note(f"Sheet kiểm soát hàng chưa có số liệu của {bc_k}. Hiện sheet đang ghi cho {KSH_BC}.")
        return
    d, trung = _gop_trung(d)
    k_max = d["Ngày"].max()
    with r3:
        a_k, b_k = date_range_picker("Khoảng ngày", k_max.replace(day=1), k_max, "date_ksh", max_d=k_max)
    dk_all = d[(d["Ngày"] >= a_k) & (d["Ngày"] <= b_k)]          # mọi nhân viên trong khoảng ngày
    nv_opts = ["Tất cả"] + sorted(dk_all["Nhân viên"].unique())
    if st.session_state.get("nv_ksh") not in nv_opts:
        st.session_state["nv_ksh"] = "Tất cả"
    with r2:
        nv_k = st.selectbox("Nhân viên", nv_opts, key="nv_ksh",
                            help=f"{len(nv_opts) - 1} nhân viên có đơn kiểm soát trong khoảng ngày đã chọn")
    cua_nv = (lambda f: f) if nv_k == "Tất cả" else (lambda f: f[f["Nhân viên"] == nv_k])   # noqa: E731
    dk, d_nv = cua_nv(dk_all), cua_nv(d)
    ky = fmt_ky(a_k, b_k)

    if not loi_ngay.empty:
        with st.expander(f"⚠️ {len(loi_ngay)} dòng có mã đơn nhưng ô NGÀY không đọc được (thiếu năm, sai ngày) "
                         "— chưa được tính, cần sửa lại trên sheet"):
            st.dataframe(loi_ngay[["Ngày ghi", "Mã đơn", "NV", "Trạng thái"]].rename(
                columns={"Ngày ghi": "Ô NGÀY trên sheet", "NV": "Tên nhân viên"}), hide_index=True, width="stretch")
    if dk.empty:
        note("Không có đơn kiểm soát nào trong khoảng ngày đã chọn.")
        return

    # ── Ô số ────────────────────────────────────────────────────────────
    # Chuỗi theo ngày trên MỌI ngày sheet có ghi (ngày nhân viên đang lọc không có đơn = 0), để đường xu hướng
    # và "so với ngày trước" không nhảy cóc qua ngày trống.
    ngay_sheet = pd.DatetimeIndex(sorted(d["Ngày"].unique()))
    theo_ngay = (d_nv.groupby("Ngày").agg(n=("Mã đơn", "size"), lk=("_lk", "sum"))
                 .reindex(ngay_sheet, fill_value=0))
    n_moi = pd.Timestamp(dk["Ngày"].max())
    truoc = [x for x in ngay_sheet if x < n_moi]
    n_hom = int(theo_ngay.loc[n_moi, "n"])
    n_truoc = int(theo_ngay.loc[truoc[-1], "n"]) if truoc else None
    trong_ky = theo_ngay.loc[(theo_ngay.index >= a_k) & (theo_ngay.index <= n_moi)]
    # Đơn ghi từ 2 ngày trở lên: đếm số ngày trên MỌI người ghi (một đơn có thể do nhiều người ghi),
    # rồi lấy những đơn của nhân viên đang lọc.
    so_ngay = dk_all.groupby("Mã đơn")["Ngày"].nunique()
    ma_nv = dk["Mã đơn"].unique()
    lap = so_ngay[so_ngay.index.isin(ma_nv) & (so_ngay >= 2)]
    lk_ma = dk.loc[dk["_lk"], "Mã đơn"].nunique()
    k1, k2, k3, k4 = st.columns(4)
    with k1:
        st.markdown(metric_card("Đơn kiểm soát · ngày (đơn)", fmt_int(n_hom),
                                (n_hom - n_truoc) if n_truoc is not None else None, "đơn", False, n_truoc is not None,
                                sub=(f"so với {pd.Timestamp(truoc[-1]):%d/%m}" if truoc
                                     else "chưa có ngày trước để so sánh"),
                                ky=f"Ngày {n_moi:%d/%m/%Y}", spark=spark_by_day(theo_ngay["n"].loc[:n_moi])),
                    unsafe_allow_html=True)
    with k2:
        st.markdown(metric_card("Lượt đơn kiểm soát (lượt)", fmt_int(len(dk)), None, "đơn", False, accent=True,
                                sub=f"{fmt_int(len(ma_nv))} mã đơn · {dk['Ngày'].nunique()} ngày", ky=ky,
                                spark=spark_by_day(trong_ky["n"])), unsafe_allow_html=True)
    with k3:
        st.markdown(metric_card("Đơn ghi từ 2 ngày trở lên (đơn)", fmt_int(len(lap)), None, "đơn", False,
                                sub=(f"lâu nhất {int(lap.max())} ngày · "
                                     f"{len(lap) / max(len(ma_nv), 1) * 100:.0f}% số mã đơn") if len(lap) else
                                "không có đơn tồn nhiều ngày", ky=ky), unsafe_allow_html=True)
    with k4:
        st.markdown(metric_card("Lưu kho chờ trả (đơn)", fmt_int(lk_ma), None, "đơn", False,
                                sub=f"{fmt_int(int(dk['_lk'].sum()))} lượt ghi trạng thái này", ky=ky,
                                spark=spark_by_day(trong_ky["lk"])), unsafe_allow_html=True)

    tr_k = cua_nv(trung[(trung["Ngày"] >= a_k) & (trung["Ngày"] <= b_k)])
    if not tr_k.empty:
        n_du = int((tr_k["Số lần nhập"] - 1).sum())
        with st.expander(f"Sheet có {n_du} dòng nhập trùng (cùng mã đơn, cùng ngày), dashboard chỉ tính 1 lần"):
            st.dataframe(tr_k[["Ngày", "Mã đơn", "Người ghi", "Trạng thái", "Số lần nhập"]]
                         .sort_values("Ngày", ascending=False), hide_index=True, width="stretch",
                         column_config={"Ngày": st.column_config.DateColumn(format="DD/MM/YYYY")})

    # ── Biểu đồ ─────────────────────────────────────────────────────────
    section(f"Đơn kiểm soát theo ngày và theo nhân viên · {ky}")
    g = dk.groupby("Ngày").agg(n=("Mã đơn", "size"), lk=("_lk", "sum")).reset_index()
    g["khac"] = g["n"] - g["lk"]
    nhieu = len(g) > 10
    fig = go.Figure()
    fig.add_trace(go.Bar(x=g["Ngày"], y=g["khac"], name="Đơn kiểm soát khác", marker_color=COL_VOL,
                         hovertemplate="%{x|%d/%m}<br>Khác %{y:,.0f} đơn<extra></extra>"))
    # nhãn tổng ghi trên đỉnh cột (trace trên cùng), nhiều ngày thì xoay dọc cho khỏi đè nhau
    fig.add_trace(go.Bar(x=g["Ngày"], y=g["lk"], name="Lưu kho chờ trả", marker_color=DANGER,
                         text=[fmt_int(v) for v in g["n"]], textposition="outside", cliponaxis=False,
                         textangle=-90 if nhieu else 0, textfont=dict(color=TEXT, **LABEL_FONT),
                         hovertemplate="%{x|%d/%m}<br>Lưu kho chờ trả %{y:,.0f} đơn<extra></extra>"))
    fig.update_yaxes(title_text="Số đơn", range=[0, float(g["n"].max()) * (1.3 if nhieu else 1.2) or 1])
    fig.update_layout(title="Số đơn kiểm soát theo ngày", barmode="stack", height=400, bargap=0.3,
                      uniformtext_minsize=8, legend=dict(orientation="h", y=-0.25), margin=dict(l=70, r=30, b=100))
    plot_chart(fig, width="stretch")

    # Phân bổ theo bưu cục: lượt ghi, số mã đơn, đơn ghi từ 2 ngày trở lên
    if dk["Bưu Cục"].nunique() > 1:
        so_ngay_bc = dk_all.groupby(["Bưu Cục", "Mã đơn"])["Ngày"].nunique().reset_index()
        pb = (dk.groupby("Bưu Cục").agg(n=("Mã đơn", "size"), ma=("Mã đơn", "nunique"), lk=("_lk", "sum"))
              .join(so_ngay_bc[so_ngay_bc["Ngày"] >= 2].groupby("Bưu Cục").size().rename("lap"))
              .fillna({"lap": 0}).reset_index().sort_values("n"))
        fig_bc = go.Figure()
        fig_bc.add_trace(go.Bar(x=pb["n"], y=pb["Bưu Cục"], orientation="h", name="Lượt ghi",
                                marker_color=[mau_bc(b) or COL_MAIN for b in pb["Bưu Cục"]],
                                text=[f"{fmt_int(n)} lượt · {fmt_int(m)} mã · {fmt_int(l)} đơn từ 2 ngày"
                                      for n, m, l in zip(pb["n"], pb["ma"], pb["lap"])],
                                textposition="outside", cliponaxis=False,
                                hovertemplate="%{y}<br>%{x:,.0f} lượt ghi<extra></extra>"))
        fig_bc.update_xaxes(range=[0, float(pb["n"].max()) * 1.9 or 1])
        fig_bc.update_layout(title="Phân bổ đơn kiểm soát theo bưu cục", showlegend=False,
                             height=max(240, 60 * len(pb) + 150), margin=dict(l=10, r=30, t=80, b=40))
        plot_chart(fig_bc, ky=ky, width="stretch")
    else:
        st.caption(f"Sheet kiểm soát hàng hiện chỉ ghi cho {esc(str(dk['Bưu Cục'].iloc[0]))}; "
                   "khi có thêm bưu cục, trang tự hiện phân bổ theo bưu cục.")

    nv = (dk.groupby("Nhân viên").agg(n=("Mã đơn", "size"), lk=("_lk", "sum"), ma=("Mã đơn", "nunique"))
            .reset_index().sort_values("n"))
    ten_hien = nv["Nhân viên"].map(esc)      # tên lấy từ sheet: không cho Plotly hiểu thẻ HTML
    fig_nv = go.Figure()
    fig_nv.add_trace(go.Bar(x=nv["n"] - nv["lk"], y=ten_hien, orientation="h", name="Đơn kiểm soát khác",
                            marker_color=COL_VOL, hovertemplate="%{y}<br>Khác %{x:,.0f} lượt<extra></extra>"))
    fig_nv.add_trace(go.Bar(x=nv["lk"], y=ten_hien, orientation="h", name="Lưu kho chờ trả",
                            marker_color=DANGER, hovertemplate="%{y}<br>Lưu kho chờ trả %{x:,.0f} lượt<extra></extra>"))
    fig_nv.add_trace(go.Scatter(x=nv["n"], y=ten_hien, mode="text", hoverinfo="skip", showlegend=False,
                                text=[f" {fmt_int(a)} · {fmt_int(m)} mã" for a, m in zip(nv["n"], nv["ma"])],
                                textposition="middle right", textfont=dict(color=TEXT, size=12), cliponaxis=False))
    fig_nv.update_xaxes(title_text=None, range=[0, float(nv["n"].max()) * 1.45 or 1])
    fig_nv.update_yaxes(automargin=True, tickfont=dict(size=12))
    fig_nv.update_layout(title="Số đơn kiểm soát theo nhân viên (lượt · số mã đơn)", barmode="stack",
                         showlegend=True, bargap=0.3, height=max(300, 34 * len(nv) + 160),
                         legend=dict(orientation="h", y=-0.12), margin=dict(l=10, r=40, t=80, b=60))
    plot_chart(fig_nv, ky=ky, width="stretch")

    cao = lambda n, tran: min(38 + 35 * n + 3, tran)   # noqa: E731  (chiều cao bảng vừa đủ số dòng)

    # ── Đơn tồn nhiều ngày ──────────────────────────────────────────────
    section(f"Đơn ghi kiểm soát từ 2 ngày trở lên ({fmt_int(len(lap))} đơn)")
    if lap.empty:
        note("Không có đơn nào bị ghi kiểm soát từ 2 ngày trở lên trong khoảng ngày đã chọn.")
    else:
        x = dk_all[dk_all["Mã đơn"].isin(lap.index)].sort_values(["Ngày", "_i"])
        tt_cuoi = x[x["Trạng thái"] != ""].groupby("Mã đơn")["Trạng thái"].last()
        bl = (x.groupby("Mã đơn").agg(**{"Bưu Cục": ("Bưu Cục", "last"),
                                          "Số ngày": ("Ngày", "nunique"), "Ngày đầu": ("Ngày", "min"),
                                          "Ngày cuối": ("Ngày", "max"),
                                          "Nhân viên": ("Người ghi", lambda s: ", ".join(
                                              dict.fromkeys(y for v in s for y in v.split(", ") if y)))})
                .assign(**{"Trạng thái": lambda t: t.index.map(tt_cuoi).fillna("")})
                .sort_values(["Số ngày", "Ngày cuối"], ascending=[False, False]).reset_index())
        bl = bl.rename(columns={"Nhân viên": "Nhân viên ghi (phụ trách)"})
        bl["Bưu Cục"] = bl["Bưu Cục"].astype(str).str.replace("(QBI) ", "", regex=False)

        def to_mau(v):
            """2 ngày vàng · 3 ngày cam · từ 4 ngày đỏ (nền nhạt, chữ đậm)."""
            return ("background-color:#FDECEE;color:#B02A37;font-weight:800" if v >= 4 else
                    "background-color:#FFE8CC;color:#B86200;font-weight:800" if v == 3 else
                    "background-color:#FFF8DB;color:#8A6D00;font-weight:700")
        st.markdown("<div style='font-size:13px;color:#6C757D;margin-bottom:4px'>Cột <b>Số ngày</b>: "
                    "<span style='background:#FFF8DB;padding:1px 6px;border-radius:4px'>2 ngày</span> "
                    "<span style='background:#FFE8CC;padding:1px 6px;border-radius:4px'>3 ngày</span> "
                    "<span style='background:#FDECEE;padding:1px 6px;border-radius:4px'>từ 4 ngày</span> — tồn càng "
                    "lâu càng cần xử lý dứt điểm.</div>", unsafe_allow_html=True)
        st.dataframe(bl.style.map(to_mau, subset=["Số ngày"]), hide_index=True, width="stretch",
                     height=cao(len(bl), 420),
                     column_config={"Mã đơn": st.column_config.TextColumn(pinned=True),
                                    "Ngày đầu": st.column_config.DateColumn(format="DD/MM/YYYY"),
                                    "Ngày cuối": st.column_config.DateColumn(format="DD/MM/YYYY")})

    # ── Danh sách chi tiết ──────────────────────────────────────────────
    section("Danh sách đơn kiểm soát")
    q = re.sub(r"\s+", "", st.text_input("Tìm mã đơn", key="ksh_q",
                                         placeholder="Gõ một phần mã đơn, vd. GYMA")).upper()
    ct = dk if not q else dk[dk["Mã đơn"].str.contains(re.escape(q), na=False)]
    ct = ct.sort_values(["Ngày", "Nhân viên", "_i"], ascending=[False, True, True]).assign(
        COD=lambda t: t["COD"].map(lambda v: fmt_int(v) if pd.notna(v) else ""))   # 1.250.000, ô trống để trống
    cols = ["Ngày", "Mã đơn"] + (["Bưu Cục"] if bc_k == "Tất cả" else []) + ["Nhân viên", "Trạng thái", "COD", "Ghi chú"]
    cols = [c for c in cols if c not in ("COD", "Ghi chú") or (ct[c] != "").any()]
    ct = ct[cols]
    st.caption(f"{fmt_int(len(ct))} dòng" + (f" có mã chứa \"{_md_text(q)}\"" if q else ""))
    st.dataframe(ct, hide_index=True, width="stretch", height=cao(len(ct), 460),
                 column_config={"Ngày": st.column_config.DateColumn(format="DD/MM/YYYY"),
                                "Mã đơn": st.column_config.TextColumn(width="medium", pinned=True)})
    st.download_button("TẢI CSV DANH SÁCH", _csv_an_toan(ct),
                       f"kiem_soat_hang_{a_k:%Y%m%d}_{b_k:%Y%m%d}.csv", "text/csv", key="dl_ksh",
                       on_click="ignore")


if PAGE == "kiem_soat_hang":
    with st.container():
        kiem_soat_page()


# ═══════════════════════════════════════════════════════════════════════
# CAPACITY & DỰ BÁO NHÂN SỰ (trang van_hanh_event; trước đây là Vận hành Event cao điểm 11.11)
# ═══════════════════════════════════════════════════════════════════════
# Ba tab báo cáo dựng sẵn trong file Năng suất: mỗi tab gồm nhiều khối bảng xếp dọc (tiêu đề
# "1. …", "2. …"), không phải bảng phẳng, nên đọc nguyên lưới ô rồi tách từng khối.
_EVENT_SHEET = "https://docs.google.com/spreadsheets/d/1OemA7cIZM-5AAvsnQuQphNArKw43de27W75Z-Ri6BcQ/edit?gid="
EVENT_LINKS = {
    "cao_diem": _EVENT_SHEET + "1111",   # Vận hành hằng ngày (trước là "Cao điểm 11.11")
    "tuyen": _EVENT_SHEET + "1114",      # Cảnh báo tuyến
    "capacity": _EVENT_SHEET + "1115",   # Capacity nhập BC: đơn nhập từng ngày (Thực / Dự báo)
}
# Tab "Tính nhân sự" (gid 1113) đã bị xoá khỏi sheet: định mức hàng về/NV nay nhập tay ở khối 1 tab
# Vận hành hằng ngày; dashboard không đọc tab đó nữa.


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def load_grid(key: str) -> pd.DataFrame:
    """Lưới ô nguyên trạng của một tab báo cáo (mọi ô là chữ, ô trống là '')."""
    resp = requests.get(make_csv_url(EVENT_LINKS[key]), timeout=30)
    resp.raise_for_status()
    g = pd.read_csv(io.BytesIO(resp.content), header=None, dtype=str, keep_default_na=False)
    return g.apply(lambda c: c.str.strip())


def grid_param(g: pd.DataFrame, label: str) -> str:
    """Giá trị ô ngay bên phải ô có chữ `label` (vùng thông số). Nhãn có thể nằm ở cột A hoặc ở cột khác
    (vd. %GTC đạt thưởng, Thưởng/người/ngày nằm ở cột G, giá trị ở cột H)."""
    for j in range(g.shape[1] - 1):
        hit = g.index[g.iloc[:, j].astype(str).str.strip() == label]
        if len(hit):
            return g.iat[hit[0], j + 1]
    return ""


def grid_block(g: pd.DataFrame, header_first: str, title: str | None = None) -> pd.DataFrame:
    """Tách một khối bảng: tìm dòng tiêu đề cột (ô đầu = `header_first`, nằm sau dòng tiêu đề khối
    `title` nếu có), lấy các dòng bên dưới cho tới dòng có ô đầu trống hoặc tiêu đề khối kế tiếp.
    Cột 'Bưu cục' đổi tên thành 'Bưu Cục' cho khớp bộ lọc chung (only_bc, AI cố vấn)."""
    start = 0
    if title:
        t = g.index[g[0].str.startswith(title)]
        if not len(t):
            return pd.DataFrame()
        start = t[0] + 1
    h = [i for i in g.index[start:] if g.iat[i, 0] == header_first]
    if not h:
        return pd.DataFrame()
    h = h[0]
    cols = [(j, c) for j, c in enumerate(g.iloc[h]) if c]
    rows = []
    for i in range(h + 1, len(g)):
        first = g.iat[i, 0]
        if not first or re.match(r"^\d+\.\s", first):
            break
        rows.append([g.iat[i, j] for j, _ in cols])
    out = pd.DataFrame(rows, columns=[c for _, c in cols])
    return out.rename(columns={"Bưu cục": "Bưu Cục"})


def to_num(df: pd.DataFrame, skip=("Bưu Cục", "Nhân viên", "Nhân viên (tuyến)", "Ngày", "Cảnh báo",
                                   "Hướng xử lý", "Ngày cao nhất")) -> pd.DataFrame:
    """Ép các cột số kiểu Việt Nam ('1.696', '53,5%', '1,0', '1,45x') sang số; cột chữ giữ nguyên."""
    d = df.copy()
    for c in d.columns:
        if c not in skip:
            d[c] = d[c].map(lambda v: parse_num(str(v).rstrip("x")) if str(v).strip() else np.nan)
    return d


def bo_tong(df: pd.DataFrame) -> pd.DataFrame:
    return df[df["Bưu Cục"] != "Tổng"] if not df.empty and "Bưu Cục" in df.columns else df


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def event_data() -> dict:
    """Mọi khối của 3 tab event, đã tách và ép số. Lỗi đọc sheet nào thì khối đó rỗng (kèm lý do)."""
    out, loi = {}, {}
    grids = {}
    for k in EVENT_LINKS:
        try:
            grids[k] = load_grid(k)
        except Exception as exc:  # noqa: BLE001
            grids[k], loi[k] = pd.DataFrame(), f"{type(exc).__name__}: {exc}"
    cd, tu, cap = grids["cao_diem"], grids["tuyen"], grids["capacity"]
    if not cd.empty:
        out["tieu_de"] = cd.iat[0, 0]
        # Khối 1: định mức nhân sự (NV giao 7 ngày, hàng về TB / cao nhất 7 ngày, NV cần, hàng về/NV định mức)
        pk = to_num(grid_block(cd, "Bưu cục", "1."))
        # bỏ dòng ghi chú dưới bảng (ô đầu là câu chữ, các ô số trống)
        so_cot = [c for c in pk.columns if c != "Bưu Cục"]
        out["peak"] = pk[pk[so_cot].notna().any(axis=1)].reset_index(drop=True) if so_cot else pk
        t1 = cd.index[cd[0].str.startswith("1.")]
        out["peak_tieu_de"] = re.sub(r"^1\.\s*", "", cd.iat[t1[0], 0]) if len(t1) else ""
        # Bảng theo dõi từng ngày và %GTC nhân viên: dashboard tự tính từ sheet gốc (mọi ngày), không đọc khối 3, 4.
        out["params"] = {lb: grid_param(cd, lb) for lb in (
            "%GTC tối thiểu", "Ngày mới nhất có dữ liệu", "Số ngày hiển thị ở bảng 3", "Số ngày xét nhân viên",
            "Ngày bắt đầu theo dõi")}
        out["params"] = {k: v for k, v in out["params"].items() if v}
    if not tu.empty:
        out["tuyen"] = to_num(grid_block(tu, "Bưu cục"))
        out["ngay_xem"] = grid_param(tu, "Ngày xem")
        out["tuyen_params"] = {lb: grid_param(tu, lb) for lb in (
            "Tải tăng mạnh khi đơn gán gấp ngày thường", "Còn dư tải khi đơn gán dưới (so với ngưỡng bưu cục)",
            "Kỳ thường từ ngày", "Số ngày", "Số ngày tính ngưỡng nhân viên")}
    if not cap.empty:
        # Bảng phẳng: Ngày | Thứ | <một cột mỗi bưu cục> | Tổng 3 BC | Ngày lấy | Loại → dạng dài.
        hd = list(cap.iloc[0])
        c = cap.iloc[1:].copy()
        c.columns = hd
        c = c[c["Ngày"] != ""]
        bc_cols = [x for x in hd if x and x not in ("Ngày", "Thứ", "Ngày lấy", "Loại") and not x.startswith("Tổng")]
        long = c.melt(id_vars=["Ngày", "Thứ", "Ngày lấy", "Loại"], value_vars=bc_cols,
                      var_name="Bưu Cục", value_name="Đơn nhập")
        long["Bưu Cục"] = long["Bưu Cục"].map(lambda v: _BC_CANON.get(norm(f"(QBI) {v}"), f"(QBI) {v}"))
        long["Ngày"] = pd.to_datetime(long["Ngày"], format="%d/%m/%Y", errors="coerce")
        long["Đơn nhập"] = long["Đơn nhập"].map(lambda v: parse_num(v) if str(v).strip() else np.nan)
        out["capacity"] = long.dropna(subset=["Ngày"])
    out["loi"] = loi
    # Năm cho các ô ngày 'dd/mm' của bảng theo dõi: lấy từ ngày bắt đầu theo dõi.
    nam = re.search(r"(\d{4})", out.get("params", {}).get("Ngày bắt đầu theo dõi", "")) if out.get("params") else None
    out["nam"] = int(nam.group(1)) if nam else TODAY_VN.year
    return out


# ── Event tính lại TỪ DỮ LIỆU GỐC cho mọi ngày (không chỉ khoảng cố định của sheet) ──────────────
# Đã đối chiếu với tab Cao điểm 11.11 / Cảnh báo tuyến: cùng cách tính thì ra đúng số của sheet.
def _so_nguyen(v, mac_dinh: int) -> int:
    """Ô thông số kiểu số nguyên; trống hoặc không đọc được thì lấy mặc định (không lỗi int(NaN))."""
    x = parse_num(v) if v is not None else np.nan
    return int(x) if pd.notna(x) and x > 0 else mac_dinh


def ev_hv_nv(ev: dict) -> dict[str, float]:
    """Hàng về mỗi NV giao được theo bưu cục (dùng tính NV cần và làm ngưỡng tải của tuyến), tính ĐÚNG công thức
    tab Tính nhân sự: GTC/NV trung bình tuần cao điểm ÷ %GTC trên hàng về của kỳ thường. Không lấy số hiển thị
    của sheet vì CSV làm tròn (143 thay cho 143,42) làm lệch "NV cần" một người ở ngày sát ngưỡng."""
    out: dict[str, float] = {}
    pk = ev.get("peak")
    c_dm = next((x for x in pk.columns if norm(x).startswith("hang ve nv dinh muc")), None) \
        if pk is not None and not pk.empty else None
    if c_dm:     # sheet mới: định mức hàng về/NV nhập tay ở khối 1 tab Vận hành hằng ngày
        out = {norm(b): float(v) for b, v in zip(pk["Bưu Cục"], pk[c_dm]) if pd.notna(v) and v > 0}
        if out:
            return out
    nsn, pr = ev.get("ns_ngay"), ev.get("ns_params", {})
    tu = pd.to_datetime(pr.get("Ngày bắt đầu kỳ thường (làm mục tiêu %GTC)", ""), format="%d/%m/%Y", errors="coerce")
    so = _so_nguyen(pr.get("Số ngày kỳ thường"), 0)
    if nsn is not None and not nsn.empty and {"GTC", "NV đi giao"} <= set(nsn.columns) and pd.notna(tu) and so:
        gnv = (nsn.assign(_r=nsn["GTC"] / nsn["NV đi giao"].where(nsn["NV đi giao"] > 0))
                  .groupby(nsn["Bưu Cục"].map(norm))["_r"].mean())
        den = tu + pd.Timedelta(days=so - 1)
        ns = hr_daily(DF_NSGTC)
        gtc = ns[(ns["Ngày"] >= tu) & (ns["Ngày"] <= den)].groupby(ns["Bưu cục"].map(norm))["GTC"].sum()
        v = M_GTC[~M_GTC["Bưu Cục"].map(is_total_row) & (M_GTC["Ngày"] >= tu) & (M_GTC["Ngày"] <= den)]
        vol = v.groupby(v["Bưu Cục"].map(norm))["Trọng Số"].sum()
        for b, r in gnv.items():
            ty_le = gtc.get(b, 0) / vol.get(b, 0) if vol.get(b, 0) else 0
            if pd.notna(r) and r > 0 and ty_le > 0:
                out[b] = float(r / ty_le)
    if not out:      # thiếu số để tính lại: dùng số hiển thị của sheet (khối 1 tab Cao điểm)
        pk = ev.get("peak")
        c = next((x for x in pk.columns if norm(x).startswith("hang ve nv")), None) if pk is not None and not pk.empty else None
        if c:
            out = {norm(b): float(v) for b, v in zip(pk["Bưu Cục"], pk[c]) if pd.notna(v) and v > 0}
    return out


def ev_ngay_df(ev: dict, gtc_min: float) -> pd.DataFrame:
    """Mỗi bưu cục mỗi ngày: Hàng về (Volume sheet GTC tổng), Đơn gán / GTC / NV đi giao (sheet Năng suất
    nhân viên), Chưa gán, %GTC, Đơn gán/NV, NV cần (= hàng về ÷ hàng về mỗi NV, làm tròn lên), Cảnh báo."""
    ns = hr_daily(DF_NSGTC)
    ns = ns[ns["Gán"] > 0]
    g_ns = ns.groupby(["Ngày", "Bưu cục"]).agg(**{"Đơn gán": ("Gán", "sum"), "GTC": ("GTC", "sum"),
                                                  "NV đi giao": ("MaNV", "nunique")})
    v = M_GTC[~M_GTC["Bưu Cục"].map(is_total_row)]
    g_v = v.groupby(["Ngày", "Bưu Cục"])["Trọng Số"].sum().rename("Hàng về (Volume)")
    g_v.index = g_v.index.set_names(["Ngày", "Bưu cục"])
    d = pd.concat([g_v, g_ns], axis=1).reset_index().rename(columns={"Bưu cục": "Bưu Cục"})
    if d.empty:
        return d
    d[["Đơn gán", "GTC", "NV đi giao"]] = d[["Đơn gán", "GTC", "NV đi giao"]].fillna(0)
    d = d[(d["Hàng về (Volume)"].fillna(0) > 0) | (d["Đơn gán"] > 0)]
    d["Chưa gán"] = (d["Hàng về (Volume)"] - d["Đơn gán"]).clip(lower=0)
    d["%GTC"] = np.where(d["Đơn gán"] > 0, d["GTC"] / d["Đơn gán"].where(d["Đơn gán"] > 0) * 100, np.nan)
    d["Đơn gán/NV"] = np.where(d["NV đi giao"] > 0, d["Đơn gán"] / d["NV đi giao"].where(d["NV đi giao"] > 0), np.nan)
    hv = ev_hv_nv(ev)
    d["NV cần"] = [np.ceil(x / hv[norm(b)]) if norm(b) in hv and pd.notna(x) else np.nan
                   for x, b in zip(d["Hàng về (Volume)"], d["Bưu Cục"])]

    def canh_bao(r) -> str:
        cb = []
        if pd.notna(r["NV cần"]) and r["NV cần"] > r["NV đi giao"]:
            cb.append(f"Thiếu {int(r['NV cần'] - r['NV đi giao'])} NV")
        if pd.notna(r["%GTC"]) and r["%GTC"] < gtc_min:
            cb.append("GTC thấp")
        return ", ".join(cb) or "Ổn"
    d["Cảnh báo"] = d.apply(canh_bao, axis=1)
    cols = ["Ngày", "Bưu Cục", "Hàng về (Volume)", "Chưa gán", "Đơn gán", "GTC", "%GTC", "NV đi giao",
            "Đơn gán/NV", "NV cần", "Cảnh báo"]
    return d[cols].sort_values(["Ngày", "Bưu Cục"]).reset_index(drop=True)


def ev_tuyen_params(ev: dict) -> dict:
    """Thông số cảnh báo tuyến (tab Cảnh báo tuyến), có giá trị mặc định nếu sheet thiếu."""
    tp = ev.get("tuyen_params", {})
    tang = parse_num(tp.get("Tải tăng mạnh khi đơn gán gấp ngày thường", "")) or 130.0
    du = parse_num(tp.get("Còn dư tải khi đơn gán dưới (so với ngưỡng bưu cục)", "")) or 60.0
    tu = pd.to_datetime(tp.get("Kỳ thường từ ngày", ""), format="%d/%m/%Y", errors="coerce")
    so = _so_nguyen(tp.get("Số ngày"), 14)
    # Sheet mới: kỳ thường = <so> ngày liền trước ngày xem (B8 = ngày xem − số ngày); ngưỡng tải riêng từng NV
    # = đơn gán cao nhất trong <ng> ngày trước ngày xem mà vẫn đạt %GTC tối thiểu.
    ng = _so_nguyen(tp.get("Số ngày tính ngưỡng nhân viên"), 0)
    return {"tang": tang, "du": du, "tu": tu, "so": so, "nguong_ngay": ng, "lui": bool(ng) or pd.isna(tu)}


def ev_nguong_nv(d: pd.DataFrame, ngay, so_ngay: int, gtc_min: float) -> pd.Series:
    """Ngưỡng tải riêng từng nhân viên (MaNV -> đơn): đơn gán cao nhất trong <so_ngay> ngày TRƯỚC `ngay` mà %GTC
    ngày đó vẫn đạt mức tối thiểu (MAXIFS của tab Cảnh báo tuyến). `d` cần cột MaNV, Ngày, Gán, GTC."""
    if not so_ngay or d is None or d.empty:
        return pd.Series(dtype=float)
    ngay = pd.Timestamp(ngay)
    w = d[(d["Ngày"] >= ngay - pd.Timedelta(days=so_ngay)) & (d["Ngày"] < ngay)]
    w = w.groupby(["MaNV", "Ngày"])[["Gán", "GTC"]].sum().reset_index()
    w = w[(w["Gán"] > 0) & (w["GTC"] / w["Gán"].where(w["Gán"] > 0) * 100 >= gtc_min - 1e-9)]
    return w.groupby("MaNV")["Gán"].max()


def ev_du_bao(ev: dict, gtc_min: float) -> dict:
    """Dự báo nhân sự cho các ngày SAU ngày mới nhất có số liệu năng suất (n0).

    Hàng về ngày D = đơn nhập mới ngày D (Capacity, lần lấy dự báo mới nhất) + đơn GTB ngày D-1 (đơn gán − GTC:
    giao thất bại thì hôm sau phải gán giao lại). Đã đối chiếu số thực: lệch TB 11% (chỉ lấy đơn nhập: lệch 27%).
    - Ngày mai (n0 + 1): GTB là số thực của n0. Các ngày sau: GTB ước = hàng về dự kiến × tỷ lệ GTB 7 ngày gần nhất.
    - NV cần = hàng về dự kiến ÷ định mức hàng về/NV của bưu cục, làm tròn lên.
    - Từng nhân viên ngày mai: GTB của chính người đó hôm nay (quay lại tuyến) + phần đơn nhập mới chia theo tỷ trọng
      đơn gán 7 ngày gần nhất của người đó trong bưu cục (chỉ tính người có đi giao hôm nay). So với ngưỡng tải riêng
      (đơn gán cao nhất 30 ngày mà vẫn đạt %GTC tối thiểu; chưa có thì định mức bưu cục).
    Trả về {"n0", "bc": theo ngày × bưu cục, "nv": từng nhân viên ngày mai, "nguon": cách lấy đơn nhập ngày mai}."""
    rong = {"n0": pd.NaT, "bc": pd.DataFrame(), "nv": pd.DataFrame(), "nguon": {}}
    ns = hr_daily(DF_NSGTC)
    ns = ns[ns["Gán"] > 0]
    cap, hv = ev.get("capacity"), ev_hv_nv(ev)
    if ns.empty or cap is None or cap.empty or not hv:
        return rong
    n0 = pd.Timestamp(ns["Ngày"].max())
    hom = ns[ns["Ngày"] == n0]
    w7 = ns[(ns["Ngày"] > n0 - pd.Timedelta(days=7)) & (ns["Ngày"] <= n0)]
    cap = cap.copy()
    cap["_lay"] = pd.to_datetime(cap["Ngày lấy"], format="%d/%m/%Y", errors="coerce")
    thuc = cap[cap["Loại"] == "Thực"]
    fc = cap[cap["Loại"] != "Thực"]
    fc = fc[(fc["_lay"] == fc["_lay"].max()) & (fc["Ngày"] > n0)] if not fc.empty else fc
    lay_moi = fc["_lay"].max() if not fc.empty else pd.NaT
    ngay_fc = sorted(set(fc["Ngày"]) | {n0 + pd.Timedelta(days=1)})
    # chỉ lấy chuỗi ngày LIỀN NHAU từ ngày mai (thiếu một ngày thì không tính được GTB chuyển sang các ngày sau)
    lien = []
    for i, d in enumerate(ngay_fc):
        if d != n0 + pd.Timedelta(days=i + 1):
            break
        lien.append(d)
    hang, nguon = [], {}
    for bc, h in hom.groupby("Bưu cục"):
        dm = hv.get(norm(bc))
        if not dm:
            continue
        gtb = float((h["Gán"] - h["GTC"]).clip(lower=0).sum())
        w = w7[w7["Bưu cục"] == bc]
        ty_gtb = float((w["Gán"] - w["GTC"]).clip(lower=0).sum() / w["Gán"].sum()) if w["Gán"].sum() else 0.0
        t_bc = thuc[thuc["Bưu Cục"].map(norm) == norm(bc)].sort_values("Ngày")
        f_bc = fc[fc["Bưu Cục"].map(norm) == norm(bc)].groupby("Ngày")["Đơn nhập"].sum()
        for i, d in enumerate(lien):
            if d in f_bc.index and pd.notna(f_bc[d]):
                dn, ng = float(f_bc[d]), f"dự báo lấy {lay_moi:%d/%m}"
            elif i == 0 and not t_bc.empty:
                dn, ng = float(t_bc["Đơn nhập"].tail(7).mean()), "TB 7 ngày thực tế gần nhất (chưa có dự báo)"
            else:
                break
            if i == 0:
                nguon[bc] = ng
            hv_d = dn + gtb
            hang.append({"Ngày": d, "Bưu Cục": bc, "Đơn nhập": dn, "GTB chuyển sang": gtb, "Hàng về dự kiến": hv_d,
                         "NV cần": float(np.ceil(hv_d / dm)), "NV hiện có": float(h["MaNV"].nunique()),
                         "Ngày mai": i == 0})
            gtb = hv_d * ty_gtb
    bc_df = pd.DataFrame(hang)
    if bc_df.empty:
        return {**rong, "n0": n0}
    # ── Từng nhân viên, ngày mai ──
    d1 = lien[0]
    so_ng = ev_tuyen_params(ev)["nguong_ngay"] or 30
    nguong = ev_nguong_nv(ns, d1, so_ng, gtc_min)
    nv_rows = []
    for bc, h in hom.groupby("Bưu cục"):
        r_bc = bc_df[(bc_df["Bưu Cục"] == bc) & (bc_df["Ngày"] == d1)]
        if r_bc.empty:
            continue
        dn = float(r_bc["Đơn nhập"].iloc[0])
        w = w7[(w7["Bưu cục"] == bc) & w7["MaNV"].isin(h["MaNV"])]
        tong7 = w.groupby("MaNV")["Gán"].sum()
        g7 = w.groupby("MaNV")[["Gán", "GTC"]].sum()
        for _, r in h.iterrows():
            ty_trong = float(tong7.get(r["MaNV"], 0) / tong7.sum()) if tong7.sum() else 1 / len(h)
            gtb_nv = max(float(r["Gán"] - r["GTC"]), 0.0)
            moi = ty_trong * dn
            gtc7 = (float(g7.loc[r["MaNV"], "GTC"] / g7.loc[r["MaNV"], "Gán"] * 100)
                    if r["MaNV"] in g7.index and g7.loc[r["MaNV"], "Gán"] else np.nan)
            ng = nguong.get(r["MaNV"], np.nan)
            nv_rows.append({"Bưu Cục": bc, "MaNV": r["MaNV"], "Nhân viên": r["Nhân viên"],
                            "Gán hôm nay": float(r["Gán"]), "GTC hôm nay": float(r["GTC"]),
                            "GTB chuyển sang": gtb_nv, "Đơn mới dự kiến": moi, "Dự kiến gán": gtb_nv + moi,
                            "Ngưỡng": float(ng) if pd.notna(ng) else float(hv.get(norm(bc), np.nan)),
                            "Ngưỡng riêng": pd.notna(ng), "%GTC 7 ngày": gtc7})
    nv = pd.DataFrame(nv_rows)
    if not nv.empty:
        nv["Tải so với ngưỡng"] = nv["Dự kiến gán"] / nv["Ngưỡng"].where(nv["Ngưỡng"] > 0) * 100
        nv["GTB dự kiến"] = nv["Dự kiến gán"] * (1 - nv["%GTC 7 ngày"].fillna(gtc_min) / 100)
        co_qua = set(nv.loc[nv["Tải so với ngưỡng"] > 100, "Bưu Cục"])

        def nhan(r) -> str:
            t = r["Tải so với ngưỡng"]
            if pd.isna(t):
                return "Chưa có ngưỡng"
            if t > 100:
                return "Quá tải" + (" (GTC thấp)" if pd.notna(r["%GTC 7 ngày"]) and r["%GTC 7 ngày"] < gtc_min else "")
            if t >= 90:
                return "Sát ngưỡng"
            if t < 60 and r["Bưu Cục"] in co_qua:
                return "Còn dư tải"
            return "Ổn"
        nv["Cảnh báo"] = nv.apply(nhan, axis=1)
    return {"n0": n0, "bc": bc_df, "nv": nv, "nguon": nguon}


def chuyen_don(nv: pd.DataFrame) -> list[str]:
    """Gợi ý chuyển đơn ngày mai trong từng bưu cục: người quá tải (dự kiến gán > ngưỡng) chuyển phần vượt sang
    người còn dư nhiều nhất; người nhận chỉ nhận tới 90% ngưỡng của mình. Trả các dòng HTML."""
    out = []
    if nv is None or nv.empty:
        return out
    ten = lambda r: esc(str(r["Nhân viên"]).split(" · ")[-1])   # noqa: E731
    for bc, x in nv.groupby("Bưu Cục"):
        x = x.dropna(subset=["Ngưỡng"])
        qua = x[x["Dự kiến gán"] > x["Ngưỡng"]].assign(du=lambda d: d["Dự kiến gán"] - d["Ngưỡng"]) \
            .sort_values("du", ascending=False)
        if qua.empty:
            continue
        nhan = x[x["Dự kiến gán"] < x["Ngưỡng"] * 0.9].assign(con=lambda d: d["Ngưỡng"] * 0.9 - d["Dự kiến gán"]) \
            .sort_values("con", ascending=False)
        con = dict(zip(nhan.index, nhan["con"]))
        da_nhan = {i: 0.0 for i in nhan.index}
        dong = []
        for _, q in qua.iterrows():
            can = float(q["du"])
            chuyen = []
            for i in sorted(con, key=lambda k: -con[k]):
                if can < 1:
                    break
                lay = min(can, con[i])
                if lay < 1:
                    continue
                con[i] -= lay
                da_nhan[i] += lay
                can -= lay
                r = nhan.loc[i]
                chuyen.append(f"<b>~{fmt_int(round(lay))}</b> đơn sang <b>{ten(r)}</b> "
                              f"({fmt_int(r['Dự kiến gán'])} → {fmt_int(r['Dự kiến gán'] + da_nhan[i])}/{fmt_int(r['Ngưỡng'])})")
            txt = (f"<b>{ten(q)}</b> dự kiến {fmt_int(q['Dự kiến gán'])}/{fmt_int(q['Ngưỡng'])} đơn, vượt "
                   f"<b>{fmt_int(q['du'])}</b>: " + ("chuyển " + ", ".join(chuyen) if chuyen else "không còn người dư tải"))
            if can >= 1:
                txt += f" · còn <b>~{fmt_int(round(can))}</b> đơn chưa có người nhận (cần thêm người hoặc chuyến 3)"
            dong.append(txt)
        out.append(f"<div class='ghn-alert danger'><span class='a-tag tag-danger'>CHUYỂN ĐƠN</span>"
                   f"<b>{esc(str(bc).replace('(QBI) ', ''))}</b> · {len(qua)} người dự kiến quá tải"
                   + "".join(f"<br>• {d}" for d in dong) + "</div>")
    return out


def event_page() -> None:
    ev = event_data()
    if ev["loi"]:
        st.error("Không đọc được: " + "; ".join(f"{k}: {v}" for k, v in ev["loi"].items()))
    f1, f2 = st.columns([1.1, 2.9])
    with f1:
        bc_ev = st.selectbox("Bưu cục", ALL_BC, key="bc_ev")

    def theo_bc(df):
        """Lọc theo bưu cục đang chọn; NVXL luôn chỉ thấy bưu cục mình."""
        if df is None or df.empty or "Bưu Cục" not in df.columns:
            return df if df is not None else pd.DataFrame()
        df = only_bc(df, USER_BC) if USER_BC else df
        return df if bc_ev == "Tất cả" else df[df["Bưu Cục"].map(norm) == norm(bc_ev)]

    # Thông số đợt (bỏ các thông số tiền thưởng: trang không tính thưởng)
    p = {k: v for k, v in ev.get("params", {}).items() if "thuong" not in norm(k)}
    gtc_min = parse_num(p.get("%GTC tối thiểu", "70%")) or 70.0
    # Theo dõi MỌI ngày có dữ liệu (tính từ sheet gốc), mặc định từ ngày bắt đầu theo dõi tới ngày mới nhất.
    ngay_all = theo_bc(ev_ngay_df(ev, gtc_min))
    ns_max = (pd.Timestamp(ngay_all["Ngày"].max()) if not ngay_all.empty else REF_DATE)
    # Mặc định: số ngày hiển thị của sheet (31 ngày gần nhất); sheet cũ có "Ngày bắt đầu theo dõi" thì từ ngày đó.
    bd = pd.to_datetime(p.get("Ngày bắt đầu theo dõi", ""), format="%d/%m/%Y", errors="coerce")
    if pd.isna(bd):
        bd = ns_max - pd.Timedelta(days=_so_nguyen(p.get("Số ngày hiển thị ở bảng 3"), 31) - 1)
    with f2:
        a_ev, b_ev = date_range_picker("Khoảng ngày theo dõi", bd, ns_max, "date_ev", max_d=ns_max)
    ky_ev = fmt_ky(a_ev, b_ev)
    ngay_df = ngay_all[(ngay_all["Ngày"] >= a_ev) & (ngay_all["Ngày"] <= b_ev)] if not ngay_all.empty else ngay_all
    db = ev_du_bao(ev, gtc_min)
    db_bc, db_nv = theo_bc(db["bc"]), theo_bc(db["nv"])

    def du_bao_mai(bcf: pd.DataFrame, nvf: pd.DataFrame) -> None:
        """Ngày mai: hàng về dự kiến, NV cần và nhân viên có nguy cơ quá tải (đơn gán dự kiến vượt ngưỡng)."""
        if bcf.empty:
            return
        mai = bcf[bcf["Ngày mai"]]
        d1 = pd.Timestamp(mai["Ngày"].iloc[0])
        section(f"Dự báo ngày mai {d1:%d/%m/%Y} — nhân viên có nguy cơ quá tải")
        n_hv, n_dn, n_gtb = mai["Hàng về dự kiến"].sum(), mai["Đơn nhập"].sum(), mai["GTB chuyển sang"].sum()
        can, co = mai["NV cần"].sum(), mai["NV hiện có"].sum()
        qua = nvf[nvf["Cảnh báo"].str.startswith("Quá tải")] if not nvf.empty else nvf
        sat = nvf[nvf["Cảnh báo"] == "Sát ngưỡng"] if not nvf.empty else nvf
        ky_mai = f"Ngày {d1:%d/%m/%Y}"
        k1, k2, k3, k4 = st.columns(4)
        for col, (tt, v, sub, acc) in zip((k1, k2, k3, k4), (
                ("Hàng về dự kiến (đơn)", fmt_int(n_hv),
                 f"đơn nhập {fmt_int(n_dn)} + GTB hôm nay {fmt_int(n_gtb)}", True),
                ("NV cần (người)", fmt_int(can),
                 f"{db['n0']:%d/%m} có {fmt_int(co)} NV đi giao · " + (f"thiếu {fmt_int(can - co)}" if can > co
                                                                      else f"thừa {fmt_int(co - can)}" if co > can
                                                                      else "vừa đủ"), can > co),
                ("NV quá tải dự kiến", f"{len(qua)}/{len(nvf)}",
                 (f"vượt ngưỡng tổng {fmt_int((qua['Dự kiến gán'] - qua['Ngưỡng']).sum())} đơn"
                  if len(qua) else "không có ai vượt ngưỡng") + (f" · {len(sat)} sát ngưỡng" if len(sat) else ""),
                 len(qua) > 0),
                ("GTB dự kiến (đơn)", fmt_int(nvf["GTB dự kiến"].sum()) if not nvf.empty else "—",
                 "theo %GTC 7 ngày của từng người, chuyển sang ngày kia", False))):
            with col:
                st.markdown(metric_card(tt, v, None, sub=sub, accent=acc, ky=ky_mai), unsafe_allow_html=True)
        if nvf.empty:
            return
        # ── Danh sách hành động: chuyển đơn từ người quá tải sang người còn dư trong cùng bưu cục ──
        st.markdown(f"<div class='card-group'>Việc cần làm cho ngày {d1:%d/%m}</div>", unsafe_allow_html=True)
        ds_viec = chuyen_don(nvf)
        if not ds_viec:
            st.markdown("<div class='ghn-alert ok'><span class='a-tag tag-ok'>ỔN</span>Không có nhân viên nào dự kiến "
                        "quá tải ngày mai.</div>", unsafe_allow_html=True)
        for v in ds_viec:
            st.markdown(v, unsafe_allow_html=True)
        g = nvf.sort_values("Tải so với ngưỡng", na_position="first")
        mau_cb = {"Quá tải": DANGER, "Sát ngưỡng": ACCENT, "Còn dư tải": SUCCESS}
        mau = [next((m for k, m in mau_cb.items() if c.startswith(k)), COL_MAIN) for c in g["Cảnh báo"]]
        ten = g["Nhân viên"].map(esc)
        fig = go.Figure()
        fig.add_trace(go.Bar(y=ten, x=g["GTB chuyển sang"], orientation="h", name="GTB hôm nay gán lại",
                             marker_color="#F4A3A8",
                             hovertemplate="%{y}<br>GTB hôm nay gán lại %{x:,.0f} đơn<extra></extra>"))
        fig.add_trace(go.Bar(y=ten, x=g["Đơn mới dự kiến"], orientation="h", name="Đơn nhập mới (dự kiến)",
                             marker_color=mau,
                             text=[f"{fmt_int(v)}/{fmt_int(n)} · {c.replace(' (GTC thấp)', '*')}" if pd.notna(n)
                                   else f"{fmt_int(v)} · {c}" for v, n, c in zip(g["Dự kiến gán"], g["Ngưỡng"],
                                                                                g["Cảnh báo"])],
                             textposition="outside", cliponaxis=False, textfont=dict(size=11),
                             customdata=np.stack([g["Dự kiến gán"], g["Ngưỡng"], g["%GTC 7 ngày"].fillna(-1),
                                                  g["Gán hôm nay"], g["GTC hôm nay"],
                                                  g["Tải so với ngưỡng"].fillna(0), g["Cảnh báo"]], axis=-1),
                             hovertemplate="%{y}<br>Đơn mới dự kiến %{x:,.0f}<br><b>Dự kiến gán %{customdata[0]:,.0f}"
                                           "</b> · ngưỡng %{customdata[1]:,.0f} (%{customdata[5]:.0f}%)<br>"
                                           "<b>%{customdata[6]}</b><br>Hôm nay gán %{customdata[3]:,.0f}, "
                                           "GTC %{customdata[4]:,.0f}<br>%GTC 7 ngày %{customdata[2]:.1f}%"
                                           "<extra></extra>"))
        fig.add_trace(go.Scatter(y=ten, x=g["Ngưỡng"], mode="markers", name="Ngưỡng tải",
                                 marker=dict(symbol="line-ns", size=16, line=dict(width=2, color=TEXT)),
                                 hovertemplate="%{y}<br>Ngưỡng %{x:,.0f} đơn<extra></extra>"))
        x_max = float(np.nanmax(np.r_[g["Dự kiến gán"].to_numpy(dtype=float), g["Ngưỡng"].to_numpy(dtype=float)]))
        fig.update_layout(barmode="stack", height=max(380, 26 * len(g) + 150), bargap=0.3,
                          title="Đơn gán dự kiến so với ngưỡng tải",
                          legend=dict(orientation="h", y=-0.06 if len(g) > 20 else -0.15),
                          margin=dict(l=10, r=30, t=70, b=60))
        fig.update_xaxes(range=[0, x_max * 1.55 or 1], title_text="Đơn")
        fig.update_yaxes(automargin=True, tickfont=dict(size=11))
        with st.expander(f"Biểu đồ đơn gán dự kiến từng nhân viên ({len(g)} người)", key="exp_ev_bd_nv"):
            plot_chart(fig, ky=ky_mai, width="stretch")
        nguon = sorted({v for k, v in db["nguon"].items() if k in set(mai["Bưu Cục"])})
        with st.expander("Cách tính dự báo ngày mai", key="exp_ev_cach_tinh"):
            st.markdown(
            "Nhãn: đơn gán dự kiến/ngưỡng tải · cảnh báo (* là %GTC 7 ngày dưới mức tối thiểu); chạm vào cột để "
            "xem chi tiết. Dự kiến gán của một nhân viên = đơn GTB hôm nay của chính người đó (gán giao lại trên tuyến) + phần đơn "
            "nhập mới của bưu cục chia theo tỷ trọng đơn gán 7 ngày gần nhất của người đó. Ngưỡng tải = đơn gán cao "
            f"nhất 30 ngày qua mà vẫn đạt %GTC ≥ {kpi_txt(gtc_min)}% (chưa có thì lấy định mức bưu cục). "
            "Quá tải: vượt ngưỡng · Sát ngưỡng: từ 90% · Còn dư tải: dưới 60% khi bưu cục có người quá tải, nhận đơn "
            "chuyển sang. Đơn nhập ngày mai: " + ("; ".join(nguon) or "—") + ". Thử trên 40 ngày gần nhất: sai số TB "
            "khoảng 19% mỗi người (lấy luôn số gán hôm nay: 23%). Gợi ý chuyển đơn: người quá tải chuyển phần vượt "
            "ngưỡng sang người cùng bưu cục còn dư nhiều nhất, người nhận được nhận tới 90% ngưỡng của mình "
            "(không thành sát ngưỡng).")

    # Tab đầu: Capacity (đơn nhập thực tế + dự báo) và nhân sự cần theo từng ngày; bỏ tab Đơn nhập riêng.
    tabs_ev = ['Capacity - Nhân sự Cần', 'Nhận định AI']
    T_NGAY, T_AI = range(2)
    t = st.tabs(tabs_ev, key="tabs_ev", default=goto_tab("van_hanh_event", tabs_ev))

    # ── Đơn nhập từng ngày (Capacity nhập BC) ────────────────────────────
    with t[T_NGAY]:
        du_bao_mai(db_bc, db_nv)          # việc cần làm cho ngày mai đứng đầu trang
        cap = theo_bc(ev.get("capacity"))
        section(f"Capacity — đơn nhập bưu cục theo ngày, thực tế và dự báo · từ {a_ev:%d/%m/%Y}")
        if cap is None or cap.empty:
            note("Chưa đọc được tab Capacity nhập BC.")
        else:
            cap = cap.copy()
            cap["_lay"] = pd.to_datetime(cap["Ngày lấy"], format="%d/%m/%Y", errors="coerce")
            thuc_all = cap[cap["Loại"] == "Thực"]
            fc = cap[cap["Loại"] != "Thực"]
            # Chỉ dùng DỰ BÁO CỦA LẦN LẤY MỚI NHẤT và chỉ những ngày sau ngày thực cuối; dự báo các lần lấy cũ
            # (vd. 13–15/11 lấy ngày 13/11) đã quá hạn: không vẽ chung đường, không đưa vào ô số.
            ngay_thuc_cuoi = thuc_all["Ngày"].max() if not thuc_all.empty else pd.NaT
            lay_moi = fc["_lay"].max() if not fc.empty else pd.NaT
            du_bao = fc[(fc["_lay"] == lay_moi) & ((fc["Ngày"] > ngay_thuc_cuoi) if pd.notna(ngay_thuc_cuoi) else True)]
            cu = fc[~fc.index.isin(du_bao.index)]
            thieu_thuc = sorted(set(cu["Ngày"]) - set(thuc_all["Ngày"]))
            # Theo khoảng ngày theo dõi: thực tế trong [từ ngày, đến ngày]; dự báo luôn hiện (ngày tương lai).
            thuc = thuc_all[(thuc_all["Ngày"] >= a_ev) & (thuc_all["Ngày"] <= b_ev)]
            g_thuc = thuc.groupby("Ngày")["Đơn nhập"].sum()
            g_db = du_bao.groupby("Ngày")["Đơn nhập"].sum()
            fig = go.Figure()
            ngay_du = (pd.date_range(thuc["Ngày"].min(), thuc["Ngày"].max(), freq="D")
                       if not thuc.empty else pd.DatetimeIndex([]))
            for (bc, g), mau0 in zip(cap.groupby("Bưu Cục"), CAT * 2):
                mau = mau_bc(bc) or mau0
                gt = (thuc[thuc["Bưu Cục"] == bc].groupby("Ngày")["Đơn nhập"].sum()
                      .reindex(ngay_du))                  # ngày thiếu số thực -> NaN: đường đứt, không nối chéo
                gd = du_bao[du_bao["Bưu Cục"] == bc].groupby("Ngày")["Đơn nhập"].sum()
                fig.add_trace(go.Scatter(x=gt.index, y=gt.values, name=f"{bc} (thực)", connectgaps=False,
                                         mode="lines+markers+text", legendgroup=bc, line=dict(color=mau),
                                         text=key_labels(gt.values, fmt_int), textposition="top center",
                                         textfont=dict(color=mau, **LABEL_FONT), cliponaxis=False,
                                         hovertemplate="%{x|%d/%m}<br>" + bc + " thực %{y:,.0f} đơn<extra></extra>"))
                if not gd.empty:
                    # nối từ điểm thực cuối (nếu sát ngày dự báo đầu) để đường liền, phần dự báo nét đứt
                    noi = gt.dropna()
                    noi = noi.tail(1) if len(noi) and (gd.index.min() - noi.index.max()).days <= 1 else noi.iloc[0:0]
                    gd2 = pd.concat([noi, gd])
                    fig.add_trace(go.Scatter(x=gd2.index, y=gd2.values, name=f"{bc} (dự báo)",
                                             mode="lines+markers+text", legendgroup=bc,
                                             line=dict(dash="dash", color=mau),
                                             text=[""] * len(noi) + key_labels(gd.values, fmt_int),
                                             textposition="top center", textfont=dict(color=mau, **LABEL_FONT),
                                             cliponaxis=False,
                                             hovertemplate="%{x|%d/%m}<br>" + bc + " dự báo %{y:,.0f} đơn<extra></extra>"))
            if len(g_db):
                fig.add_vline(x=g_db.index.min() - pd.Timedelta(hours=12), line_color=MUTED, line_dash="dot")
                fig.add_annotation(x=g_db.index.min(), y=1, yref="paper", xanchor="left", showarrow=False,
                                   text=f"Dự báo (lấy {lay_moi:%d/%m})", font=dict(size=11, color=MUTED))
            dinh_db = (f" · dự báo cao nhất {fmt_int(g_db.max())} đơn ngày {g_db.idxmax():%d/%m}, gấp "
                       f"{g_db.max() / g_thuc.mean():.2f} lần TB thực tế" if len(g_db) and len(g_thuc) and g_thuc.mean()
                       else "")
            fig.update_layout(height=420, title="Đơn nhập từng ngày (nét liền: thực tế · nét đứt: dự báo mới nhất)"
                              + dinh_db,
                              legend=dict(orientation="h", y=-0.25), margin=dict(l=70, b=110))
            fig.update_xaxes(tickformat="%d/%m")
            fig.update_yaxes(title_text="Đơn nhập")
            plot_chart(fig, width="stretch")
            if thieu_thuc:
                st.caption("Sheet chưa có số thực tế ngày " + ", ".join(f"{x:%d/%m}" for x in thieu_thuc)
                           + " (chỉ có dự báo cũ) nên đường thực tế bị ngắt ở các ngày này.")

    # ── Theo dõi từng ngày (mọi ngày, tính từ sheet gốc) ──────────────────
    with t[T_NGAY]:
        section(f"Nhân sự cần theo hàng về từng ngày · {ky_ev}")
        if ngay_df.empty:
            note("Chưa có số liệu trong khoảng ngày đã chọn.")
        else:
            tong = ngay_df[["Hàng về (Volume)", "Đơn gán", "GTC"]].sum()
            co_cb = ngay_df[ngay_df["Cảnh báo"] != "Ổn"]
            n_moi = ngay_df["Ngày"].max()
            moi = ngay_df[ngay_df["Ngày"] == n_moi]
            k1, k2, k3, k4 = st.columns(4)
            for col, (tt, v, sub, acc) in zip((k1, k2, k3, k4), (
                    ("Hàng về (đơn)", fmt_int(tong["Hàng về (Volume)"]),
                     f"{ngay_df['Ngày'].nunique()} ngày có số liệu", True),
                    ("Đơn gán (đơn)", fmt_int(tong["Đơn gán"]),
                     f"{tong['Đơn gán'] / tong['Hàng về (Volume)'] * 100:,.1f}% hàng về" if tong["Hàng về (Volume)"] else "",
                     False),
                    ("%GTC", f"{tong['GTC'] / tong['Đơn gán'] * 100:,.2f}%" if tong["Đơn gán"] else "—",
                     f"{fmt_int(tong['GTC'])} đơn GTC", False),
                    ("Lượt cảnh báo (ngày × bưu cục)", f"{len(co_cb)}/{len(ngay_df)}",
                     f"{len(co_cb)} trên {len(ngay_df)} lượt có cảnh báo · ngày {pd.Timestamp(n_moi):%d/%m}: " + (", ".join(
                         f"{b.replace('(QBI) ', '')} {c}" for b, c in zip(moi["Bưu Cục"], moi["Cảnh báo"]) if c != "Ổn")
                         or "không có cảnh báo"), False))):
                with col:
                    st.markdown(metric_card(tt, v, None, sub=sub, accent=acc, ky=ky_ev), unsafe_allow_html=True)
            fig = go.Figure()
            for bc, g in ngay_df.groupby("Bưu Cục"):
                fig.add_trace(go.Scatter(x=g["Ngày"], y=g["%GTC"], name=bc, mode="lines+markers+text",
                                         text=key_labels(g["%GTC"], pct_label), textposition="top center",
                                         textfont=LABEL_FONT, cliponaxis=False))
            fig.add_trace(go.Scatter(x=[ngay_df["Ngày"].min(), ngay_df["Ngày"].max()], y=[gtc_min, gtc_min],
                                     mode="lines", name=f"Tối thiểu {kpi_txt(gtc_min)}%", hoverinfo="skip",
                                     line=KPI_LINE))
            fig.update_layout(height=400, title="%GTC từng ngày theo bưu cục", margin=dict(l=70, b=90),
                              legend=dict(orientation="h", y=-0.3))
            fig.update_yaxes(title_text="%GTC", ticksuffix="%")
            plot_chart(fig, width="stretch")
            fig2 = go.Figure()
            g2 = ngay_df.groupby("Ngày")[["NV đi giao", "NV cần"]].sum(min_count=1).reset_index()
            # Các ngày dự báo (sau ngày mới nhất có số liệu): chỉ hiện khi khoảng xem tới ngày mới nhất.
            g_db = (db_bc.groupby("Ngày")[["NV cần", "NV hiện có", "Hàng về dự kiến"]].sum().reset_index()
                    if not db_bc.empty and pd.Timestamp(b_ev) >= db["n0"] else pd.DataFrame())
            fig2.add_trace(go.Bar(x=g2["Ngày"], y=g2["NV đi giao"], name="NV đi giao", marker_color=COL_VOL,
                                  offsetgroup="co", text=[fmt_int(v) for v in g2["NV đi giao"]],
                                  textposition="outside", cliponaxis=False))
            fig2.add_trace(go.Bar(x=g2["Ngày"], y=g2["NV cần"], name="NV cần (theo hàng về)", marker_color=COL_MAIN,
                                  offsetgroup="can", text=[fmt_int(v) if pd.notna(v) else "" for v in g2["NV cần"]],
                                  textposition="outside", cliponaxis=False))
            dinh = [g2[["NV đi giao", "NV cần"]].to_numpy(dtype=float)]
            if not g_db.empty:
                lech = g_db["NV cần"] - g_db["NV hiện có"]
                # ngày dự báo: cột nhạt = số NV đi giao ngày mới nhất (đang có), cột đậm = NV cần dự báo
                fig2.add_trace(go.Bar(x=g_db["Ngày"], y=g_db["NV hiện có"], offsetgroup="co",
                                      name=f"NV đang có (đi giao ngày {db['n0']:%d/%m})", marker_color="#E3E7EE",
                                      text=[fmt_int(v) for v in g_db["NV hiện có"]], textposition="outside",
                                      cliponaxis=False, hovertemplate="%{x|%d/%m}<br>NV đang có %{y:,.0f}<extra></extra>"))
                fig2.add_trace(go.Bar(
                    x=g_db["Ngày"], y=g_db["NV cần"], offsetgroup="can", name="NV cần dự báo (đỏ: thiếu · xanh: đủ)",
                    marker=dict(color=[DANGER if x > 0 else SUCCESS for x in lech]),
                    text=[fmt_int(c) for c in g_db["NV cần"]], textposition="outside", cliponaxis=False,
                    customdata=np.stack([g_db["Hàng về dự kiến"], g_db["NV hiện có"], lech], axis=-1),
                    hovertemplate="%{x|%d/%m} dự báo<br>NV cần %{y:,.0f} (đang có %{customdata[1]:,.0f}, "
                                  "lệch %{customdata[2]:+,.0f})"
                                  "<br>Hàng về dự kiến %{customdata[0]:,.0f} đơn<extra></extra>"))
                fig2.add_vline(x=db["n0"] + pd.Timedelta(hours=12), line_color=MUTED, line_dash="dot")
                fig2.add_annotation(x=db["n0"] + pd.Timedelta(days=1), y=1.02, yref="paper", xanchor="left",
                                    showarrow=False, text="Dự báo", font=dict(size=11, color=MUTED))
                dinh.append(g_db[["NV cần"]].to_numpy(dtype=float))
            fig2.update_layout(height=380, barmode="group", title="Nhân viên đi giao và cần theo hàng về"
                               + (" · kèm các ngày dự báo" if not g_db.empty else ""),
                               margin=dict(l=70, b=90), legend=dict(orientation="h", y=-0.3))
            fig2.update_yaxes(title_text="Nhân viên",
                              range=[0, float(max(np.nanmax(x) for x in dinh)) * 1.25 or 1])
            fig2.update_xaxes(tickformat="%d/%m")
            plot_chart(fig2, width="stretch")
            # Bưu cục thiếu nhân sự: ngày mới nhất có số liệu (NV đi giao < NV cần) và các ngày dự báo
            # (NV cần > NV đang có). Biểu đồ trên cộng mọi bưu cục nên không thấy bưu cục nào thiếu.
            def _ten(b):
                return str(b).replace("(QBI) ", "")
            _thuc = moi.assign(_l=moi["NV cần"] - moi["NV đi giao"])
            _thuc = _thuc[_thuc["_l"] > 0].set_index("Bưu Cục")
            _d = (db_bc.assign(_l=db_bc["NV cần"] - db_bc["NV hiện có"]) if not g_db.empty else pd.DataFrame())
            _d = _d[_d["_l"] > 0] if not _d.empty else _d
            dong_thieu = []
            for bc_t in sorted(set(_thuc.index) | set(_d["Bưu Cục"] if not _d.empty else []),
                               key=lambda x: -(float(_thuc["_l"].get(x, 0)) * 100
                                               + (float(_d.loc[_d["Bưu Cục"] == x, "_l"].max()) if not _d.empty
                                                  and (_d["Bưu Cục"] == x).any() else 0))):
                phan = []
                if bc_t in _thuc.index:
                    r = _thuc.loc[bc_t]
                    phan.append(f"ngày {pd.Timestamp(n_moi):%d/%m} thiếu **{fmt_int(r['_l'])}** NV "
                                f"(cần {fmt_int(r['NV cần'])}, đi giao {fmt_int(r['NV đi giao'])})")
                g = _d[_d["Bưu Cục"] == bc_t].sort_values("Ngày") if not _d.empty else _d
                if len(g):
                    lo, hi = int(g["_l"].min()), int(g["_l"].max())
                    d_hi = pd.Timestamp(g.loc[g["_l"].idxmax(), "Ngày"])
                    phan.append(f"dự báo thiếu **{lo if lo == hi else f'{lo}–{hi}'}** NV trong {len(g)} ngày ("
                                + ", ".join(f"{pd.Timestamp(x):%d/%m}" for x in g["Ngày"]) + ")"
                                + (f", nhiều nhất ngày {d_hi:%d/%m}" if lo != hi else "")
                                + f"; đang có {fmt_int(g['NV hiện có'].iloc[0])} NV")
                dong_thieu.append(f"- **{_ten(bc_t)}**: " + " · ".join(phan))
            if dong_thieu:
                st.warning("**Bưu cục thiếu nhân sự** (NV cần theo hàng về so với NV đi giao / đang có)\n\n"
                           + "\n".join(dong_thieu), icon="⚠️")
            else:
                st.success(f"Không bưu cục nào thiếu nhân viên đi giao ngày {pd.Timestamp(n_moi):%d/%m}"
                           + (" và các ngày dự báo." if not g_db.empty else "."), icon="✅")
            with st.expander("Cách tính nhân sự cần", key="exp_ev_ns_can"):
                st.markdown("Hàng về: Volume sheet GTC tổng · Đơn gán, GTC, NV đi giao: sheet Năng suất nhân viên · "
                            "NV cần = hàng về ÷ hàng về mỗi NV (định mức), làm tròn lên. Ngày dự báo: hàng về dự kiến = "
                            "đơn nhập dự báo (tab Capacity nhập BC) + đơn GTB của ngày trước (phải gán giao lại); "
                            "cột đỏ là thiếu người so với số NV đi giao ngày mới nhất, cột xanh là đủ. Lượt cảnh báo: "
                            "mỗi ngày × mỗi bưu cục là một lượt; có cảnh báo khi thiếu NV so với NV cần hoặc %GTC dưới "
                            f"{kpi_txt(gtc_min)}%.")

    # ── Nhận định AI ──────────────────────────────────────────────────────
    with t[T_AI]:
        def bang(df, cols, n=60):
            if df is None or df.empty:
                return "(chưa có số liệu)"
            x = df[[c for c in cols if c in df.columns]].head(n).copy()
            for c in x.columns:
                if pd.api.types.is_datetime64_any_dtype(x[c]):
                    x[c] = x[c].dt.strftime("%d/%m")
                elif x[c].dtype.kind == "f":
                    x[c] = x[c].round(1)
            return x.to_csv(index=False)
        dinh = theo_bc(ev.get("peak"))
        ai_advisor(
            "ev", "Capacity & Dự báo nhân sự",
            f"""Đợt: {ev.get('tieu_de', 'Theo dõi cao điểm')}. Bưu cục: {bc_ev}. Khoảng ngày theo dõi: {ky_ev}.
Ngưỡng %GTC tối thiểu: {kpi_txt(gtc_min)}%.

THEO DÕI TỪNG NGÀY (mỗi bưu cục mỗi ngày; NV cần = hàng về ÷ hàng về mỗi NV):
{bang(ngay_df.sort_values(["Ngày", "Bưu Cục"]), ["Ngày", "Bưu Cục", "Hàng về (Volume)", "Chưa gán", "Đơn gán", "GTC",
                                                  "%GTC", "NV đi giao", "NV cần", "Cảnh báo"], 120)}

DỰ BÁO CÁC NGÀY TỚI (hàng về dự kiến = đơn nhập dự báo + GTB ngày trước; NV cần = hàng về ÷ định mức;
NV hiện có = số NV đi giao ngày mới nhất {f"{db['n0']:%d/%m}" if pd.notna(db["n0"]) else ""}):
{bang(db_bc, ["Ngày", "Bưu Cục", "Đơn nhập", "GTB chuyển sang", "Hàng về dự kiến", "NV cần", "NV hiện có"], 40)}

NHÂN VIÊN NGÀY MAI (đơn gán dự kiến = GTB hôm nay của người đó + phần đơn nhập mới; so với ngưỡng tải riêng),
tải cao nhất lên đầu:
{bang(db_nv.sort_values("Tải so với ngưỡng", ascending=False) if not db_nv.empty else db_nv,
      ["Bưu Cục", "Nhân viên", "GTB chuyển sang", "Đơn mới dự kiến", "Dự kiến gán", "Ngưỡng", "Tải so với ngưỡng",
       "%GTC 7 ngày", "Cảnh báo"], 40)}

ĐỊNH MỨC NHÂN SỰ 7 NGÀY GẦN NHẤT (NV giao, hàng về, NV cần ngày cao nhất, thừa/thiếu):
{bang(dinh, list(dinh.columns) if dinh is not None and not dinh.empty else [])}""",
            "Tập trung: ngày và bưu cục thiếu nhân viên theo dự báo, nhân viên dự kiến quá tải ngày mai và nên "
            "chuyển bớt đơn sang ai còn dư tải cùng bưu cục, bưu cục %GTC thấp. Không nói về tiền thưởng.")


if PAGE == "van_hanh_event":
    with st.container():
        event_page()


if PAGE == "ai":
    with st.container():
        z1, z2 = st.columns([1, 2])
        with z1:
            bc_ai = st.selectbox("Bưu cục", ALL_BC, key="bc_ai")
        with z2:
            # Mặc định: 7 ngày gần nhất theo giờ Việt Nam
            a_ai, b_ai = date_range_picker("Khoảng ngày AI được đọc",
                                           DEFAULT_7D_START, DEFAULT_7D_END, "date_ai")

        if st.session_state.chat and st.button("XÓA HỘI THOẠI", key="clear_chat"):
            st.session_state.chat = []
            st.rerun()

        for msg in st.session_state.chat:
            with st.chat_message(msg["role"]):
                st.markdown(msg["content"])

        AI_MAX_ROWS = 5000   # mỗi bảng; đủ cho cả tháng của mọi sheet hiện có

        def build_context(a, b) -> str:
            """Ghép dữ liệu thật của MỌI nguồn Google Sheet trong SHEET_LINKS thành ngữ cảnh cho AI.
            Phạm vi 'Tất cả' giữ đủ từng bưu cục (kèm dòng tổng) để AI so sánh được giữa các bưu cục."""
            parts = []

            def theo_bc(df):
                if bc_ai == "Tất cả" or "Bưu Cục" not in df.columns:
                    return df
                return df[df["Bưu Cục"].map(norm) == norm(bc_ai)]

            metric_specs = [
                ("GTC TONG (%GTC)", M_GTC, "wavg"), ("% GAN DON", M_GAN, "wavg"),
                ("LEADTIME (giờ)", M_LEAD, "wavg"), ("GTC THEO CA / LOAI HANG", M_CA, "wavg"),
                ("TRA HANG (%)", M_TRA, "wavg"), ("GTB THU TIEN (%)", M_GTB, "wavg"),
                ("GTC TIKTOK (%)", M_TTS, "wavg"), ("% GAN DON TIKTOK", M_GAN_TTS, "wavg"),
                ("ODR TIKTOK (%)", M_ODR, "wavg"), ("OPR TIKTOK (%)", M_OPR, "wavg"),
                ("DOANH THU (VNĐ)", M_DT, "sum"),
            ]
            for name, frame, how in metric_specs:
                if frame is None or frame.empty:
                    continue
                s = sl(theo_bc(frame), a, b)
                if s.empty:
                    continue
                keys = ["Ngày", "Bưu Cục"] + (["Chiều"] if "Chiều" in s.columns
                                               and s["Chiều"].nunique() > 1 else [])
                if how == "wavg":
                    g = (s.assign(_p=s["Giá Trị"].fillna(0) * s["Trọng Số"])
                          .groupby(keys, as_index=False)
                          .agg(_p=("_p", "sum"), SanLuong=("Trọng Số", "sum")))
                    g["Giá trị"] = np.where(g["SanLuong"] > 0, g["_p"] / g["SanLuong"], np.nan)
                    g = g.drop(columns=["_p"]).round(2)
                else:
                    g = (s.groupby(keys, as_index=False)["Giá Trị"].sum()
                          .rename(columns={"Giá Trị": "Giá trị"}).round(0))
                g["Ngày"] = g["Ngày"].dt.strftime("%d/%m/%Y")
                parts.append(f"\n--- {name} ---\n{g.to_csv(index=False)}")

            # Bảng gốc: giữ ĐỦ cột (chỉ bỏ cột rỗng hoàn toàn). Bảng có ngày thì lọc theo khoảng ngày.
            raw_specs = [
                ("NANG SUAT NHAN VIEN THEO NGAY", DF_NSGTC, True),
                ("DON GIA - LUONG THEO NGAY", DF_LUONG, True),
                ("LUONG THEO NGAY (sheet Lương)", DF_LUONG_NGAY, True),
                ("TRUY THU (theo ngày kết luận)", DF_TRUY_THU, True),
                ("KHACH HANG MOI", DF_KHM, True),
                ("PHEU KHACH HANG", DF_PHEU, True),
                ("MOC KPI THEO THANG", DF_KPI, False),
            ] + [(f"VAN HANH HANG NGAY - {ten}", event_data().get(k), False) for k, ten in (
                ("peak", "DINH MUC NHAN SU 7 NGAY GAN NHAT"), ("tuyen", "CANH BAO TUYEN (ngay xem tren sheet)"),
                ("capacity", "DON NHAP BUU CUC THEO NGAY (Thuc / Du bao)"))]
            for label, df, by_date in raw_specs:
                if df is None or df.empty:
                    continue
                s = theo_bc(df)
                co_ngay = by_date and "Ngày" in s.columns and s["Ngày"].notna().any()
                if co_ngay:
                    s = s[(s["Ngày"] >= a) & (s["Ngày"] <= b)]
                if s.empty:
                    continue
                # Bảng không lọc theo ngày (KPI, bảng event) vẫn giữ cột Ngày nếu có, như một cột thường.
                keep = [c for c in s.columns if (c != "Ngày" or not co_ngay) and not s[c].isna().all()
                        and not (s[c].astype(str).isin(["nan", "", "Chưa phân loại"]).all())]
                o = s[(["Ngày"] if co_ngay else []) + keep].copy()
                if co_ngay:
                    o["Ngày"] = o["Ngày"].dt.strftime("%d/%m/%Y")
                parts.append(f"\n--- {label} ({fmt_int(len(o))} dòng, {len(keep)} cột) ---\n"
                             f"{o.head(AI_MAX_ROWS).to_csv(index=False)}")
                if len(o) > AI_MAX_ROWS:
                    parts.append(f"(Đã cắt bớt, chỉ gửi {fmt_int(AI_MAX_ROWS)}/{fmt_int(len(o))} dòng.)\n")

            loi = st.session_state.get("load_errors", {})
            if loi:
                parts.append("\n(Nguồn không đọc được: " + ", ".join(SHEET_LABELS.get(k, k) for k in loi) + ")")
            return "".join(parts) or "(Không có dữ liệu trong khoảng thời gian đã chọn.)"

        if question := st.chat_input("Ví dụ: bưu cục nào %GTC thấp nhất tuần qua? Ai bị truy thu nhiều nhất?"):
            st.session_state.chat.append({"role": "user", "content": question})
            with st.chat_message("user"):
                st.markdown(question)
            with st.chat_message("assistant"):
                with st.spinner("AI đang đọc dữ liệu..."):
                    context = build_context(a_ai, b_ai)
                    answer = ask_ai(f"""Bạn là trợ lý phân tích của Trung tâm vận hành GHN.

Dữ liệu thực tế từ {a_ai:%d/%m/%Y} đến {b_ai:%d/%m/%Y}, phạm vi {bc_ai}:
{context}

GHI CHÚ VỀ CHỈ SỐ:
- %GTC là tỷ lệ giao thành công, càng cao càng tốt.
- ODR là cam kết giao đúng hạn với sàn TikTok Shop, càng cao càng tốt, thấp là bị phạt.
- %Trả hàng là đơn quay đầu về kho, càng thấp càng tốt.
- Mọi tỷ lệ đã được tính trung bình có trọng số theo sản lượng (cột SanLuong).
- Dòng có Bưu Cục là "Grand Total" hoặc "Tổng số" là dòng tổng của cả vùng, không phải một bưu cục.
- "% GAN DON" là tỷ lệ đơn đã gán cho nhân viên đi giao; "LEADTIME" là thời gian giao, càng thấp càng tốt.
- "OPR" là tỷ lệ lấy hàng đúng hạn cho TikTok Shop, càng cao càng tốt.

GHI CHÚ VỀ BẢNG LUONG NHAN VIEN (đơn vị tiền là VNĐ):
- "Đơn giá" là đơn giá bình quân mỗi đơn của nhân viên trong ngày đó.
- "Đơn LTC" là đơn lấy thành công, "Đơn GTC" là đơn giao thành công,
  "Đơn GTBTT" là đơn giao thất bại nhưng thu được tiền.
- Sản lượng GTC dùng để tính lương = Đơn GTC + Đơn GTBTT.
- "LHH LTC", "LHH GTC", "LHH GTBTT" là ba khoản lương hoa hồng; tổng lương là tổng ba khoản này.
- Kỳ lương gọi theo tháng CHI lương: Kỳ 20 tháng M gồm dữ liệu ngày 01-15 tháng M;
  Kỳ 05 tháng M+1 gồm dữ liệu ngày 16 đến hết tháng M.
- Cột "Nhân Viên" ghi theo dạng "mã_họ tên" hoặc "mã-họ tên". Cùng một mã là cùng một người,
  kể cả khi tên viết khác nhau giữa các bảng.
- Khi tính đơn giá bình quân cho nhiều dòng, hãy nói rõ là trung bình cộng của các dòng nào.

GHI CHÚ VỀ CÁC BẢNG KHÁC:
- LUONG THEO NGAY: mỗi dòng là lương 1 nhân viên trong 1 ngày; "Tổng lương" là tiền lương ngày đó.
- TRUY THU: phải truy thu = "Số tiền ban đầu" + "Điều chỉnh (+|-)" = "Đã truy thu" + "Cần truy thu thêm".
  "Loại truy thu" là lý do bị truy thu, "Nơi vi phạm" là bưu cục.
- MOC KPI THEO THANG: mốc mục tiêu từng chỉ số theo tháng và bưu cục.

Câu hỏi của người quản lý: {question}

Trả lời dựa ĐÚNG vào số liệu trên, gọi tên đích danh bưu cục hoặc nhân viên kèm con số cụ thể.
Nếu dữ liệu không đủ để trả lời, nói rõ là không có, tuyệt đối không suy đoán.
Trình bày bằng markdown, in đậm các con số quan trọng.""")
                st.markdown(answer)
                st.session_state.chat.append({"role": "assistant", "content": answer})


st.markdown(
    f"<div style='margin-top:36px;padding-top:16px;border-top:2px solid {LINE};"
    f"text-align:center;color:{MUTED};font-size: calc(15.25px * var(--fs));font-weight:600;'>"
    f"TRUNG TÂM VẬN HÀNH - KINH DOANH — GHN &nbsp;·&nbsp; Designed by AM Phan Van Chanh</div>",
    unsafe_allow_html=True)
# ── Cảnh báo thêm ở Tổng quan: nhân viên quá tải ngày mai ───────────────────────────────
def canh_bao_them(bc_xem: str) -> list[dict]:
    """Cảnh báo bổ sung cho khối "Cảnh báo — chỉ số chưa đạt KPI" (Tổng quan), theo từng bưu cục:
    NV dự kiến quá tải ngày mai (tab Capacity - Nhân sự Cần), kèm người còn dư tải cùng bưu cục.
    Mỗi mục: nặng (True = cần xử lý), nhãn, HTML, trang, tab, bưu cục."""
    out = []
    bcs = [x for x in ALL_BC if x != "Tất cả"] if bc_xem == "Tất cả" else [bc_xem]
    # Nhân viên dự kiến quá tải ngày mai
    ev = event_data()
    gtc_min = parse_num(ev.get("params", {}).get("%GTC tối thiểu", "70%")) or 70.0
    db = ev_du_bao(ev, gtc_min)
    nv = db["nv"]
    if not nv.empty:
        d_mai = db["bc"]["Ngày"].min() if not db["bc"].empty else REF_DATE + pd.Timedelta(days=1)
        for b in bcs:
            x = nv[nv["Bưu Cục"].map(norm) == norm(b)]
            q = x[x["Cảnh báo"].str.startswith("Quá tải")].sort_values("Tải so với ngưỡng", ascending=False)
            if q.empty:
                continue
            nhan = x[x["Cảnh báo"] == "Còn dư tải"].sort_values("Tải so với ngưỡng")
            vuot = int((q["Dự kiến gán"] - q["Ngưỡng"]).sum())
            ds = ", ".join(f"{esc(str(r['Nhân viên']).split(' · ')[-1])} {fmt_int(r['Dự kiến gán'])}/"
                           f"{fmt_int(r['Ngưỡng'])} đơn" for _, r in q.iterrows())
            goi_y = (" · Chuyển bớt sang người còn dư tải: " + ", ".join(
                f"{esc(str(r['Nhân viên']).split(' · ')[-1])} (nhận thêm ~{fmt_int(max(r['Ngưỡng'] - r['Dự kiến gán'], 0))} đơn)"
                for _, r in nhan.head(3).iterrows()) if not nhan.empty else " · Bưu cục không còn người dư tải.")
            out.append({"nang": len(q) >= 2, "nhan": "QUÁ TẢI MAI", "page": "van_hanh_event",
                        "tab": "Capacity - Nhân sự Cần", "bc": b,
                        "html": f"<b>{esc(str(b).replace('(QBI) ', ''))}</b> · <b>{len(q)} nhân viên</b> dự kiến quá tải "
                                f"ngày {pd.Timestamp(d_mai):%d/%m}, vượt ngưỡng {fmt_int(vuot)} đơn: {ds}.{goi_y}"})
    return out


if PAGE == "tong_quan":
    with _canh_bao_them:
        try:
            for i, v in enumerate(canh_bao_them(bc_ov)):
                link_box(f"<div class='ghn-alert {'danger' if v['nang'] else ''}'>"
                         f"<span class='a-tag {'tag-danger' if v['nang'] else 'tag-warn'}'>{v['nhan']}</span>"
                         f"{v['html']}</div>", f"ovw_them_{i}", v["page"], v["tab"],
                         v["bc"] if v["bc"] in ALL_BC else bc_ov)
        except Exception as exc:  # noqa: BLE001  (cảnh báo thêm lỗi thì không làm hỏng cả trang)
            note(f"Chưa tính được cảnh báo quá tải ngày mai: {type(exc).__name__}: {exc}")

_man_cho.empty()      # trang đã vẽ xong: bỏ màn chờ logo
