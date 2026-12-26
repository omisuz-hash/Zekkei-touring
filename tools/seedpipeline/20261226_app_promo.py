#!/usr/bin/env python3
"""アプリ紹介の Reels（9:16）を作る。冒頭に「映えるスポット」の写真を置き、アプリの画面録画につなぐ。

構成: 映えるスポット（「〇〇へのツーリング／行く前にルートと立ち寄りスポットをチェック」）
      → 地図（走って気持ちのいい道だけ）→ 道の詳細 → スコア → Googleマップへ → 走り出す → 締め

  python3 20261226_app_promo.py --list            用意しているスポットの一覧
  python3 20261226_app_promo.py --key kirigamine  1 本だけ作る
  python3 20261226_app_promo.py                   全部作る

画面録画は ~/Downloads の 2026-12-09 の録画（ビーナスラインの操作）を使う。
"""
import argparse
import os
import sqlite3
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from PIL import Image, ImageDraw, ImageFilter  # noqa: E402

from seedpipeline import creative as C  # noqa: E402

W, H, FPS = 1080, 1920, 30
SAFE_BOTTOM = H - 330
REC = os.path.expanduser("~/Downloads/ScreenRecording_12-09-2026 09-34-32_1.MP4")
OUT = os.path.join(HERE, "out", "promo")

# 冒頭のスポット: キー、DB のスポット名、見出し（〇〇へのツーリング）、場所の小見出し
HOOKS = [
    ("kirigamine", "霧ヶ峰富士見台", "ビーナスライン", "長野県・霧ヶ峰"),
    ("senmaida", "白米千枚田", "白米千枚田", "石川県・輪島"),
    ("aso", "扇谷展望所跡", "阿蘇ミルクロード", "熊本県・阿蘇"),
    ("kawaguchiko", "もみじトンネル", "河口湖", "山梨県・湖北ビューライン"),
    ("washuzan", "鷲羽山展望台", "鷲羽山", "岡山県・瀬戸大橋の眺め"),
]

# 画面録画の場面: 録画の開始秒、長さ、見出し、小見出し
SCREENS = [
    (2.0, 3.5, "走って気持ちのいい道だけ", "全国3,000本以上"),
    (8.0, 3.3, "評価も、スポットも、動画も", "行く前に、ぜんぶ分かる"),
    (11.3, 2.5, "動画から推定したスコア", "絶景度・走りやすさ・ワインディング"),
    (14.8, 2.8, "ルートはGoogleマップへ", "走り始める地点も選べる"),
    (21.0, 4.0, "そのまま走り出せる", "Googleマップのナビで、すぐ出発"),
]
HOOK_DUR, END_DUR, XF = 3.4, 3.2, 0.35


class Clip:
    """録画の一部を、1080×1920 に切り出したフレームとして順に読む"""

    def __init__(self, start, dur):
        vf = f"fps={FPS},scale={W}:-2,crop={W}:{H}:0:120"
        self.p = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-ss", str(start), "-t", str(dur + XF + 0.2),
                                   "-i", REC, "-vf", vf, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.i, self.last = -1, None

    def get(self, k):
        while self.i < k:
            buf = self.p.stdout.read(W * H * 3)
            if len(buf) < W * H * 3:
                break
            self.last = Image.frombytes("RGB", (W, H), buf)
            self.i += 1
        return self.last


def slide(t, delay=0.0, dur=0.45):
    return C._ease((t - delay) / dur)


def headline(fr, t, lines, y, size, color=C.WHITE, delay=0.0, bar=True, step=0.18):
    """大きな太字を、左からスライドインさせる（行ごとに少し遅らせる）"""
    for i, (txt, col) in enumerate(lines):
        a = slide(t, delay + i * step)
        if a <= 0:
            continue
        lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        f = C.fit_font(txt, 900, size, W - 170, 48)
        x = 64 - int(160 * (1 - a))
        yy = y + i * int(size * 1.22)
        if bar and i == 0:
            ImageDraw.Draw(lay).rounded_rectangle((x, yy + 10, x + 16, yy + int(size * 1.05)), radius=8,
                                                  fill=C.ORANGE + (255,))
        C.stext(lay, (x + (40 if bar else 0), yy), txt, f, fill=col or color, blur=9, alpha=220)
        fr.alpha_composite(C._fade(lay, a))


