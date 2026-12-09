"""BOT gửi ảnh %GTC từng bưu cục lên nhóm Telegram khi sheet GTC tổng có số liệu ngày mới.

Chạy độc lập với dashboard (GitHub Actions gọi 30 phút một lần, xem .github/workflows/bot-gtc.yml):
    python bot_gtc.py              # có ngày mới (đủ các bưu cục) thì gửi ảnh, ghi lại ngày đã gửi
    python bot_gtc.py --dry-run    # chỉ vẽ ảnh ra bot_gtc.png, không gửi, không ghi trạng thái
    python bot_gtc.py --force      # gửi lại ngày mới nhất dù đã gửi

Biến môi trường:
    TELEGRAM_TOKEN, TELEGRAM_CHAT_ID  — bot và nhóm nhận (giống dashboard)
    BOT_STATE_FILE                    — file ghi ngày đã gửi (mặc định .bot_state/gtc_last.txt)

Số liệu: sheet GTC tổng (Ngày, Bưu cục, Volume, % Gán, % GTC; có dòng Grand Total) và sheet KPI (%GTC Tổng
theo tháng, từng bưu cục). %GTC lũy kế tháng = trung bình %GTC các ngày theo trọng số Volume (như dashboard).
"""
from __future__ import annotations

import argparse
import io
import os
import re
import sys
import unicodedata

import pandas as pd
import requests
from PIL import Image, ImageDraw, ImageFont

SHEET_GTC = "https://docs.google.com/spreadsheets/d/1lJt4ZXVjIPoUYZF73nsPmVfziJSBXBISUWU1ldSxWH4/export?format=csv&gid=1806026577"
SHEET_KPI = "https://docs.google.com/spreadsheets/d/1lJt4ZXVjIPoUYZF73nsPmVfziJSBXBISUWU1ldSxWH4/export?format=csv&gid=1344197558"
TONG = "Grand Total"
ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")

PRIMARY, ACCENT = (0, 119, 182), (255, 140, 0)
OK, BAD, TEXT, MUTED, LINE = (40, 167, 69), (220, 53, 69), (33, 37, 41), (108, 117, 125), (233, 236, 239)


# ── Đọc số liệu ─────────────────────────────────────────────────────────
def norm(s) -> str:
    s = unicodedata.normalize("NFD", str(s or "")).encode("ascii", "ignore").decode().lower()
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
    return pd.read_csv(io.StringIO(r.content.decode("utf-8")), dtype=str)


def ngay(s: pd.Series) -> pd.Series:
    s = s.astype(str).str.strip()
    iso = s.str.match(r"^\d{4}-\d{2}-\d{2}")
    return pd.to_datetime(s.where(iso), errors="coerce").fillna(
        pd.to_datetime(s.where(~iso), dayfirst=True, errors="coerce"))


def doc_gtc() -> pd.DataFrame:
    d = doc_csv(SHEET_GTC)
    cot = {norm(c): c for c in d.columns}
    g = pd.DataFrame({
        "Ngày": ngay(d[cot["ngay"]]),
        "Bưu cục": d[cot["buu cuc"]].astype(str).str.strip(),
        "Volume": d[cot["volume"]].map(so),
        "Gán": d[cot["gan"]].map(so),
        "GTC": d[cot["gtc"]].map(so),
    }).dropna(subset=["Ngày", "GTC"])
    g = g[g["Bưu cục"].ne("") & g["Bưu cục"].ne("nan")]
    g["k"] = g["Bưu cục"].map(norm)
    return g


def doc_kpi() -> dict[tuple[int, str], float]:
    """(tháng, tên bưu cục chuẩn hóa) -> KPI %GTC Tổng."""
    d = doc_csv(SHEET_KPI)
    cot = {norm(c): c for c in d.columns}
    c_gtc = next(c for k, c in cot.items() if "gtc" in k and "tts" not in k)
    out = {}
    for _, r in d.iterrows():
        try:
            th = int(float(so(r[cot["thang"]])))
        except (ValueError, TypeError):
            continue
        out[(th, norm(r[cot["buu cuc"]]))] = so(r[c_gtc])
    return out


def bang_ngay(g: pd.DataFrame, kpi: dict, d0: pd.Timestamp) -> pd.DataFrame:
    """Mỗi bưu cục một dòng (Tổng cuối): Volume, %Gán, %GTC, KPI, chênh N-1, %GTC lũy kế tháng."""
    hom = g[g["Ngày"] == d0]
    truoc = g[g["Ngày"] < d0]
    d1 = truoc["Ngày"].max() if not truoc.empty else pd.NaT
    thang = g[(g["Ngày"] >= d0.replace(day=1)) & (g["Ngày"] <= d0)]
    rows = []
    for _, r in hom.iterrows():
        x1 = truoc[(truoc["Ngày"] == d1) & (truoc["k"] == r["k"])]
        t = thang[thang["k"] == r["k"]]
        vol = t["Volume"].fillna(0)
        luy_ke = float((t["GTC"] * vol).sum() / vol.sum()) if vol.sum() > 0 else float("nan")
        rows.append({
            "Bưu cục": TONG if r["k"] == norm(TONG) else r["Bưu cục"],
            "tong": r["k"] == norm(TONG),
            "Volume": r["Volume"], "Gán": r["Gán"], "GTC": r["GTC"],
            "KPI": kpi.get((d0.month, r["k"]), float("nan")),
            "N1": float(x1["GTC"].iloc[0]) if len(x1) else float("nan"),
            "Lũy kế": luy_ke,
        })
    b = pd.DataFrame(rows)
    if b.empty:
        return b
    b = b.sort_values(["tong", "GTC"], ascending=[True, False]).reset_index(drop=True)
    b.attrs["d1"] = d1
    return b


