"""紹介投稿に添える画像と動画を作る。

  画像（1080x1350）  B: 地図が主役（基本）／ A: 写真が主役（良い写真が 3 枚以上ある道）
  動画（1080x1920）  Instagram の Reels 用。版（variant）を切り替えて反応を比べる

素材
  地図: 国土地理院の航空写真（シームレス空中写真）。画面に出典を表示する
  写真: Wikimedia Commons の写真のうち、写真審査で 4 点以上・場所と合うもの。撮影者と許諾を画面に表示する
        投稿者の YouTube 動画の映像は使わない（著作権の都合）
  文字: Noto Sans JP（SIL Open Font License）。初回に Google Fonts から取得して out/cache/fonts に置く
  音楽: 環境変数 ZEKKEI_BGM のファイル、無ければ out/cache/bgm/default.m4a（どちらも無ければ無音）
"""
import json
import math
import os
import re
import sqlite3
import subprocess
import time
import urllib.request

from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(HERE, "out", "cache")
TILE_URL = "https://cyberjapandata.gsi.go.jp/xyz/seamlessphoto/{z}/{x}/{y}.jpg"
UA = {"User-Agent": "zekkeido-creative/1.0 (https://apps.apple.com/jp/app/id6822182725; support@tidalworks.jp)"}
FONT_CSS = "https://fonts.googleapis.com/css2?family=Noto+Sans+JP:wght@{w}"
ORANGE = (255, 122, 26)
NAVY = (12, 20, 33)
SEA = (22, 52, 76)
WHITE = (255, 255, 255)
MAP_CREDIT = "地図: 国土地理院"
APP_LINE = "全国3,000本以上の絶景ルート"
GOOD_SCORE = 4


# ---------------------------------------------------------------- 素材の取得

def _get(url: str, timeout: int = 40, tries: int = 3) -> bytes:
    for a in range(tries):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read()
        except Exception as e:
            if "429" in str(e) and a < tries - 1:
                time.sleep(30 * (a + 1))
                continue
            if a < tries - 1:
                time.sleep(3)
                continue
            raise


def font_path(weight: int) -> str:
    os.makedirs(os.path.join(CACHE, "fonts"), exist_ok=True)
    fn = os.path.join(CACHE, "fonts", f"NotoSansJP-{weight}.ttf")
    if not os.path.exists(fn):
        css = urllib.request.urlopen(urllib.request.Request(FONT_CSS.format(w=weight), headers={"User-Agent": "Mozilla/4.0"}),
                                     timeout=30).read().decode()
        url = re.search(r"https://fonts\.gstatic\.com/[^)]+", css).group(0)
        data = _get(url, timeout=120)
        with open(fn + ".tmp", "wb") as f:
            f.write(data)
        os.replace(fn + ".tmp", fn)
    return fn


_FONTS = {}


def font(weight: int, size: int) -> ImageFont.FreeTypeFont:
    key = (weight, size)
    if key not in _FONTS:
        _FONTS[key] = ImageFont.truetype(font_path(weight), size)
    return _FONTS[key]


def B(size):  # 太字
    return font(800, size)


def M(size):  # 本文
    return font(500, size)


def photo_hi(url: str) -> Image.Image | None:
    """Wikimedia の縮小版（幅 960px）なら、幅 1920px の版を先に試す。取れなければ元の URL"""
    if "/960px-" in url:
        im = photo(url.replace("/960px-", "/1920px-"))
        if im:
            return im
    return photo(url)


def usable(im: Image.Image | None, w: int, h: int, max_zoom: float = 3.0) -> bool:
    """画面（w×h）を埋めるのに引き伸ばしすぎる写真は使わない（横長のパノラマや小さい写真が粗く見えるため）"""
    if im is None:
        return False
    iw, ih = im.size
    return iw / ih <= 2.0 and max(w / iw, h / ih) <= max_zoom


def photo(url: str) -> Image.Image | None:
    os.makedirs(os.path.join(CACHE, "photos"), exist_ok=True)
    fn = os.path.join(CACHE, "photos", re.sub(r"[^A-Za-z0-9._-]", "_", url[-120:]))
    if not os.path.exists(fn):
        try:
            data = _get(url)
        except Exception:
            return None
        with open(fn, "wb") as f:
            f.write(data)
        time.sleep(1.0)   # Wikimedia に負荷をかけない
    try:
        return Image.open(fn).convert("RGB")
    except Exception:
        return None


