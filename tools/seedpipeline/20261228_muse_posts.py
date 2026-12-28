#!/usr/bin/env python3
"""14日間の投稿実験（Muse 案、20:00 の主投稿）のクリエイティブを作る。

  python3 20261228_muse_posts.py 1229     12/29 のカルーセル（Instagram）と Threads 用の 1 枚画像

方針（制作・入稿指示書 v0.1）:
- 1 枚目は地図ではなく実景と結論の一文。写真は Wikimedia Commons の写真だけ（撮影者と許諾を表示）
- カルーセルは 4:5。Threads は同じ画像を並べず、1 枚画像＋本文
- 出力は out/muse/<日付>/ 。入稿は依頼者の確認のあと
"""
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from PIL import Image, ImageDraw, ImageFilter  # noqa: E402

from seedpipeline import creative as C  # noqa: E402

W, H = 1080, 1350
OUT = os.path.join(HERE, "out", "muse")
CREAM = (255, 214, 140)


def road_photo(db, rid, prefer=None):
    d = C.gather(db, rid)
    for p in d["photos"]:
        if prefer and p["name"] != prefer:
            continue
        im = C.photo_hi(p["url"])
        if C.usable(im, W, H):
            return d["road"], p, im
    raise SystemExit(f"{rid}: 使える写真がありません")


def chips(base, xy, items, f):
    x, y = xy
    for txt, hot in items:
        w, h = C.pill(base, (x, y), txt, f, hot=hot)
        x += w + 16


def credit(base, p, y=None):
    C.stext(base, (W - 36, y or H - 36), "写真: " + C._short_credit(p["credit"]) + " / Wikimedia Commons", C.M(22),
            anchor="rs", blur=4, alpha=200)


def cover(im, p, lines, sub, out):
    fr = C.cover(im, W, H).convert("RGBA")
    fr.alpha_composite(C.gradient(W, 800, 0, 230), (0, H - 800))
    fr.alpha_composite(C.gradient(W, 260, 150, 0), (0, 0))
    C.badge(fr, (48, 48))
    y = H - 520
    for i, ln in enumerate(lines):
        f = C.fit_font(ln, 900, 104, W - 130, 60)
        C.stext(fr, (60, y), ln, f, blur=9, alpha=220)
        y += int(f.size * 1.25)
    d = ImageDraw.Draw(fr)
    d.rounded_rectangle((60, y + 18, 74, y + 70), radius=7, fill=C.ORANGE + (255,))
    C.stext(fr, (92, y + 14), sub, C.fit_font(sub, 700, 44, W - 160, 30), fill=CREAM)
    C.stext(fr, (W - 48, 70), "スワイプ →", C.B(36), anchor="rm", blur=5, alpha=200)
    credit(fr, p)
    fr.convert("RGB").save(out, quality=92)


def road_slide(i, n, r, p, im, feature, out, title=None):
    fr = C.cover(im, W, H, fy=0.45).convert("RGBA")
    fr.alpha_composite(C.gradient(W, 760, 0, 235), (0, H - 760))
    C.badge(fr, (48, 48))
    C.pill(fr, (60, H - 600), f"{i}/{n}", C.B(40), hot=True)
    name = title or C.display_name(r["name"])
    C.stext(fr, (60, H - 520), name, C.fit_font(name, 900, 96, W - 120, 52), blur=8, alpha=220)
    sec = f"{r['prefecture']}｜{r['start_label']} 〜 {r['end_label']}"
    C.stext(fr, (64, H - 390), sec, C.fit_font(sec, 500, 38, W - 130, 26))
    chips(fr, (60, H - 320), [(f"絶景度 {r['scenery_hint']:.1f}", True), (f"ワインディング {r['winding_hint']:.1f}", False),
                              (f"{(r['length_m'] or 0) / 1000:.1f}km", False)], C.B(36))
    C.stext(fr, (64, H - 200), feature, C.fit_font(feature, 700, 42, W - 130, 28), fill=CREAM)
    credit(fr, p)
    fr.convert("RGB").save(out, quality=92)