# ── Vẽ ảnh ─────────────────────────────────────────────────────────────
def font(bold: bool, size: int):
    try:
        return ImageFont.truetype(os.path.join(ASSETS, "fonts",
                                               "LiberationSans-Bold.ttf" if bold else "LiberationSans-Regular.ttf"), size)
    except OSError:
        return ImageFont.load_default()


def ten_bc(s: str) -> str:
    return "TỔNG" if s == TONG else re.sub(r"^\(\s*QBI\s*\)\s*", "", s)


def pct(v, n=2) -> str:
    return "–" if pd.isna(v) else f"{v:.{n}f}%".replace(".", ",")


def nghin(v) -> str:
    return "–" if pd.isna(v) else f"{v:,.0f}".replace(",", ".")


def ve_anh(b: pd.DataFrame, d0: pd.Timestamp) -> bytes:
    S = 2
    W, PAD = 1400 * S, 40 * S
    HEAD_H, TH_H, ROW_H, FOOT_H = 170 * S, 70 * S, 78 * S, 80 * S
    H = HEAD_H + 24 * S + TH_H + ROW_H * len(b) + FOOT_H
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
    d.text((x_text, 38 * S), "%GTC CÁC BƯU CỤC", font=font(True, 40 * S), fill=(255, 255, 255))
    d.text((x_text, 100 * S), f"Ngày {d0:%d/%m/%Y}  ·  KPI tháng {d0:%m/%Y}", font=font(False, 25 * S),
           fill=(225, 240, 250))

    # bảng
    cols = [("BƯU CỤC", PAD + 20 * S, "l"), ("HÀNG VỀ", 520 * S, "r"), ("% GÁN", 680 * S, "r"),
            ("%GTC", 860 * S, "r"), ("KPI", 960 * S, "r"), ("SO N-1", 1120 * S, "r"),
            ("LŨY KẾ THÁNG", W - PAD - 20 * S, "r")]
    f_th, f_td, f_tdb, f_sm = font(True, 19 * S), font(False, 26 * S), font(True, 28 * S), font(False, 19 * S)
    y = HEAD_H + 24 * S
    d.rectangle([PAD, y, W - PAD, y + TH_H], fill=(232, 243, 250))
    for t, x, a in cols:
        d.text((x, y + TH_H // 2), t, font=f_th, fill=PRIMARY, anchor="lm" if a == "l" else "rm")
    y += TH_H

    def tam_giac(x_phai, cy, len_):
        """Mũi tên ▲ / ▼ vẽ tay (không phụ thuộc phông)."""
        h = 9 * S
        x0 = x_phai - 2 * h
        if len_:
            d.polygon([(x0, cy + h * 0.6), (x0 + h, cy - h * 0.8), (x0 + 2 * h, cy + h * 0.6)], fill=OK)
        else:
            d.polygon([(x0, cy - h * 0.6), (x0 + h, cy + h * 0.8), (x0 + 2 * h, cy - h * 0.6)], fill=BAD)
        return x0 - 8 * S

    for i, r in b.iterrows():
        tong = bool(r["tong"])
        nen = (255, 248, 230) if tong else ((247, 250, 252) if i % 2 else (255, 255, 255))
        d.rectangle([PAD, y, W - PAD, y + ROW_H], fill=nen)
        if tong:
            d.line([PAD, y, W - PAD, y], fill=PRIMARY, width=2 * S)
        d.line([PAD, y + ROW_H, W - PAD, y + ROW_H], fill=LINE, width=S)
        cy = y + ROW_H // 2
        ft = f_tdb if tong else f_td
        d.text((cols[0][1], cy), ten_bc(r["Bưu cục"]), font=f_tdb, fill=TEXT, anchor="lm")
        d.text((cols[1][1], cy), nghin(r["Volume"]), font=ft, fill=TEXT, anchor="rm")
        d.text((cols[2][1], cy), pct(r["Gán"]), font=ft, fill=TEXT, anchor="rm")
        dat = pd.notna(r["KPI"]) and r["GTC"] >= r["KPI"]
        mau = (OK if dat else BAD) if pd.notna(r["KPI"]) else TEXT
        d.text((cols[3][1], cy), pct(r["GTC"]), font=f_tdb, fill=mau, anchor="rm")
        d.text((cols[4][1], cy), pct(r["KPI"], 0) if pd.notna(r["KPI"]) and float(r["KPI"]).is_integer()
               else pct(r["KPI"], 1), font=f_sm, fill=MUTED, anchor="rm")
        if pd.notna(r["N1"]):
            ch = r["GTC"] - r["N1"]
            txt = f"{'+' if ch >= 0 else '−'}{abs(ch):.2f}".replace(".", ",")
            d.text((cols[5][1], cy), txt, font=ft, fill=OK if ch >= 0 else BAD, anchor="rm")
            tam_giac(cols[5][1] - d.textlength(txt, font=ft) - 8 * S, cy, ch >= 0)
        else:
            d.text((cols[5][1], cy), "–", font=ft, fill=MUTED, anchor="rm")
        lk_dat = pd.notna(r["KPI"]) and pd.notna(r["Lũy kế"]) and r["Lũy kế"] >= r["KPI"]
        d.text((cols[6][1], cy), pct(r["Lũy kế"]), font=ft,
               fill=(OK if lk_dat else BAD) if pd.notna(r["KPI"]) else TEXT, anchor="rm")
        y += ROW_H

    d1 = b.attrs.get("d1")
    foot = ("%GTC xanh: đạt KPI · đỏ: chưa đạt  ·  SO N-1: chênh điểm % với "
            + (f"ngày {d1:%d/%m}" if pd.notna(d1) else "ngày trước")
            + f"  ·  Lũy kế: 01/{d0:%m} – {d0:%d/%m}, theo trọng số hàng về")
    d.text((PAD, y + FOOT_H // 2), foot, font=f_sm, fill=MUTED, anchor="lm")
    d.rectangle([PAD, y + FOOT_H - 4 * S, W - PAD, y + FOOT_H - S], fill=PRIMARY)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def chu_thich(b: pd.DataFrame, d0: pd.Timestamp) -> str:
    dong = [f"📊 %GTC ngày {d0:%d/%m/%Y}"]
    for _, r in b.iterrows():
        k = r["KPI"]
        dau = "" if pd.isna(k) else (" ✅" if r["GTC"] >= k else " 🔴")
        kpi = "" if pd.isna(k) else f" (KPI {k:g}%)"
        dong.append(f"{'• ' if not r['tong'] else '➡️ '}{ten_bc(r['Bưu cục'])}: {pct(r['GTC'])}{kpi}{dau}")
    return "\n".join(dong)


# ── Gửi Telegram ────────────────────────────────────────────────────────
def gui(png: bytes, caption: str) -> None:
    token, chat = os.environ.get("TELEGRAM_TOKEN", "").strip(), os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not (token and chat):
        sys.exit("Thiếu TELEGRAM_TOKEN / TELEGRAM_CHAT_ID.")
    r = requests.post(f"https://api.telegram.org/bot{token}/sendPhoto", data={"chat_id": chat, "caption": caption},
                      files={"photo": ("gtc.png", png, "image/png")}, timeout=60)
    if not r.ok or not r.json().get("ok"):
        sys.exit(f"Telegram từ chối: HTTP {r.status_code} {r.text[:300].replace(token, '***')}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    state = os.environ.get("BOT_STATE_FILE", ".bot_state/gtc_last.txt")

    g = doc_gtc()
    if g.empty:
        print("Sheet GTC tổng chưa có số liệu.")
        return
    d0 = g["Ngày"].max()
    # Chỉ gửi khi ngày mới đã đủ: có dòng Tổng và đủ các bưu cục của ngày trước đó.
    co = set(g.loc[g["Ngày"] == d0, "k"])
    truoc = g[g["Ngày"] < d0]
    can = set(truoc.loc[truoc["Ngày"] == truoc["Ngày"].max(), "k"]) if not truoc.empty else {norm(TONG)}
    thieu = can - co
    if thieu:
        ten = dict(zip(g["k"], g["Bưu cục"]))
        print(f"Ngày {d0:%d/%m} chưa đủ số liệu, còn thiếu: {', '.join(sorted(ten.get(k, k) for k in thieu))}.")
        return
    da_gui = open(state).read().strip() if os.path.exists(state) else ""
    if da_gui == f"{d0:%Y-%m-%d}" and not (a.force or a.dry_run):
        print(f"Ngày {d0:%d/%m} đã gửi rồi.")
        return

    b = bang_ngay(g, doc_kpi(), d0)
    png, cap = ve_anh(b, d0), chu_thich(b, d0)
    if a.dry_run:
        open("bot_gtc.png", "wb").write(png)
        print(cap)
        print("Đã vẽ bot_gtc.png (không gửi).")
        return
    gui(png, cap)
    os.makedirs(os.path.dirname(state) or ".", exist_ok=True)
    open(state, "w").write(f"{d0:%Y-%m-%d}")
    print(f"Đã gửi ảnh %GTC ngày {d0:%d/%m}.")


if __name__ == "__main__":
    main()