def hook_scene(img, place, label, credit):
    def fn(t, a, b):
        lt = t - a
        fr = C._kb(img, lt / (b - a + 0.5), W, H, 1.0, 1.10, 0.45, 0.55).convert("RGBA")
        fr.alpha_composite(C.gradient(W, 1100, 0, 225), (0, H - 1100))
        fr.alpha_composite(C.gradient(W, 300, 150, 0), (0, 0))
        C.badge(fr)
        if slide(lt, 0.1) > 0:
            chip = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            C.pill(chip, (64, 880), place, C.B(40), hot=True)
            fr.alpha_composite(C._fade(chip, slide(lt, 0.1)))
        name = f"{label}への"
        size = C.fit_font(name, 900, 132, W - 170, 48).size   # 2 行を同じ大きさにそろえる
        headline(fr, lt, [(name, None), ("ツーリング", None)], 980, size, delay=0.25, bar=False)
        headline(fr, lt, [("行く前に、", (255, 214, 140)), ("ルートと立ち寄りスポットをチェック", (255, 214, 140))],
                 1310, 64, delay=1.0, bar=False, step=0.15)
        C.stext(fr, (W - 40, SAFE_BOTTOM), "写真: " + C._short_credit(credit) + " / Wikimedia Commons", C.M(24),
                anchor="rs")
        return fr
    return fn


def screen_scene(clip, main, sub):
    def fn(t, a, b):
        k = int((t - a) * FPS)
        fr = clip.get(k).convert("RGBA")
        top = Image.new("RGBA", (W, 900), (8, 14, 24, 0))
        top.putalpha(C.gradient(W, 900, 248, 0).getchannel("A"))
        fr.alpha_composite(top, (0, 0))
        C.badge(fr)
        lt = t - a
        big = "3,000" in sub
        headline(fr, lt, [(main, None)], 250, 104, delay=0.1)
        headline(fr, lt, [(sub, (255, 190, 120) if big else (225, 232, 242))], 395, 92 if big else 56,
                 delay=0.45, bar=False)
        return fr
    return fn


def end_scene(img):
    bg = C.cover(img, W, H).filter(ImageFilter.GaussianBlur(26))
    bg = Image.blend(bg, Image.new("RGB", (W, H), C.NAVY), 0.6).convert("RGBA")
    ic = C.icon(280)

    def fn(t, a, b):
        lt = t - a
        fr = bg.copy()
        al = slide(lt, 0.0, 0.5)
        lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        lay.alpha_composite(ic, ((W - 280) // 2, 380))
        d = ImageDraw.Draw(lay)
        C.stext(lay, (W // 2, 760), "絶景道", C.B(150), anchor="mt")
        d.text((W // 2, 950), "ZEKKEI-DO", font=C.B(40), fill=(150, 190, 240), anchor="mt")
        for i, ln in enumerate(("走って気持ちのいい道を、", "ライダー同士で共有する道の口コミ地図")):
            C.stext(lay, (W // 2, 1050 + i * 66), ln, C.M(46), anchor="mt")
        d.rounded_rectangle((W // 2 - 330, 1250, W // 2 + 330, 1360), radius=55, fill=C.WHITE)
        d.text((W // 2, 1305), "App Store で「絶景道」", font=C.B(48), fill=C.NAVY, anchor="mm")
        d.text((W // 2, 1410), "iPhone・無料 ／ 全国3,000本以上", font=C.M(40), fill=(225, 232, 242), anchor="mt")
        fr.alpha_composite(C._fade(lay, al))
        return fr
    return fn


def build(key, spot, label, place, db):
    r = db.execute("select photo_url, photo_credit from spots where name = ? and photo_source = 'commons' limit 1",
                   (spot,)).fetchone()
    img = C.photo_hi(r[0])
    if not C.usable(img, W, H):
        raise SystemExit(f"{spot}: 写真が粗いため使えません")
    scenes, t0 = [], 0.0
    scenes.append((t0, t0 + HOOK_DUR, hook_scene(img, place, label, r[1] or ""))); t0 += HOOK_DUR
    for start, dur, main, sub in SCREENS:
        scenes.append((t0, t0 + dur, screen_scene(Clip(start, dur), main, sub))); t0 += dur
    scenes.append((t0, t0 + END_DUR, end_scene(img))); t0 += END_DUR
    os.makedirs(OUT, exist_ok=True)
    out = os.path.join(OUT, f"20261226_zekkeido_v7_{key}_9x16.mp4")
    tmp = out + ".tmp.mp4"
    ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
                           "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", "20",
                           "-pix_fmt", "yuv420p", tmp], stdin=subprocess.PIPE)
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
                    "-movflags", "+faststart", out], check=True)
    os.remove(tmp)
    print(f"{key}: {out}（{t0:.1f} 秒）")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--key")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()
    if args.list:
        for h in HOOKS:
            print(*h)
        return
    db = sqlite3.connect(os.path.join(HERE, "out", "seedpipeline.sqlite"))
    for key, spot, label, place in HOOKS:
        if args.key and key != args.key:
            continue
        build(key, spot, label, place, db)


if __name__ == "__main__":
    main()