# ---------------------------------------------------------------- 地図

def _px(lon, lat, z):
    n = 256 * 2 ** z
    s = math.sin(math.radians(lat))
    return (lon + 180) / 360 * n, (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n


def _tile(z, x, y):
    os.makedirs(os.path.join(CACHE, "tiles"), exist_ok=True)
    fn = os.path.join(CACHE, "tiles", f"{z}_{x}_{y}.jpg")
    if not os.path.exists(fn):
        try:
            data = _get(TILE_URL.format(z=z, x=x, y=y), timeout=20, tries=2)
        except Exception:
            return None
        with open(fn, "wb") as f:
            f.write(data)
    try:
        return Image.open(fn).convert("RGB")
    except Exception:
        return None


def render_map(coords, width, height, pad=0.2, max_z=17, fit=(1.0, 1.0), center=(0.5, 0.5)):
    """ルートが収まる最大のズームで航空写真を貼り合わせる。戻り値: (画像, 経緯度→画像座標)
    fit: ルートを収める範囲（幅・高さに対する割合）、center: ルートの中心を置く位置（割合）"""
    lons = [c[0] for c in coords]
    lats = [c[1] for c in coords]
    for z in range(max_z, 5, -1):
        x0, y1 = _px(min(lons), min(lats), z)
        x1, y0 = _px(max(lons), max(lats), z)
        if (x1 - x0) <= width * (1 - 2 * pad) * fit[0] and (y1 - y0) <= height * (1 - 2 * pad) * fit[1]:
            break
    left, top = (x0 + x1) / 2 - width * center[0], (y0 + y1) / 2 - height * center[1]
    img = Image.new("RGB", (width, height), SEA)
    for tx in range(int(left // 256), int((left + width) // 256) + 1):
        for ty in range(int(top // 256), int((top + height) // 256) + 1):
            t = _tile(z, tx, ty)
            if t:
                img.paste(t, (int(tx * 256 - left), int(ty * 256 - top)))
    # 写真の無い部分（黒いタイル）を海の色にする
    mask = img.convert("L").point(lambda v: 255 if v < 8 else 0)
    img.paste(Image.new("RGB", img.size, SEA), (0, 0), mask)
    # 撮影時期の違うタイルの境目を目立たなくする
    img = Image.blend(img, Image.new("RGB", img.size, NAVY), 0.18)

    def proj(lon, lat):
        px, py = _px(lon, lat, z)
        return px - left, py - top
    return img, proj


# ---------------------------------------------------------------- 描画の部品

def cover(img, w, h, fy=0.5):
    iw, ih = img.size
    s = max(w / iw, h / ih)
    img = img.resize((int(iw * s + 0.5), int(ih * s + 0.5)), Image.LANCZOS)
    iw, ih = img.size
    x, y = (iw - w) // 2, int((ih - h) * fy)
    return img.crop((x, y, x + w, y + h))


def gradient(w, h, a0=0, a1=200):
    g = Image.new("L", (1, h))
    for y in range(h):
        g.putpixel((0, y), int(a0 + (a1 - a0) * (y / max(1, h - 1)) ** 1.6))
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    layer.putalpha(g.resize((w, h)))
    return layer


def stext(base, xy, text, fnt, fill=WHITE, anchor="la", blur=6, alpha=170):
    sh = Image.new("RGBA", base.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).text((xy[0], xy[1] + 3), text, font=fnt, fill=(0, 0, 0, alpha), anchor=anchor)
    base.alpha_composite(sh.filter(ImageFilter.GaussianBlur(blur)))
    ImageDraw.Draw(base).text(xy, text, font=fnt, fill=fill, anchor=anchor)


def fit_font(text, weight, size, max_w, min_size=40):
    """幅に収まるまで文字を小さくする"""
    d = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    while size > min_size:
        f = font(weight, size)
        if d.textlength(text, font=f) <= max_w:
            return f
        size -= 4
    return font(weight, min_size)


def wrap(text, fnt, max_w, max_lines=2):
    """日本語を幅で折り返す。入りきらない分は「…」"""
    d = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    lines, cur = [], ""
    for ch in text:
        if d.textlength(cur + ch, font=fnt) > max_w:
            lines.append(cur)
            cur = ch
            if len(lines) == max_lines:
                break
        else:
            cur += ch
    else:
        lines.append(cur)
        return [l for l in lines if l]
    lines[-1] = lines[-1][:-1] + "…"
    return lines[:max_lines]


def pill(base, xy, text, fnt, hot=False, padx=24, pady=12):
    d = ImageDraw.Draw(base)
    l, t, r, b = d.textbbox((0, 0), text, font=fnt)
    w, h = r - l + padx * 2, b - t + pady * 2
    d.rounded_rectangle((xy[0], xy[1], xy[0] + w, xy[1] + h), radius=h // 2,
                        fill=ORANGE + (255,) if hot else (255, 255, 255, 235))
    d.text((xy[0] + padx - l, xy[1] + pady - t), text, font=fnt, fill=WHITE if hot else NAVY)
    return w, h


def route(base, pts, width=12, progress=1.0):
    if progress < 1.0:
        seg = [math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]
        goal, acc, cut = sum(seg) * progress, 0.0, [pts[0]]
        for i, s in enumerate(seg):
            if acc + s >= goal:
                r = (goal - acc) / s if s else 0
                cut.append((pts[i][0] + (pts[i + 1][0] - pts[i][0]) * r, pts[i][1] + (pts[i + 1][1] - pts[i][1]) * r))
                break
            cut.append(pts[i + 1])
            acc += s
        pts = cut
    if len(pts) < 2:
        return
    g = Image.new("RGBA", base.size, (0, 0, 0, 0))
    ImageDraw.Draw(g).line(pts, fill=(255, 255, 255, 200), width=width + 12, joint="curve")
    base.alpha_composite(g.filter(ImageFilter.GaussianBlur(7)))
    d = ImageDraw.Draw(base)
    d.line(pts, fill=WHITE, width=width + 6, joint="curve")
    d.line(pts, fill=ORANGE, width=width, joint="curve")


def marker(base, xy, label, fnt, W):
    d = ImageDraw.Draw(base)
    x, y = xy
    d.ellipse((x - 16, y - 16, x + 16, y + 16), fill=WHITE)
    d.ellipse((x - 10, y - 10, x + 10, y + 10), fill=ORANGE)
    if x > W * 0.55:
        stext(base, (x - 26, y), label, fnt, anchor="rm", blur=4, alpha=230)
    else:
        stext(base, (x + 26, y), label, fnt, anchor="lm", blur=4, alpha=230)


def _short_credit(c: str) -> str:
    """「撮影者 / CC BY-SA 3.0 / Wikimedia Commons」を、短い「撮影者 / 許諾」にする"""
    parts = [x.strip() for x in re.sub(r"\s*/\s*Wikimedia Commons\s*$", "", c or "").split(" / ")]
    who = re.sub(r"^(photo|Photo|写真)\s*[:：]\s*", "", parts[0])
    who = re.sub(r"\s*\(.*?\)|\s+Taken with.*$", "", who).strip()
    if len(who) > 22:
        who = who[:21] + "…"
    lic = next((x for x in parts[1:] if re.search(r"CC|Public domain|GFDL", x, re.I)), "")
    return f"{who} / {lic}" if lic else who


def credit_line(photos) -> str:
    names = []
    for p in photos:
        c = _short_credit(p["credit"] or "")
        if c and c not in names:
            names.append(c)
    s = "写真: " + "、".join(names) + " / Wikimedia Commons　" if names else ""
    return s + MAP_CREDIT



# ---------------------------------------------------------------- ブランド（アイコンとロゴ帯）

ICON = os.path.join(os.path.dirname(os.path.dirname(HERE)), "ios", "ZekkeiTouring", "Resources", "Assets.xcassets",
                    "AppIcon.appiconset", "icon_1024.png")
TAGLINE = "走って気持ちのいい道を、ライダー同士で共有する道の口コミ地図です。"
BRAND_BLUE = (52, 104, 176)
INK = (26, 30, 36)


def icon(size: int) -> Image.Image:
    """角を丸めたアプリのアイコン（RGBA）"""
    im = Image.open(ICON).convert("RGBA").resize((size, size), Image.LANCZOS)
    mask = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size * 4 - 1, size * 4 - 1), radius=int(size * 4 * 0.225), fill=255)
    im.putalpha(mask.resize((size, size), Image.LANCZOS))
    return im


def brand_panel(width: int, height: int = 230, radius: int = 0) -> Image.Image:
    """アイコン・ZEKKEI-DO・絶景道・説明文の帯（白地）"""
    p = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    d = ImageDraw.Draw(p)
    d.rounded_rectangle((0, 0, width - 1, height - 1), radius=radius, fill=(255, 255, 255, 250))
    isz = height - 76
    ic = icon(isz)
    sh = Image.new("RGBA", p.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle((36, 42, 36 + isz, 42 + isz), radius=int(isz * 0.225), fill=(0, 0, 0, 70))
    p.alpha_composite(sh.filter(ImageFilter.GaussianBlur(8)))
    p.alpha_composite(ic, (36, 34))
    x = 36 + isz + 34
    d.text((x, 34), "ZEKKEI-DO", font=B(24), fill=BRAND_BLUE)
    d.text((x - 2, 64), "絶景道", font=B(58), fill=INK)
    d.text((x + 196, 118), "iPhone・無料", font=M(24), fill=(110, 118, 128), anchor="ls")
    head, _, tail = TAGLINE.partition("、")
    lines = [head + "、", tail] if tail else wrap(TAGLINE, M(27), width - x - 30, 2)
    fs = 27
    while fs > 20 and max(d.textlength(ln, font=M(fs)) for ln in lines) > width - x - 26:
        fs -= 1
    for i, ln in enumerate(lines):
        d.text((x, 146 + i * (fs + 9)), ln, font=M(fs), fill=(52, 58, 66))
    return p


def badge(base, xy=(48, 120), size=72):
    """動画の各場面の左上に置く、小さなアイコンと名前"""
    sh = Image.new("RGBA", base.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle((xy[0], xy[1] + 4, xy[0] + size, xy[1] + size + 4), radius=int(size * 0.225),
                                         fill=(0, 0, 0, 110))
    base.alpha_composite(sh.filter(ImageFilter.GaussianBlur(6)))
    base.alpha_composite(icon(size), xy)
    stext(base, (xy[0] + size + 18, xy[1] + size // 2), "絶景道", B(40), anchor="lm", blur=5, alpha=200)

# ---------------------------------------------------------------- 素材を集める

def gather(db: sqlite3.Connection, road_id: int) -> dict:
    db.row_factory = sqlite3.Row
    r = dict(db.execute("select * from roads where id = ?", (road_id,)).fetchone())
    coords = json.loads(r["geom"]) if r.get("geom") else []
    if isinstance(coords, dict):
        coords = coords.get("coordinates", [])
    rows = db.execute("""select s.name, s.kind, s.lat, s.lng, s.photo_url, s.photo_credit, s.photo_source,
                                pr.score, pr.subject, pr.fits
                         from spots s left join photo_reviews pr on pr.photo_url = s.photo_url
                         where s.road_id = ?""", (road_id,)).fetchall()
    photos = []
    for s in rows:
        if s["photo_source"] != "commons" or not s["photo_url"] or (s["score"] or 0) < GOOD_SCORE:
            continue
        try:
            fits = json.loads(s["fits"] or "{}")
        except ValueError:
            fits = {}
        if fits.get(s["name"]) not in ("yes", "plausible"):
            continue
        photos.append({"name": s["name"], "kind": s["kind"], "lat": s["lat"], "lng": s["lng"], "url": s["photo_url"],
                       "credit": s["photo_credit"] or "", "score": s["score"], "subject": s["subject"] or ""})
    # 同じ写真が別の名前で付いていることがあるので、写真の URL で重複を除く
    seen, uniq = set(), []
    for p in sorted(photos, key=lambda p: (-(p["score"] or 0), p["subject"] != "landscape")):
        if p["url"] not in seen:
            seen.add(p["url"])
            uniq.append(p)
    return {"road": r, "coords": coords, "photos": uniq}


def layout_for(photos) -> str:
    """基本は B（地図が主役）。写真が充実している道（4 点以上が 3 枚以上、うち 5 点の風景写真がある）だけ A（写真が主役）"""
    if len(photos) >= 3 and any(p["subject"] == "landscape" and (p["score"] or 0) >= 5 for p in photos):
        return "A"
    return "B"


def display_name(name: str) -> str:
    """「国道257号（恵那メロディーライン）」→「国道257号・恵那メロディーライン」。別名が長いときは外す"""
    m = re.fullmatch(r"(.+?)（(.+?)）", name or "")
    if not m:
        return name or ""
    base, alias = m.group(1).strip(), m.group(2).strip()
    if "/" in alias or "／" in alias or len(alias) > 15:
        return base
    return f"{base}・{alias}"


def _meta(r, title=None):
    return {"name": title or display_name(r["name"]), "pref": r.get("prefecture") or "", "start": r.get("start_label") or "",
            "end": r.get("end_label") or "", "km": (r.get("length_m") or 0) / 1000,
            "scenery": float(r.get("scenery_hint") or 0), "winding": float(r.get("winding_hint") or 0)}


# ---------------------------------------------------------------- 画像

def card(data: dict, line: str, out: str, layout: str | None = None, title: str | None = None) -> str:
    layout = layout or layout_for(data["photos"])
    m = _meta(data["road"], title)
    W, H, PH = 1080, 1350, 230   # PH: 下のロゴ帯の高さ
    imgs = []
    for p in data["photos"]:
        im = photo_hi(p["url"])
        if usable(im, W, H - PH):
            imgs.append((p, im))
    if layout == "A" and len(imgs) < 1:
        layout = "B"
    scores = [(f"絶景度 {m['scenery']:.1f}", True), (f"ワインディング {m['winding']:.1f}", False), (f"{m['km']:.1f}km", False)]

    if layout == "A":
        hero_p, hero = max(imgs, key=lambda x: ((x[0]["subject"] == "landscape"), x[0]["score"] or 0))
        base = Image.new("RGBA", (W, H), NAVY + (255,))
        base.paste(cover(hero, W, 740, 0.55), (0, 0))
        base.alpha_composite(gradient(W, 440, 0, 220), (0, 300))
        stext(base, (60, 446), m["pref"], M(38))
        stext(base, (56, 498), m["name"], fit_font(m["name"], 800, 92, W - 112))
        for i, ln in enumerate(wrap(line, M(34), W - 120, 2)):
            stext(base, (60, 628 + i * 48), ln, M(34))
        mh = H - PH - 740
        mp, proj = render_map(data["coords"], W, mh, pad=0.13)
        mp = mp.convert("RGBA")
        pts = [proj(*c) for c in data["coords"]]
        route(mp, pts, width=9)
        marker(mp, pts[0], m["start"], B(28), W)
        marker(mp, pts[-1], m["end"], B(28), W)
        mp.alpha_composite(gradient(W, 140, 0, 150), (0, mh - 140))
        base.paste(mp, (0, 740))
        x = 40
        for txt, hot in scores:
            w, _ = pill(base, (x, 740 + mh - 96), txt, B(30), hot)
            x += w + 12
        used = [hero_p]
    else:
        mp, proj = render_map(data["coords"], W + 160, H - PH + 60, pad=0.2)
        base = Image.new("RGBA", (W, H), NAVY + (255,))
        base.paste(mp.crop((80, 0, 80 + W, H - PH + 60)), (0, 0))

        def pj(lon, lat):
            x, y = proj(lon, lat)
            return x - 80, y
        base.alpha_composite(gradient(W, 420, 200, 0), (0, 0))
        base.alpha_composite(gradient(W, 420, 0, 235), (0, H - PH - 360))
        pts = [pj(*c) for c in data["coords"]]
        route(base, pts, width=12)
        marker(base, pts[0], m["start"], B(30), W)
        marker(base, pts[-1], m["end"], B(30), W)
        stext(base, (56, 60), m["pref"], M(38))
        stext(base, (52, 108), m["name"], fit_font(m["name"], 800, 92, W - 104))
        used = []
        r = 84
        for i, (p, im) in enumerate(imgs[:3]):
            cx, cy = W - 136, 320 + i * 230
            sx, sy = pj(p["lng"], p["lat"])
            d = ImageDraw.Draw(base)
            if 0 < sx < W and 0 < sy < H - PH:
                d.line((sx, sy, cx - r, cy), fill=(255, 255, 255, 220), width=3)
                d.ellipse((sx - 9, sy - 9, sx + 9, sy + 9), fill=WHITE)
            mask = Image.new("L", (r * 2, r * 2), 0)
            ImageDraw.Draw(mask).ellipse((0, 0, r * 2 - 1, r * 2 - 1), fill=255)
            d.ellipse((cx - r - 6, cy - r - 6, cx + r + 6, cy + r + 6), fill=WHITE)
            base.paste(cover(im, r * 2, r * 2), (cx - r, cy - r), mask)
            stext(base, (cx, cy + r + 26), p["name"][:8], B(26), anchor="mm", blur=4, alpha=230)
            used.append(p)
        x = 56
        for txt, hot in scores:
            w, _ = pill(base, (x, H - PH - 190), txt, B(32), hot)
            x += w + 14
        for i, ln in enumerate(wrap(line, M(34), W - 116, 1)):
            stext(base, (58, H - PH - 100), ln, M(34))
    cr = credit_line(used)
    fs = 17
    while fs > 11 and ImageDraw.Draw(base).textlength(cr, font=M(fs)) > W - 44:
        fs -= 1
    stext(base, (W - 22, H - PH - 14), cr, M(fs), fill=(232, 238, 245), anchor="rs", blur=3, alpha=200)
    base.alpha_composite(brand_panel(W, PH), (0, H - PH))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    base.convert("RGB").save(out, quality=92)
    return layout


# ---------------------------------------------------------------- 動画

def _ease(t):
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def _fade(layer, a):
    if a >= 1:
        return layer
    out = layer.copy()
    out.putalpha(layer.getchannel("A").point(lambda v: int(v * max(0.0, a))))
    return out


def _kb(img, t, W, H, z0=1.0, z1=1.08, fx0=0.5, fx1=0.5):
    iw, ih = img.size
    s = max(W / iw, H / ih)
    z = z0 + (z1 - z0) * t
    vw, vh = W / (s * z), H / (s * z)
    fx = fx0 + (fx1 - fx0) * t
    x, y = (iw - vw) * fx, (ih - vh) * 0.5
    return img.crop((int(x), int(y), int(x + vw), int(y + vh))).resize((W, H), Image.BICUBIC)


# v3 を基本に、v1 を 3 本に 1 本混ぜて反応を比べる（2026-12-23 の Omi 氏の判断：妙義山道路の形が印象に残る）
REEL_VARIANTS = ("v3", "v3", "v1")


def reel(data: dict, line: str, channel: str, out: str, variant: str = "v1", bgm: str | None = None,
         title: str | None = None, points: list[str] | None = None) -> str:
    """v1: 写真 → ルート → スポット → まとめ（15 秒）
    v2: ルートから入る → スポット → まとめ（12 秒。冒頭で地図を見せる）"""
    W, H, FPS = 1080, 1920, 30
    m = _meta(data["road"], title)
    imgs = [(p, im) for p in data["photos"][:8] for im in [photo_hi(p["url"])] if usable(im, W, H)][:4]
    hero = next((im for p, im in imgs if p["subject"] == "landscape"), imgs[0][1] if imgs else None)
    if variant in ("v2", "v3") or hero is None:   # 冒頭に写真の場面が無い版は、写真をすべてスポットに回す
        spots = imgs[:3]
    else:
        spots = [x for x in imgs if x[1] is not hero][:3] or imgs[:1]

    MZ = 1.08
    # ルートは画面の上寄り（名前の下〜距離の表示の上）に収める
    mbig, proj = render_map(data["coords"], int(W * MZ), int(H * MZ), pad=0.12, fit=(0.92, 0.5), center=(0.5, 0.46))
    ptsbig = [proj(*c) for c in data["coords"]]
    SAFE_BOTTOM = H - 330   # Reels の説明文とボタンにかからない位置

    def layer(fn):
        l = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        fn(l)
        return l

    def t_hero(l):
        l.alpha_composite(gradient(W, 900, 0, 210), (0, H - 900))
        stext(l, (64, 1180), m["pref"], M(48))
        stext(l, (58, 1250), m["name"], fit_font(m["name"], 800, 118, W - 180))
        for i, ln in enumerate(wrap(line, M(48), W - 200, 2)):
            stext(l, (64, 1410 + i * 64), ln, M(48))
    L_hero = layer(t_hero)

    bg_end = (cover(hero, W, H).filter(ImageFilter.GaussianBlur(24)) if hero else Image.new("RGB", (W, H), NAVY))
    bg_end = Image.blend(bg_end, Image.new("RGB", (W, H), NAVY), 0.55).convert("RGBA")

    def t_end(l):
        d = ImageDraw.Draw(l)
        stext(l, (64, 300), m["name"], fit_font(m["name"], 800, 84, W - 200))
        y = 450
        for lab, val, hot in (("絶景度", f"{m['scenery']:.1f}", True), ("ワインディング", f"{m['winding']:.1f}", False),
                              ("距離", f"{m['km']:.1f}km", False)):
            d.rounded_rectangle((64, y, W - 184, y + 140), radius=28, fill=(ORANGE + (245,)) if hot else (255, 255, 255, 36))
            d.text((104, y + 70), lab, font=M(44), fill=WHITE, anchor="lm")
            d.text((W - 224, y + 70), val, font=B(70), fill=WHITE, anchor="rm")
            y += 165
        d.text((64, 960), f"参考: {channel} さんの動画", font=M(36), fill=(225, 232, 242))
        l.alpha_composite(brand_panel(W - 128 - 60, 230, radius=36), (64, 1080))
        d.rounded_rectangle((64, 1350, 704, 1446), radius=48, fill=WHITE)
        d.text((384, 1398), "App Store で「絶景道」", font=B(40), fill=NAVY, anchor="mm")
    L_end = layer(t_end)

    def sc_hero(t, a, b):
        fr = _kb(hero, (t - a) / (b - a + 0.4), W, H, 1.0, 1.06, 0.2, 0.7).convert("RGBA")
        fr.alpha_composite(_fade(L_hero, _ease((t - a - 0.3) / 0.6)))
        badge(fr)
        return fr

    def sc_map(t, a, b):
        lt = (t - a) / (b - a + 0.4)
        z = 1.0 + 0.06 * lt
        vw, vh = mbig.width / (MZ * z), mbig.height / (MZ * z)
        x0, y0 = (mbig.width - vw) / 2, (mbig.height - vh) / 2
        fr = mbig.crop((int(x0), int(y0), int(x0 + vw), int(y0 + vh))).resize((W, H), Image.BICUBIC).convert("RGBA")
        sx, sy = W / vw, H / vh
        pts = [((px - x0) * sx, (py - y0) * sy) for px, py in ptsbig]
        prog = _ease((t - a - 0.4) / max(1.5, (b - a) - 1.2))
        fr.alpha_composite(gradient(W, 640 if (variant == "v3" and points) else 420, 200, 0), (0, 0))
        fr.alpha_composite(gradient(W, 560, 0, 210), (0, H - 560))
        if prog > 0:
            route(fr, pts, width=14, progress=prog)
        marker(fr, pts[0], m["start"], B(40), W)
        if prog >= 0.999:
            marker(fr, pts[-1], m["end"], B(40), W)
        badge(fr)
        stext(fr, (64, 230), m["name"], fit_font(m["name"], 800, 72, W - 200))
        stext(fr, (64, 1340), f"{m['km'] * prog:4.1f} km", B(110))
        stext(fr, (70, 1480), f"{m['start']} → {m['end']}", fit_font(f"{m['start']} → {m['end']}", 500, 42, W - 200, 28))
        stext(fr, (W - 40, SAFE_BOTTOM), MAP_CREDIT, M(22), anchor="rs")
        # v3: 道の魅力を 1〜2 点、名前の下に大きな文字で左からスライドインさせる（2026-12-26 Omi 氏の指摘：枠の中では目立たない）
        if variant == "v3" and points:
            for k, pt in enumerate(points[:2]):
                al = _ease((t - a - 0.5 - 0.6 * k) / 0.5)
                if al <= 0:
                    continue
                chip = Image.new("RGBA", (W, H), (0, 0, 0, 0))
                y, x = 340 + k * 128, 64 - int(140 * (1 - al))
                f = fit_font(pt, 800, 100, W - 200, 60)
                ImageDraw.Draw(chip).rounded_rectangle((x, y + 8, x + 14, y + 104), radius=7, fill=ORANGE + (255,))
                stext(chip, (x + 36, y), pt, f, fill=(255, 214, 140) if k == 0 else WHITE, blur=8, alpha=210)
                fr.alpha_composite(_fade(chip, al))
        return fr

    def sc_spots(t, a, b):
        n = max(1, len(spots))
        seg = (b - a) / n
        i = min(n - 1, int((t - a) / seg))
        lt = ((t - a) - i * seg) / (seg + 0.4)
        p, im = spots[i]
        fr = _kb(im, lt, W, H, 1.04, 1.12, 0.45, 0.55).convert("RGBA")
        fr.alpha_composite(gradient(W, 700, 0, 200), (0, H - 700))
        pill(fr, (64, 1300), f"立ち寄りスポット {i + 1}/{n}", M(34))
        stext(fr, (60, 1380), p["name"], fit_font(p["name"], 800, 104, W - 200))
        badge(fr)
        stext(fr, (W - 40, SAFE_BOTTOM), credit_line([p]).replace("　" + MAP_CREDIT, ""), M(22), anchor="rs")
        if i < n - 1 and (t - a) - i * seg > seg - 0.4:
            nxt = _kb(spots[i + 1][1], 0, W, H, 1.04, 1.12, 0.45, 0.55).convert("RGBA")
            fr = Image.blend(fr, nxt, _ease(((t - a) - i * seg - (seg - 0.4)) / 0.4))
        return fr

    def sc_end(t, a, b):
        fr = bg_end.copy()
        fr.alpha_composite(_fade(L_end, _ease((t - a - 0.1) / 0.5)))
        return fr

    # 版ごとの構成。写真が無い道は、地図の場面を長くする
    if variant == "v3":
        # 名前とルート（魅力を重ねる）約 3.6 秒 → スポット 1 件 2 秒 → まとめ 2.6 秒
        plan = [(sc_map, 3.6 if spots else 5.0)] + ([(sc_spots, 2.0 * len(spots))] if spots else []) + [(sc_end, 2.6)]
    elif variant == "v2" or hero is None:
        plan = [(sc_map, 4.8)] + ([(sc_spots, 1.4 * len(spots))] if spots else []) + [(sc_end, 3.2)]
    else:
        plan = [(sc_hero, 3.0), (sc_map, 4.6)] + ([(sc_spots, 1.4 * len(spots))] if spots else []) + [(sc_end, 3.2)]
    scenes, t0 = [], 0.0
    for fn, d in plan:
        scenes.append((t0, t0 + d, fn))
        t0 += d
    DUR = t0

    tmp = out + ".tmp.mp4"
    ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
                           "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", "20",
                           "-pix_fmt", "yuv420p", tmp], stdin=subprocess.PIPE)
    XF = 0.4
    for k in range(int(DUR * FPS)):
        t = k / FPS
        ci = next(i for i, (a, b, _) in enumerate(scenes) if a <= t < b or i == len(scenes) - 1)
        a, b, fn = scenes[ci]
        fr = fn(t, a, b)
        if ci > 0 and t < a + XF:
            pa, pb, pfn = scenes[ci - 1]
            fr = Image.blend(pfn(t, pa, pb), fr, _ease((t - a) / XF))
        ff.stdin.write(fr.convert("RGB").tobytes())
    ff.stdin.close()
    ff.wait()
    bgm = bgm or os.environ.get("ZEKKEI_BGM", "") or os.path.join(CACHE, "bgm", "default.m4a")
    if bgm and os.path.exists(bgm):
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", tmp, "-i", bgm, "-filter_complex",
                        f"[1:a]atrim=0:{DUR},afade=t=in:st=0:d=0.3,afade=t=out:st={DUR - 1.5}:d=1.5,volume=0.8[a]",
                        "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-shortest",
                        "-movflags", "+faststart", out], check=True)
        os.remove(tmp)
    else:
        os.replace(tmp, out)
    return variant
