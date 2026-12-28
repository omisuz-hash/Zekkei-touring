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
import subprocess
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
    if prefer:   # 道の近くの別のスポットの写真（例: ターンパイク箱根に芦ノ湖）
        p, im = spot_photo(db, prefer)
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


# ---------------------------------------------------------------- 14 日分（20261228_muse_plan.py）

def spot_photo(db, name, w=W, h=H):
    """スポット名から、使える写真（Commons・審査 4 点以上）を探す。道を問わない"""
    for u, cr in db.execute("select s.photo_url, s.photo_credit from spots s join photo_reviews pr on pr.photo_url = s.photo_url "
                            "where s.name = ? and s.photo_source = 'commons' and pr.score >= 4 order by pr.score desc", (name,)):
        im = C.photo_hi(u)
        if C.usable(im, w, h):
            return {"name": name, "url": u, "credit": cr or ""}, im
    raise SystemExit(f"{name}: 使える写真がありません")


def short_pref(p):
    return (p or "").replace("県", "").replace("府", "").replace("東京都", "東京")


def make_carousel(db, date, spec):
    out = os.path.join(OUT, date)
    os.makedirs(out, exist_ok=True)
    items = [road_photo(db, rid, pref) + (feat, short) for rid, pref, feat, short in spec["roads"]]
    r0, p0, im0 = items[spec.get("cover_index", 1) - 1][:3]
    cover(im0, p0, spec["cover"], spec["cover_sub"], os.path.join(out, f"{date}_ig_01_cover.jpg"))
    for k, (r, p, im, feat, short) in enumerate(items, 1):
        road_slide(k, len(items), r, p, im, feat, os.path.join(out, f"{date}_ig_{k + 1:02d}_{r['id']}.jpg"))
    cta_slide(items[0][2], spec["save"], [f"{C.display_name(r['name'])}（{short}）" for r, p, im, feat, short in items],
              spec["note"], os.path.join(out, f"{date}_ig_{len(items) + 2:02d}_save.jpg"))
    threads_image([(r, p, im, short) for r, p, im, feat, short in items], spec["th_title"], spec["th_sub"],
                  os.path.join(out, f"{date}_threads.jpg"))
    credits = "、".join(dict.fromkeys(C._short_credit(p["credit"]) for r, p, im, feat, short in items))
    return [r for r, *_ in items], credits


RW, RH, FPS = 1080, 1920, 30
SAFE = RH - 330