def cta_slide(bg_im, head, names, note, out):
    bg = C.cover(bg_im, W, H).filter(ImageFilter.GaussianBlur(28))
    fr = Image.blend(bg, Image.new("RGB", (W, H), C.NAVY), 0.62).convert("RGBA")
    y = 150
    for ln in head:
        f = C.fit_font(ln, 900, 96, W - 120, 56)
        C.stext(fr, (60, y), ln, f, blur=8, alpha=200)
        y += int(f.size * 1.3)
    y += 30
    d = ImageDraw.Draw(fr)
    for k, nm in enumerate(names, 1):
        d.text((70, y), f"{k}", font=C.B(40), fill=C.ORANGE)
        d.text((120, y), nm, font=C.M(40), fill=C.WHITE)
        y += 62
    d.text((60, y + 30), note, font=C.M(30), fill=(200, 210, 225))
    fr.alpha_composite(C.brand_panel(W - 120, 230, radius=32), (60, H - 300))
    fr.convert("RGB").save(out, quality=92)


def threads_image(items, title, sub, out):
    """Threads 用の 1 枚（カルーセルと別の見せ方: 5 本の写真を並べた一覧）"""
    fr = Image.new("RGBA", (W, H), C.NAVY + (255,))
    C.badge(fr, (48, 48))
    C.stext(fr, (60, 150), title, C.fit_font(title, 900, 84, W - 120, 50))
    C.stext(fr, (64, 265), sub, C.fit_font(sub, 500, 38, W - 130, 26), fill=CREAM)
    th, top = 172, 340
    for k, (r, p, im, short) in enumerate(items):
        y = top + k * (th + 18)
        tile = C.cover(im, 300, th)
        mask = Image.new("L", (300, th), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, 299, th - 1), radius=22, fill=255)
        fr.paste(tile, (60, y), mask)
        d = ImageDraw.Draw(fr)
        nm = C.display_name(r["name"])
        d.text((390, y + 18), nm, font=C.fit_font(nm, 800, 46, W - 450, 30), fill=C.WHITE)
        d.text((390, y + 82), f"{short}｜{(r['length_m'] or 0) / 1000:.1f}km", font=C.M(32), fill=(200, 210, 225))
        d.text((390, y + 124), f"絶景度 {r['scenery_hint']:.1f}", font=C.B(30), fill=C.ORANGE)
    d = ImageDraw.Draw(fr)
    d.text((60, H - 56), "写真: Wikimedia Commons（撮影者・許諾は本文に記載）", font=C.M(22), fill=(160, 170, 190))
    fr.convert("RGB").save(out, quality=92)


def make_1229(db):
    out = os.path.join(OUT, "20261229")
    os.makedirs(out, exist_ok=True)
    picks = [  # 道の ID、写真のスポット、一言（事実は道の要約・注意から）、県の短い表記
        (217, "道の駅 ちくら潮風王国", "房総半島の南端を、海沿いに走る", "千葉"),
        (63, None, "エメラルドグリーンの海をまたぐ約1.8kmの橋", "山口"),
        (637, None, "瀬戸内の島々を橋でつなぐ30km", "広島"),
        (1284, "穴の口岩展望所", "天草下島の西海岸を、海沿いに71km", "熊本"),
        (68, None, "九州本土の最南端、佐多岬へ", "鹿児島"),
    ]
    items = [road_photo(db, rid, pref) + (feat, short) for rid, pref, feat, short in picks]
    r0, p0, im0 = items[1][:3]   # 表紙は角島大橋
    cover(im0, p0, ["冬でも走りやすい道、", "5本だけ選びました"], "海沿いの道から｜全国3,000本以上の中から",
          os.path.join(out, "20261229_ig_01_cover.jpg"))
    for k, (r, p, im, feat, short) in enumerate(items, 1):
        road_slide(k, len(items), r, p, im, feat, os.path.join(out, f"20261229_ig_{k + 1:02d}_{r['id']}.jpg"))
    cta_slide(items[0][2], ["保存して、", "春まで待てない日の候補に"],
              [f"{C.display_name(r['name'])}（{short}）" for r, p, im, feat, short in items],
              "路面や規制は、出発前に最新の情報をご確認ください",
              os.path.join(out, "20261229_ig_07_save.jpg"))
    threads_image([(r, p, im, short) for r, p, im, feat, short in items], "冬でも走りやすい道 5本",
                  "海沿いの道から選びました｜絶景道", os.path.join(out, "20261229_threads.jpg"))
    credits = [f"{C.display_name(r['name'])}: {C._short_credit(p['credit'])}" for r, p, im, feat, short in items]
    with open(os.path.join(out, "20261229_credits.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(credits) + "\n")
    print("\n".join(sorted(os.listdir(out))))


def main():
    db = sqlite3.connect(os.path.join(HERE, "out", "seedpipeline.sqlite"))
    {"1229": make_1229}[sys.argv[1]](db)


if __name__ == "__main__":
    main()
