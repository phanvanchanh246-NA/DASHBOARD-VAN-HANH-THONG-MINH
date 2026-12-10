"""BOT gửi ảnh báo cáo lên nhóm Telegram khi sheet có số liệu ngày mới (mỗi báo cáo mỗi ngày gửi một lần).

Ba báo cáo, gửi theo THỨ TỰ này; mỗi báo cáo theo dõi sheet riêng (các sheet cập nhật vào giờ khác nhau):
    gtc  — %GTC các bưu cục so với KPI (sheet GTC tổng + KPI)
    ca   — %GTC bưu cục theo ca / loại hàng (sheet sản lượng theo ca, gid 2040493559)
    nv   — nhân viên %GTC thấp nhất trong ngày (sheet Năng suất nhân viên theo ca)
    tra  — tỷ lệ trả hàng các bưu cục (sheet Tỷ lệ trả hàng + KPI)
Giữ thứ tự: báo cáo sau có ngày D thì chờ đến khi các báo cáo đứng trước đã gửi ngày D (hoặc mới hơn); quá
CHO_DEN_GIO giờ Việt Nam mà báo cáo trước vẫn chưa có số liệu thì không chờ nữa.

Chạy (GitHub Actions gọi 30 phút một lần, xem .github/workflows/bot-gtc.yml):
    python bot_gtc.py                  # báo cáo nào có ngày mới (đủ số liệu) thì gửi
    python bot_gtc.py --dry-run        # chỉ vẽ ảnh ra bot_<tên>*.png, không gửi, không ghi trạng thái
    python bot_gtc.py --force          # gửi lại ngày mới nhất dù đã gửi
    python bot_gtc.py --only gtc,ca    # chỉ chạy một số báo cáo

Biến môi trường: TELEGRAM_TOKEN, TELEGRAM_CHAT_ID; BOT_STATE_DIR (mặc định .bot_state).
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import unicodedata

import pandas as pd
import requests
from PIL import Image, ImageDraw, ImageFont

_SHEET = "https://docs.google.com/spreadsheets/d/1lJt4ZXVjIPoUYZF73nsPmVfziJSBXBISUWU1ldSxWH4/export?format=csv&gid="
SHEET_GTC, SHEET_KPI = _SHEET + "1806026577", _SHEET + "1344197558"
SHEET_TRA, SHEET_CA = _SHEET + "452321599", _SHEET + "1428607068"      # SHEET_CA: năng suất NHÂN VIÊN theo ca
SHEET_SL_CA = _SHEET + "2040493559"       # sản lượng bưu cục theo loại hàng / ca (Hàng mới Ca 1, Ca 2, Hàng tồn)
ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
MUC_TIEU_NV = 80.0        # mức Đạt %GTC của nhân viên (như bảng xếp hạng dashboard)
NV_THAP_TOP = 10          # số nhân viên %GTC thấp nhất đưa vào ảnh
NV_THAP_MIN_GAN = 20      # bỏ người có quá ít đơn gán trong ngày (vài đơn thì %GTC dao động quá mạnh)

PRIMARY, ACCENT = (0, 119, 182), (255, 140, 0)
OK, BAD, TEXT, MUTED, LINE = (40, 167, 69), (220, 53, 69), (33, 37, 41), (108, 117, 125), (233, 236, 239)


# ── Đọc số liệu ─────────────────────────────────────────────────────────
def norm(s) -> str:
    s = unicodedata.normalize("NFD", str(s or "").replace("đ", "d").replace("Đ", "D"))
    s = s.encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def so(v) -> float:
    """'79,27%' -> 79.27 · '1.051' -> 1051 · '4.5%' -> 4.5."""
    t = str(v).strip().replace("%", "").replace(" ", "")
    if not t or t.lower() == "nan":
        return float("nan")
    if "," in t:                      # kiểu Việt Nam: dấu chấm ngăn nghìn, dấu phẩy thập phân
        t = t.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", t):
        t = t.replace(".", "")
    try:
        return float(t)
    except ValueError:
        return float("nan")


def doc_csv(url: str) -> pd.DataFrame:
    r = requests.get(url, timeout=60)
    r.raise_for_status()
    d = pd.read_csv(io.StringIO(r.content.decode("utf-8")), dtype=str)
    d.attrs["cot"] = {norm(c): c for c in d.columns}
    return d


def ngay(s: pd.Series) -> pd.Series:
    s = s.astype(str).str.strip()
    iso = s.str.match(r"^\d{4}-\d{2}-\d{2}")
    return pd.to_datetime(s.where(iso), errors="coerce").fillna(
        pd.to_datetime(s.where(~iso), dayfirst=True, errors="coerce"))


def la_tong(ten) -> bool:
    return norm(ten) in ("grand total", "tong so", "tong")


def ten_bc(s) -> str:
    return "TỔNG" if la_tong(s) else re.sub(r"^\(\s*QBI\s*\)\s*", "", str(s))


def doc_kpi(cot_kpi: str) -> dict[tuple[int, str], float]:
    """(tháng, tên bưu cục chuẩn hóa, Tổng = 'tong') -> KPI của cột có tên chứa `cot_kpi` (đã chuẩn hóa)."""
    d = doc_csv(SHEET_KPI)
    cot = d.attrs["cot"]
    c = next(c for k, c in cot.items() if cot_kpi in k and "tts" not in k)
    out = {}
    for _, r in d.iterrows():
        try:
            th = int(float(so(r[cot["thang"]])))
        except (ValueError, TypeError):
            continue
        out[(th, "tong" if la_tong(r[cot["buu cuc"]]) else norm(r[cot["buu cuc"]]))] = so(r[c])
    return out


def doc_gtc() -> pd.DataFrame:
    d = doc_csv(SHEET_GTC)
    cot = d.attrs["cot"]
    g = pd.DataFrame({"Ngày": ngay(d[cot["ngay"]]), "Bưu cục": d[cot["buu cuc"]].astype(str).str.strip(),
                      "Volume": d[cot["volume"]].map(so), "Gán": d[cot["gan"]].map(so),
                      "v": d[cot["gtc"]].map(so)}).dropna(subset=["Ngày", "v"])
    return _khoa(g)


def doc_tra() -> pd.DataFrame:
    d = doc_csv(SHEET_TRA)
    cot = d.attrs["cot"]
    c_v = next(c for k, c in cot.items() if "return" in k or "tra" in k)
    t = pd.DataFrame({"Ngày": ngay(d[cot["ngay"]]), "Bưu cục": d[cot["buu cuc"]].astype(str).str.strip(),
                      "v": d[c_v].map(so)}).dropna(subset=["Ngày", "v"])
    return _khoa(t)


def _khoa(g: pd.DataFrame) -> pd.DataFrame:
    g = g[g["Bưu cục"].ne("") & g["Bưu cục"].ne("nan")].copy()
    g["k"] = g["Bưu cục"].map(lambda b: "tong" if la_tong(b) else norm(b))
    return g


def doc_ca() -> pd.DataFrame:
    d = doc_csv(SHEET_CA)
    cot = d.attrs["cot"]
    c = pd.DataFrame({"Ngày": ngay(d[cot["ngay"]]), "Bưu cục": d[cot["buu cuc"]].astype(str).str.strip(),
                      "NV": d[cot["nhan vien"]].astype(str).str.strip(), "Ca": d[cot["ca"]].astype(str).str.strip(),
                      "t": d[cot["tong don"]].map(so), "g": d[cot["tong don gtc"]].map(so)})
    c = c.dropna(subset=["Ngày"]).fillna({"t": 0, "g": 0})
    return c[c["t"] > 0]


def doc_sl_ca() -> pd.DataFrame:
    """Sheet sản lượng theo ca: Ngày, Bưu cục, Loại Hàng (Ca), Volume, % Gán, % GTC (có dòng Grand Total)."""
    d = doc_csv(SHEET_SL_CA)
    cot = d.attrs["cot"]
    c_loai = next(c for k, c in cot.items() if "loai" in k or k == "ca")
    g = pd.DataFrame({"Ngày": ngay(d[cot["ngay"]]), "Bưu cục": d[cot["buu cuc"]].astype(str).str.strip(),
                      "Loại": d[c_loai].astype(str).str.strip(), "Volume": d[cot["volume"]].map(so),
                      "Gán": d[cot["gan"]].map(so), "v": d[cot["gtc"]].map(so)}).dropna(subset=["Ngày", "v"])
    g = _khoa(g)
    g["kb"] = g["k"]                                   # khóa bưu cục
    g["k"] = g["k"] + "|" + g["Loại"].map(norm)        # khóa bưu cục × loại hàng: kiểm tra ngày mới đủ từng ô
    return g


def ngay_moi(g: pd.DataFrame) -> tuple[pd.Timestamp | None, str]:
    """Ngày mới nhất ĐÃ ĐỦ số liệu: đủ các bưu cục (và dòng Tổng) có ở ngày trước đó. Trả (ngày, lý do nếu chưa)."""
    if g.empty:
        return None, "sheet chưa có số liệu"
    d0 = g["Ngày"].max()
    co = set(g.loc[g["Ngày"] == d0, "k"])
    truoc = g[g["Ngày"] < d0]
    can = set(truoc.loc[truoc["Ngày"] == truoc["Ngày"].max(), "k"]) if not truoc.empty else set()
    thieu = can - co
    if thieu:
        ten = dict(zip(g["k"], g["Bưu cục"]))
        return None, f"ngày {d0:%d/%m} còn thiếu {', '.join(sorted(ten_bc(ten.get(k, k)) for k in thieu))}"
    return d0, ""


def bang_chi_so(g: pd.DataFrame, kpi: dict, d0: pd.Timestamp, w: pd.DataFrame | None = None,
                cao_tot: bool = True) -> pd.DataFrame:
    """Mỗi bưu cục một dòng, Tổng cuối: v (giá trị ngày), KPI, N1 (ngày trước), Lũy kế tháng (theo trọng số
    Volume của `w` — sheet GTC tổng — nếu có, không thì cột Volume của chính `g`, thiếu nữa thì bình quân ngày)."""
    hom, truoc = g[g["Ngày"] == d0], g[g["Ngày"] < d0]
    d1 = truoc["Ngày"].max() if not truoc.empty else pd.NaT
    thang = g[(g["Ngày"] >= d0.replace(day=1)) & (g["Ngày"] <= d0)]
    if w is not None and not w.empty:
        thang = thang.merge(w[["Ngày", "k", "Volume"]], on=["Ngày", "k"], how="left", suffixes=("_x", ""))
    rows = []
    for _, r in hom.iterrows():
        x1 = truoc[(truoc["Ngày"] == d1) & (truoc["k"] == r["k"])]
        t = thang[thang["k"] == r["k"]]
        vol = pd.to_numeric(t["Volume"], errors="coerce") if "Volume" in t else pd.Series(1.0, index=t.index)
        vol = vol.fillna(vol.mean() if vol.notna().any() else 1.0)
        rows.append({**r.to_dict(), "tong": r["k"] == "tong",
                     "KPI": kpi.get((d0.month, r["k"]), float("nan")),
                     "N1": float(x1["v"].iloc[0]) if len(x1) else float("nan"),
                     "Lũy kế": float((t["v"] * vol).sum() / vol.sum()) if vol.sum() > 0 else float("nan")})
    # bưu cục tốt nhất lên đầu, Tổng cuối
    b = pd.DataFrame(rows).sort_values(["tong", "v"], ascending=[True, not cao_tot]).reset_index(drop=True)
    b.attrs["d1"] = d1
    return b


# ── Vẽ ảnh ─────────────────────────────────────────────────────────────
def font(bold: bool, size: int):
    try:
        return ImageFont.truetype(os.path.join(ASSETS, "fonts",
                                               "LiberationSans-Bold.ttf" if bold else "LiberationSans-Regular.ttf"), size)
    except OSError:
        return ImageFont.load_default()


def pct(v, n=2) -> str:
    return "–" if v is None or pd.isna(v) else f"{v:.{n}f}%".replace(".", ",")


def nghin(v) -> str:
    return "–" if v is None or pd.isna(v) else f"{v:,.0f}".replace(",", ".")


def kpi_txt(v) -> str:
    return "–" if pd.isna(v) else (pct(v, 0) if float(v).is_integer() else pct(v, 1))


S = 2


def ve_bang(title: str, subtitle: str, cols: list, rows: list, foot: str, groups: list | None = None,
            W: int = 1400) -> bytes:
    """Ảnh bảng chung. cols: [(tiêu đề, mép x (px gốc), 'l'|'r')]. rows: [{"cells": [(chữ, màu, đậm) | None],
    "tong": bool, "mui_ten": {chỉ số cột: True tăng / False giảm}}]. groups: [(tên, x0, x1)] tiêu đề nhóm cột."""
    W *= S
    PAD = 40 * S
    HEAD_H, TH_H, ROW_H, FOOT_H = 170 * S, (96 if groups else 70) * S, 70 * S, 80 * S
    H = HEAD_H + 24 * S + TH_H + ROW_H * len(rows) + FOOT_H
    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    # đầu ảnh: nền xanh, logo, tiêu đề, dải cam (giống ảnh xếp hạng của dashboard)
    d.rectangle([0, 0, W, HEAD_H], fill=PRIMARY)
    d.rectangle([0, HEAD_H - 8 * S, W, HEAD_H], fill=ACCENT)
    x_text = PAD
    try:
        logo = Image.open(os.path.join(ASSETS, "logo.png")).convert("RGBA")
        lh = 72 * S
        logo = logo.resize((round(logo.width * lh / logo.height), lh), Image.LANCZOS)
        px, py = 18 * S, 14 * S
        pw, ph = logo.width + 2 * px, lh + 2 * py
        y0 = (HEAD_H - 8 * S - ph) // 2
        d.rounded_rectangle([PAD, y0, PAD + pw, y0 + ph], radius=14 * S, fill=(255, 255, 255))
        img.paste(logo, (PAD + px, y0 + py), logo)
        x_text = PAD + pw + 36 * S
    except OSError:
        pass
    size = 40
    while size > 26 and d.textlength(title, font=font(True, size * S)) > W - x_text - PAD:
        size -= 2
    d.text((x_text, 38 * S), title, font=font(True, size * S), fill=(255, 255, 255))
    d.text((x_text, 100 * S), subtitle, font=font(False, 25 * S), fill=(225, 240, 250))

    f_th, f_grp = font(True, 18 * S), font(True, 20 * S)
    f_td, f_tdb, f_sm = font(False, 24 * S), font(True, 25 * S), font(False, 19 * S)
    y = HEAD_H + 24 * S
    d.rectangle([PAD, y, W - PAD, y + TH_H], fill=(232, 243, 250))
    y_c = y + (66 if groups else 35) * S
    for ten, x0, x1 in groups or []:
        d.text(((x0 + x1) * S // 2, y + 26 * S), ten, font=f_grp, fill=PRIMARY, anchor="mm")
        d.line([x0 * S + 6 * S, y + 42 * S, x1 * S - 6 * S, y + 42 * S], fill=PRIMARY, width=S)
    for t, x, a in cols:
        d.text((x * S, y_c), t, font=f_th, fill=PRIMARY, anchor="lm" if a == "l" else "rm")
    y += TH_H
    for i, r in enumerate(rows):
        tong = r.get("tong")
        nen = (255, 248, 230) if tong else ((247, 250, 252) if i % 2 else (255, 255, 255))
        d.rectangle([PAD, y, W - PAD, y + ROW_H], fill=nen)
        if tong:
            d.line([PAD, y, W - PAD, y], fill=PRIMARY, width=2 * S)
        d.line([PAD, y + ROW_H, W - PAD, y + ROW_H], fill=LINE, width=S)
        cy = y + ROW_H // 2
        for j, ((_, x, a), cell) in enumerate(zip(cols, r["cells"])):
            if cell is None:
                continue
            txt, mau, dam = cell
            f = f_tdb if (dam or tong) else f_td
            d.text((x * S, cy), txt, font=f, fill=mau, anchor="lm" if a == "l" else "rm")
            if j in r.get("mui_ten", {}):           # ▲ / ▼ vẽ tay trước chữ (không phụ thuộc phông)
                len_, h = r["mui_ten"][j], 8 * S
                x1 = x * S - d.textlength(txt, font=f) - 8 * S
                x0 = x1 - 2 * h
                pts = ([(x0, cy + h * .6), (x0 + h, cy - h * .8), (x1, cy + h * .6)] if len_ else
                       [(x0, cy - h * .6), (x0 + h, cy + h * .8), (x1, cy - h * .6)])
                d.polygon(pts, fill=mau)
        y += ROW_H
    d.text((PAD, y + FOOT_H // 2), foot, font=f_sm, fill=MUTED, anchor="lm")
    d.rectangle([PAD, y + FOOT_H - 4 * S, W - PAD, y + FOOT_H - S], fill=PRIMARY)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def o_chenh(v, n1, cao_tot: bool):
    """Ô 'So N-1': chữ +x,xx / −x,xx và mũi tên; màu theo tốt / xấu."""
    if pd.isna(n1):
        return ("–", MUTED, False), None
    ch = v - n1
    tot = (ch >= 0) == cao_tot
    return (f"{'+' if ch >= 0 else '−'}{abs(ch):.2f}".replace(".", ","), OK if tot else BAD, False), ch >= 0


def mau_kpi(v, k, cao_tot: bool):
    if pd.isna(k) or pd.isna(v):
        return TEXT
    v, k = round(float(v), 2), round(float(k), 2)      # so theo số đang hiện (6,00% với KPI 6% là đạt)
    return OK if ((v >= k) if cao_tot else (v <= k)) else BAD


# ── Báo cáo ─────────────────────────────────────────────────────────────
def bc_gtc(d0=None):
    g = doc_gtc()
    if d0 is None:
        d0, ly_do = ngay_moi(g)
        if d0 is None:
            return None, ly_do
    b = bang_chi_so(g, doc_kpi("gtc"), d0)
    cols = [("BƯU CỤC", 60, "l"), ("HÀNG VỀ", 520, "r"), ("% GÁN", 680, "r"), ("%GTC", 860, "r"),
            ("KPI", 960, "r"), ("SO N-1", 1120, "r"), ("LŨY KẾ THÁNG", 1340, "r")]
    rows = []
    for _, r in b.iterrows():
        chenh, len_ = o_chenh(r["v"], r["N1"], True)
        rows.append({"tong": r["tong"], "mui_ten": {5: len_} if len_ is not None else {}, "cells": [
            (ten_bc(r["Bưu cục"]), TEXT, True), (nghin(r["Volume"]), TEXT, False), (pct(r["Gán"]), TEXT, False),
            (pct(r["v"]), mau_kpi(r["v"], r["KPI"], True), True), (kpi_txt(r["KPI"]), MUTED, False), chenh,
            (pct(r["Lũy kế"]), mau_kpi(r["Lũy kế"], r["KPI"], True), False)]})
    d1 = b.attrs["d1"]
    png = ve_bang("%GTC CÁC BƯU CỤC", f"Ngày {d0:%d/%m/%Y}  ·  KPI tháng {d0:%m/%Y}", cols, rows,
                  "%GTC xanh: đạt KPI · đỏ: chưa đạt  ·  SO N-1: chênh điểm % với "
                  + (f"ngày {d1:%d/%m}" if pd.notna(d1) else "ngày trước")
                  + f"  ·  Lũy kế: 01/{d0:%m} – {d0:%d/%m}, theo trọng số hàng về")
    return (d0, [(png, chu_thich(f"📊 %GTC ngày {d0:%d/%m/%Y}", b, True))]), ""


def bc_tra(d0=None):
    t = doc_tra()
    if d0 is None:
        d0, ly_do = ngay_moi(t)
        if d0 is None:
            return None, ly_do
    try:
        w = doc_gtc()
    except Exception:  # noqa: BLE001  (không có hàng về thì lũy kế lấy bình quân ngày)
        w = None
    b = bang_chi_so(t, doc_kpi("tra hang"), d0, w, cao_tot=False)
    cols = [("BƯU CỤC", 60, "l"), ("% TRẢ HÀNG", 560, "r"), ("KPI (≤)", 720, "r"), ("SO N-1", 960, "r"),
            ("LŨY KẾ THÁNG", 1340, "r")]
    rows = []
    for _, r in b.iterrows():
        chenh, len_ = o_chenh(r["v"], r["N1"], False)
        rows.append({"tong": r["tong"], "mui_ten": {3: len_} if len_ is not None else {}, "cells": [
            (ten_bc(r["Bưu cục"]), TEXT, True), (pct(r["v"]), mau_kpi(r["v"], r["KPI"], False), True),
            (kpi_txt(r["KPI"]), MUTED, False), chenh,
            (pct(r["Lũy kế"]), mau_kpi(r["Lũy kế"], r["KPI"], False), False)]})
    d1 = b.attrs["d1"]
    png = ve_bang("TỶ LỆ TRẢ HÀNG CÁC BƯU CỤC", f"Ngày {d0:%d/%m/%Y}  ·  KPI tháng {d0:%m/%Y} (càng thấp càng tốt)",
                  cols, rows, "Xanh: trong KPI · đỏ: vượt KPI  ·  SO N-1: chênh điểm % với "
                  + (f"ngày {d1:%d/%m}" if pd.notna(d1) else "ngày trước")
                  + f"  ·  Lũy kế: 01/{d0:%m} – {d0:%d/%m}, theo trọng số hàng về")
    return (d0, [(png, chu_thich(f"↩️ Tỷ lệ trả hàng ngày {d0:%d/%m/%Y}", b, False))]), ""


def bc_ca(d0=None):
    """Năng suất bưu cục theo ca / loại hàng (Hàng mới Ca 1, Hàng mới Ca 2, Hàng tồn): hàng về, % gán, %GTC
    so với KPI %GTC tháng của từng bưu cục."""
    g = doc_sl_ca()
    if d0 is None:
        d0, ly_do = ngay_moi(g)
        if d0 is None:
            return None, ly_do
    x = g[g["Ngày"] == d0]
    kpi = doc_kpi("gtc")
    loai_ds = sorted(x["Loại"].unique(), key=lambda v: (norm(v).startswith("hang ton"), norm(v)))
    W = 380 + 340 * len(loai_ds)
    groups, cols = [], [("BƯU CỤC", 60, "l")]
    for i, ten in enumerate(loai_ds):
        x0 = 330 + i * 340
        groups.append((ten.upper(), x0, x0 + 320))
        cols += [("HÀNG VỀ", x0 + 100, "r"), ("% GÁN", x0 + 210, "r"), ("%GTC", x0 + 315, "r")]
    bcs = [b for b in dict.fromkeys(x["kb"]) if b != "tong"] + (["tong"] if (x["kb"] == "tong").any() else [])
    # bưu cục %GTC cả ngày (theo trọng số hàng về) cao xuống thấp, Tổng cuối
    def ca_ngay(kb):
        y = x[x["kb"] == kb]
        return float((y["v"] * y["Volume"]).sum() / y["Volume"].sum()) if y["Volume"].sum() else float("nan")
    bcs = sorted([b for b in bcs if b != "tong"], key=lambda b: -ca_ngay(b)) + [b for b in bcs if b == "tong"]
    rows, cap = [], [f"🕐 %GTC theo ca ngày {d0:%d/%m/%Y}"]
    for kb in bcs:
        y = x[x["kb"] == kb]
        k = kpi.get((d0.month, kb), float("nan"))
        ten = ten_bc(y["Bưu cục"].iloc[0])
        cells, phan = [(ten, TEXT, True)], []
        for loai in loai_ds:
            z = y[y["Loại"] == loai]
            if z.empty:
                cells += [None, None, ("–", MUTED, False)]
                continue
            r = z.iloc[0]
            cells += [(nghin(r["Volume"]), TEXT, False), (pct(r["Gán"], 1), TEXT, False),
                      (pct(r["v"], 1), mau_kpi(r["v"], k, True), True)]
            phan.append(f"{loai.replace('Hàng Mới ', '')} {pct(r['v'], 1)}")
        rows.append({"tong": kb == "tong", "cells": cells})
        cap.append(f"{'➡️ ' if kb == 'tong' else '• '}{ten}: " + " · ".join(phan)
                   + ("" if pd.isna(k) else f" (KPI {kpi_txt(k)})"))
    png = ve_bang("%GTC BƯU CỤC THEO CA", f"Ngày {d0:%d/%m/%Y}  ·  KPI tháng {d0:%m/%Y}", cols, rows,
                  "%GTC xanh: đạt KPI %GTC tháng của bưu cục · đỏ: chưa đạt  ·  Hàng tồn: hàng tồn từ ngày trước",
                  groups, W=W)
    return (d0, [(png, "\n".join(cap))]), ""


def bc_nv(d0=None):
    """Danh sách nhân viên %GTC thấp nhất trong ngày (sheet Năng suất nhân viên theo ca)."""
    c = doc_ca()
    if c.empty:
        return None, "sheet chưa có số liệu"
    if d0 is None:
        # Sheet theo ca cập nhật dần trong ngày: chỉ gửi khi ngày mới đủ các bưu cục của ngày trước VÀ tổng đơn
        # gán đạt ít nhất 70% mức thường ngày (trung vị 7 ngày trước).
        d0 = c["Ngày"].max()
        tong = c.groupby("Ngày")["t"].sum()
        truoc = tong[tong.index < d0].tail(7)
        bc_truoc = set(c.loc[c["Ngày"] == tong[tong.index < d0].index.max(), "Bưu cục"]) if len(truoc) else set()
        thieu = bc_truoc - set(c.loc[c["Ngày"] == d0, "Bưu cục"])
        if thieu:
            return None, f"ngày {d0:%d/%m} còn thiếu {', '.join(sorted(ten_bc(x) for x in thieu))}"
        if len(truoc) and tong[d0] < 0.7 * truoc.median():
            return None, f"ngày {d0:%d/%m} mới có {nghin(tong[d0])} đơn gán (thường ~{nghin(truoc.median())})"
    x = c[c["Ngày"] == d0]
    ca_ds = sorted(x["Ca"].unique())
    # ── Ảnh 2: nhân viên %GTC thấp nhất ──
    nv = x.groupby(["NV", "Bưu cục"]).agg(t=("t", "sum"), g=("g", "sum")).reset_index()
    for ca in ca_ds:
        y = x[x["Ca"] == ca].groupby("NV")[["t", "g"]].sum()
        nv[f"r_{ca}"] = nv["NV"].map(y["g"] / y["t"].where(y["t"] > 0) * 100)
    nv["r"] = nv["g"] / nv["t"] * 100
    nv = nv[nv["t"] >= NV_THAP_MIN_GAN].sort_values(["r", "t"], ascending=[True, False]).head(NV_THAP_TOP)
    cols2 = [("#", 70, "r"), ("NHÂN VIÊN", 100, "l"), ("BƯU CỤC", 560, "l")]
    xr = 820
    for ca in ca_ds:
        cols2.append((f"%GTC {ca}", xr, "r"))
        xr += 150
    cols2 += [("GÁN", xr + 10, "r"), ("GTC", xr + 120, "r"), ("%GTC NGÀY", xr + 290, "r")]
    rows2 = []
    for i, (_, r) in enumerate(nv.iterrows(), start=1):
        ten = re.sub(r"^(\d+)_", r"\1 · ", r["NV"])
        rows2.append({"cells": [(str(i), MUTED, False), (ten[:34] + ("…" if len(ten) > 34 else ""), TEXT, True),
                                (ten_bc(r["Bưu cục"]), TEXT, False)]
                      + [(pct(r[f"r_{ca}"], 1), BAD if r[f"r_{ca}"] < MUC_TIEU_NV else OK, False)
                         if pd.notna(r[f"r_{ca}"]) else ("–", MUTED, False) for ca in ca_ds]
                      + [(nghin(r["t"]), TEXT, False), (nghin(r["g"]), TEXT, False), (pct(r["r"], 1), BAD, True)]})
    png2 = ve_bang(f"{len(nv)} NHÂN VIÊN %GTC THẤP NHẤT", f"Ngày {d0:%d/%m/%Y}  ·  tất cả bưu cục", cols2, rows2,
                   f"Xếp %GTC cả ngày thấp → cao  ·  chỉ tính người có từ {NV_THAP_MIN_GAN} đơn gán trong ngày  ·  "
                   f"đỏ: dưới {MUC_TIEU_NV:.0f}%", W=xr + 340)
    cap2 = "\n".join([f"⚠️ {len(nv)} nhân viên %GTC thấp nhất ngày {d0:%d/%m/%Y}"]
                     + [f"{i}. {re.sub(r'^[0-9]+_', '', r['NV'])} ({ten_bc(r['Bưu cục'])}): {pct(r['r'], 1)}"
                        for i, (_, r) in enumerate(nv.iterrows(), start=1)])
    return (d0, [(png2, cap2)]), ""


def chu_thich(dau: str, b: pd.DataFrame, cao_tot: bool) -> str:
    dong = [dau]
    for _, r in b.iterrows():
        k = r["KPI"]
        dat = "" if pd.isna(k) else (" ✅" if mau_kpi(r["v"], k, cao_tot) == OK else " 🔴")
        dong.append(f"{'➡️ ' if r['tong'] else '• '}{ten_bc(r['Bưu cục'])}: {pct(r['v'])}"
                    + ("" if pd.isna(k) else f" (KPI {kpi_txt(k)})") + dat)
    return "\n".join(dong)


BAO_CAO = {"gtc": bc_gtc, "ca": bc_ca, "nv": bc_nv, "tra": bc_tra}    # thứ tự gửi
CHO_DEN_GIO = 20          # sau 20h giờ VN, báo cáo sau không chờ báo cáo trước chưa có số liệu nữa


# ── Gửi Telegram ────────────────────────────────────────────────────────
def gui(anh: list[tuple[bytes, str]]) -> None:
    """Một ảnh: sendPhoto kèm chú thích. Nhiều ảnh: sendMediaGroup (album), mỗi ảnh một chú thích."""
    token, chat = os.environ.get("TELEGRAM_TOKEN", "").strip(), os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not (token and chat):
        sys.exit("Thiếu TELEGRAM_TOKEN / TELEGRAM_CHAT_ID.")
    base = os.environ.get("TELEGRAM_API_BASE", "https://api.telegram.org").rstrip("/")   # đổi chỉ khi thử
    api = f"{base}/bot{token}"
    if len(anh) == 1:
        r = requests.post(f"{api}/sendPhoto", data={"chat_id": chat, "caption": anh[0][1][:1024]},
                          files={"photo": ("anh.png", anh[0][0], "image/png")}, timeout=60)
    else:
        media = [{"type": "photo", "media": f"attach://a{i}", "caption": cap[:1024]} for i, (_, cap) in enumerate(anh)]
        r = requests.post(f"{api}/sendMediaGroup", data={"chat_id": chat, "media": json.dumps(media)},
                          files={f"a{i}": (f"a{i}.png", png, "image/png") for i, (png, _) in enumerate(anh)},
                          timeout=90)
    if not r.ok or not r.json().get("ok"):
        sys.exit(f"Telegram từ chối: HTTP {r.status_code} {r.text[:300].replace(token, '***')}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--only", default="", help="vd. gtc,tra,ca (mặc định: tất cả)")
    a = ap.parse_args()
    thu_muc = os.environ.get("BOT_STATE_DIR", ".bot_state")
    loi = 0
    gio_vn = (pd.Timestamp.now("UTC") + pd.Timedelta(hours=7)).hour

    def da_gui_ngay(ten):
        f = os.path.join(thu_muc, f"{ten}_last.txt")
        return open(f).read().strip() if os.path.exists(f) else ""
    chon = [x.strip() for x in a.only.split(",") if x.strip()]
    for ten in [t for t in BAO_CAO if not chon or t in chon]:
        state = os.path.join(thu_muc, f"{ten}_last.txt")
        try:
            kq, ly_do = BAO_CAO[ten]()
        except Exception as e:  # noqa: BLE001  (một báo cáo lỗi không chặn các báo cáo khác)
            print(f"[{ten}] lỗi đọc / vẽ: {e!r}")
            loi += 1
            continue
        if kq is None:
            print(f"[{ten}] chưa gửi: {ly_do}.")
            continue
        d0, anh = kq
        da_gui = open(state).read().strip() if os.path.exists(state) else ""
        if da_gui == f"{d0:%Y-%m-%d}" and not (a.force or a.dry_run):
            print(f"[{ten}] ngày {d0:%d/%m} đã gửi rồi.")
            continue
        # Giữ thứ tự: báo cáo đứng trước chưa gửi ngày D thì chờ (trừ khi đã quá CHO_DEN_GIO).
        truoc = [t for t in list(BAO_CAO)[:list(BAO_CAO).index(ten)] if da_gui_ngay(t) < f"{d0:%Y-%m-%d}"]
        if truoc and gio_vn < CHO_DEN_GIO and not (a.force or a.dry_run or chon):
            print(f"[{ten}] ngày {d0:%d/%m} chờ gửi sau: {', '.join(truoc)}.")
            continue
        if a.dry_run:
            for i, (png, cap) in enumerate(anh):
                open(f"bot_{ten}{'' if i == 0 else i + 1}.png", "wb").write(png)
                print(f"[{ten}] {cap}\n")
            continue
        gui(anh)
        os.makedirs(thu_muc, exist_ok=True)
        open(state, "w").write(f"{d0:%Y-%m-%d}")
        print(f"[{ten}] đã gửi ngày {d0:%d/%m}.")
    if loi:
        sys.exit(1)


if __name__ == "__main__":
    main()