def make_reel(db, date, spec):
    """Muse 案のリール（約 16 秒）: 実景＋結論 → 道名・区間・距離 → 地図 → 評価と注意 → 質問"""
    out = os.path.join(OUT, date)
    os.makedirs(out, exist_ok=True)
    d = C.gather(db, spec["road"])
    r = d["road"]
    p1, im1 = spot_photo(db, spec["hook"], RW, RH)
    p2, im2 = spot_photo(db, spec["second"], RW, RH) if spec.get("second") else (p1, im1)
    name = C.display_name(r["name"])
    km = (r["length_m"] or 0) / 1000
    S = lambda t, dl=0.0, du=0.45: C._ease((t - dl) / du)

    def lines(fr, t, ls, y, size, col=C.WHITE, dl=0.2, step=0.2, x0=64, mn=48):
        # 複数行は同じ大きさにそろえる（一番長い行が幅に収まる大きさ）
        size = min(C.fit_font(ln, 900, size, RW - 150, mn).size for ln in ls)
        f = C.font(900, size)
        for i, ln in enumerate(ls):
            a = S(t, dl + i * step)
            if a <= 0:
                continue
            lay = Image.new("RGBA", (RW, RH), (0, 0, 0, 0))
            C.stext(lay, (x0 - int(150 * (1 - a)), y + i * int(size * 1.24)), ln, f, fill=col, blur=9, alpha=225)
            fr.alpha_composite(C._fade(lay, a))

    def pc(fr, p):
        C.stext(fr, (RW - 36, SAFE), "写真: " + C._short_credit(p["credit"]) + " / Wikimedia Commons", C.M(22),
                anchor="rs", blur=4, alpha=200)

    def sc_hook(t, a, b):
        lt = t - a
        fr = C._kb(im1, lt / (b - a + 0.5), RW, RH, 1.0, 1.10, 0.45, 0.55).convert("RGBA")
        fr.alpha_composite(C.gradient(RW, 1100, 0, 225), (0, RH - 1100))
        C.badge(fr)
        lines(fr, lt, spec["telop"], 1000, 116, dl=0.05, step=0.18)
        pc(fr, p1)
        return fr

    def sc_name(t, a, b):
        lt = t - a
        fr = C._kb(im2, lt / (b - a + 0.5), RW, RH, 1.06, 1.12, 0.55, 0.45).convert("RGBA")
        fr.alpha_composite(C.gradient(RW, 1000, 0, 230), (0, RH - 1000))
        C.badge(fr)
        if S(lt, 0.05) > 0:
            chip = Image.new("RGBA", (RW, RH), (0, 0, 0, 0))
            C.pill(chip, (64, 960), r["prefecture"] or "", C.B(40), hot=True)
            fr.alpha_composite(C._fade(chip, S(lt, 0.05)))
        lines(fr, lt, [name], 1040, 104, dl=0.15)
        sec = f"{r['start_label']} 〜 {r['end_label']}"
        lines(fr, lt, [sec], 1200, 50, col=CREAM, dl=0.45, mn=26)
        lines(fr, lt, [f"{km:.1f} km"], 1290, 96, dl=0.7)
        pc(fr, p2)
        return fr

    MZ = 1.08
    mbig, proj = C.render_map(d["coords"], int(RW * MZ), int(RH * MZ), pad=0.12, fit=(0.92, 0.5), center=(0.5, 0.46))
    ptsbig = [proj(*c) for c in d["coords"]]

    def sc_map(t, a, b):
        lt = (t - a) / (b - a + 0.4)
        z = 1.0 + 0.06 * lt
        vw, vh = mbig.width / (MZ * z), mbig.height / (MZ * z)
        x0, y0 = (mbig.width - vw) / 2, (mbig.height - vh) / 2
        fr = mbig.crop((int(x0), int(y0), int(x0 + vw), int(y0 + vh))).resize((RW, RH), Image.BICUBIC).convert("RGBA")
        sx, sy = RW / vw, RH / vh
        pts = [((px - x0) * sx, (py - y0) * sy) for px, py in ptsbig]
        prog = C._ease((t - a - 0.3) / max(1.5, (b - a) - 1.0))
        fr.alpha_composite(C.gradient(RW, 420, 200, 0), (0, 0))
        fr.alpha_composite(C.gradient(RW, 560, 0, 210), (0, RH - 560))
        if prog > 0:
            C.route(fr, pts, width=14, progress=prog)
        C.marker(fr, pts[0], r["start_label"], C.B(40), RW)
        if prog >= 0.999:
            C.marker(fr, pts[-1], r["end_label"], C.B(40), RW)
        C.badge(fr)
        C.stext(fr, (64, 230), name, C.fit_font(name, 800, 72, RW - 200))
        C.stext(fr, (64, 1340), f"{km * prog:4.1f} km", C.B(110))
        C.stext(fr, (RW - 40, SAFE), C.MAP_CREDIT, C.M(22), anchor="rs")
        return fr

    bg = Image.blend(C.cover(im1, RW, RH).filter(ImageFilter.GaussianBlur(26)), Image.new("RGB", (RW, RH), C.NAVY), 0.6).convert("RGBA")

    def sc_score(t, a, b):
        lt = t - a
        fr = bg.copy()
        C.badge(fr)
        lines(fr, lt, [name], 300, 84, dl=0.0)
        y = 520
        for k, (lab, val, hot) in enumerate((("絶景度", f"{r['scenery_hint']:.1f}", True), ("ワインディング", f"{r['winding_hint']:.1f}", False))):
            al = S(lt, 0.2 + 0.2 * k)
            if al <= 0:
                continue
            lay = Image.new("RGBA", (RW, RH), (0, 0, 0, 0))
            dd = ImageDraw.Draw(lay)
            xo = -int(150 * (1 - al))
            dd.rounded_rectangle((64 + xo, y, RW - 64 + xo, y + 170), radius=32, fill=(C.ORANGE + (245,)) if hot else (255, 255, 255, 40))
            dd.text((110 + xo, y + 85), lab, font=C.M(52), fill=C.WHITE, anchor="lm")
            dd.text((RW - 110 + xo, y + 85), val, font=C.B(96), fill=C.WHITE, anchor="rm")
            fr.alpha_composite(C._fade(lay, al))
            y += 200
        note = spec.get("caution")
        if note:
            lines(fr, lt, ["注意: " + note], 980, 52, col=CREAM, dl=0.7, mn=30)
        return fr

    def sc_q(t, a, b):
        lt = t - a
        fr = bg.copy()
        lines(fr, lt, spec["question"], 560, 112, dl=0.05, step=0.2)
        if S(lt, 0.5) > 0:
            lay = Image.new("RGBA", (RW, RH), (0, 0, 0, 0))
            lay.alpha_composite(C.brand_panel(RW - 128, 230, radius=36), (64, 1150))
            fr.alpha_composite(C._fade(lay, S(lt, 0.5)))
        return fr

    plan = [(sc_hook, 2.6), (sc_name, 3.4), (sc_map, 5.2), (sc_score, 3.0), (sc_q, 2.6)]
    scenes, t0 = [], 0.0
    for fn, du in plan:
        scenes.append((t0, t0 + du, fn))
        t0 += du
    path = os.path.join(out, f"{date}_reel.mp4")
    tmp = path + ".tmp.mp4"
    ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{RW}x{RH}",
                           "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", "20",
                           "-pix_fmt", "yuv420p", tmp], stdin=subprocess.PIPE)
    XF = 0.35
    for k in range(int(t0 * FPS)):
        t = k / FPS
        ci = next(i for i, (a, b, _) in enumerate(scenes) if a <= t < b or i == len(scenes) - 1)
        a, b, fn = scenes[ci]
        fr = fn(t, a, b)
        if ci > 0 and t < a + XF:
            pa, pb, pfn = scenes[ci - 1]
            fr = Image.blend(pfn(t, pa, pb), fr, C._ease((t - a) / XF))
        ff.stdin.write(fr.convert("RGB").tobytes())
    ff.stdin.close()
    ff.wait()
    bgm = os.path.join(C.CACHE, "bgm", "default.m4a")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", tmp, "-i", bgm, "-filter_complex",
                    f"[1:a]atrim=0:{t0},afade=t=in:st=0:d=0.3,afade=t=out:st={t0 - 1.5}:d=1.5,volume=0.8[a]",
                    "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-shortest",
                    "-movflags", "+faststart", path], check=True)
    os.remove(tmp)
    credits = "、".join(dict.fromkeys(C._short_credit(p["credit"]) for p in (p1, p2)))
    return [r], credits


def build_all(db, only=None):
    import json
    from importlib import import_module
    plan = import_module("20261228_muse_plan").PLAN
    reserved = {}
    for date, spec in plan.items():
        day = f"{date[:4]}-{date[4:6]}-{date[6:]}"
        if spec.get("done"):
            continue
        if only and date != only:
            continue
        print(f"== {date} {spec['type']}")
        if spec["type"] == "carousel":
            roads, credits = make_carousel(db, date, spec)
        elif spec["type"] == "reel":
            roads, credits = make_reel(db, date, spec)
        else:
            roads, credits = [], ""
        prefs = sorted({short_pref(r["prefecture"]) for r in roads} | set(spec.get("prefs", [])))
        reserved[day] = {"roads": [r["id"] for r in roads], "prefs": prefs}
        out = os.path.join(OUT, date)
        os.makedirs(out, exist_ok=True)
        cr = f"\n\n写真: Wikimedia Commons（{credits}）" if credits else ""
        with open(os.path.join(out, f"{date}_本文.md"), "w", encoding="utf-8") as f:
            f.write(f"# {date} 20:00 Muse 案（狙い: {spec['aim']}）\n\n## Instagram\n\n{spec['ig']}{cr}\n\n## Threads\n\n{spec['th']}{cr}\n")
        print("  ", prefs, sorted(os.listdir(out)))
    rp = os.path.join(OUT, "reserved.json")
    old = json.load(open(rp, encoding="utf-8")) if os.path.exists(rp) else {}
    old.update(reserved)
    old.setdefault("2026-12-29", {"roads": [217, 63, 637, 1284, 68], "prefs": ["千葉", "山口", "広島", "熊本", "鹿児島"]})
    json.dump(old, open(rp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def main():
    db = sqlite3.connect(os.path.join(HERE, "out", "seedpipeline.sqlite"))
    if sys.argv[1] == "1229":
        make_1229(db)
    else:   # all または日付（例 20261230）
        build_all(db, None if sys.argv[1] == "all" else sys.argv[1])


if __name__ == "__main__":
    main()
