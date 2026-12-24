#!/usr/bin/env python3
"""紹介投稿の反響を、媒体・形式（文字のみ／画像 A・B／Reels の版）ごとにまとめる週次レポート。

  python3 20261223_weekly_report.py              直近 7 日分を作り、Google Drive のレポートの先頭に追記する
  python3 20261223_weekly_report.py --days 14
  python3 20261223_weekly_report.py --print      追記せず、画面に出すだけ

数字は PostEverywhere が各 SNS から取り込んだもの（取り込みは数時間おき）。
X は投稿ごとの数字が PostEverywhere 経由では取れないため、アカウント全体の数字だけを載せる。
キー: PE_API_KEY（~/.zekkei_pe）
"""
import argparse
import importlib.util
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from seedpipeline import social  # noqa: E402

JST = timezone(timedelta(hours=9))
ACCOUNTS = {12667: "X", 12824: "Threads", 12821: "Instagram"}
DRIVE = os.path.expanduser("~/Library/CloudStorage/GoogleDrive-suzukiomi@gmail.com/マイドライブ/VaultHome/"
                           "01 Projects/AppDevelopment/Zekkeido")
REPORT_NAME = "20261223_絶景道_SNS反響レポート.md"
METRICS = ("views", "likes", "saves", "shares", "comments")
LABEL = {"views": "表示", "likes": "いいね", "saves": "保存", "shares": "シェア", "comments": "コメント"}


def fetch_posts(key):
    out, offset = [], 0
    while True:
        d = social.pe_get(key, "/posts", {"status": "published", "limit": 100, "offset": offset}).get("data") or {}
        items = d.get("posts", [])
        out += items
        if not (d.get("pagination") or {}).get("has_more") or not items:
            return out
        offset += len(items)


def creative_lookup(db):
    """投稿 ID → 形式の詳細（画像の A/B、Reels の版）"""
    look = {}
    try:
        for pid, ig, layout, variant in db.execute(
                "select pe_post_id, ig_post_id, layout, reel_variant from social_drafts"):
            if pid and layout:
                look[pid] = f"画像 {layout}"
            if ig and variant:
                look[ig] = f"Reels {variant}"
    except sqlite3.Error:
        pass
    state_path = os.path.join(HERE, "out", "daily", "media", "20261220_backfill.json")
    plan_path = os.path.join(HERE, "20261220_attach_media.py")
    if os.path.exists(state_path) and os.path.exists(plan_path):
        state = json.load(open(state_path, encoding="utf-8"))
        spec = importlib.util.spec_from_file_location("attach", plan_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        from seedpipeline import creative
        for name, x_id, th_id, both_id, _ in mod.PLAN:
            row = db.execute("select id from roads where name = ? order by mentions desc limit 1", (name,)).fetchone()
            if not row:
                continue
            st = state.get(str(row[0]), {})
            if st.get("ig") and st.get("variant"):
                look[st["ig"]] = f"Reels {st['variant']}"
            try:
                layout = st.get("layout") or creative.layout_for(creative.gather(db, row[0])["photos"])
            except Exception:
                layout = "?"
            for pid in (x_id, th_id, both_id):
                if pid:
                    look[pid] = f"画像 {layout}"
    return look


def rows_from(posts, look):
    rows = []
    for p in posts:
        title = re.search(r"【(.+?)】", p.get("content") or "")
        if not title:   # 道の紹介以外（告知など）
            kind_name = "告知・その他"
        else:
            kind_name = title.group(1)
        media = [m.get("type") for m in p.get("media") or []]
        for dst in p.get("destinations") or []:
            acc = dst.get("account_id")
            if acc not in ACCOUNTS or dst.get("status") != "done" or not dst.get("published_at"):
                continue
            fmt = look.get(p["id"])
            if not fmt:
                fmt = "Reels" if "video" in media and ACCOUNTS[acc] == "Instagram" else (
                    "動画" if "video" in media else ("画像" if "image" in media else "文字のみ"))
            mt = dst.get("metrics") or {}
            rows.append({"when": datetime.fromisoformat(dst["published_at"].replace("Z", "+00:00")).astimezone(JST),
                         "platform": ACCOUNTS[acc], "title": kind_name, "format": fmt,
                         **{k: mt.get(k) for k in METRICS}})
    return rows


def avg(vals):
    vals = [v for v in vals if v is not None]
    return (sum(vals) / len(vals), len(vals)) if vals else (None, 0)


def fmt_num(v, digits=0):
    return "—" if v is None else (f"{v:,.{digits}f}" if digits else f"{int(round(v)):,}")


def table_by(rows, keyf, title):
    groups = {}
    for r in rows:
        groups.setdefault(keyf(r), []).append(r)
    lines = [f"| {title} | 本数 | 表示（平均） | いいね（平均） | 保存（平均） | シェア（平均） |", "|---|---|---|---|---|---|"]
    for g in sorted(groups, key=lambda g: -(avg([r["views"] for r in groups[g]])[0] or -1)):
        rs = groups[g]
        a = {k: avg([r[k] for r in rs])[0] for k in METRICS}
        lines.append(f"| {g} | {len(rs)} | {fmt_num(a['views'])} | {fmt_num(a['likes'], 1)} | "
                     f"{fmt_num(a['saves'], 1)} | {fmt_num(a['shares'], 1)} |")
    return lines


def account_lines(key):
    lines = ["| 媒体 | フォロワー | 30 日の表示 | 30 日の反応 |", "|---|---|---|---|"]
    for acc, name in ACCOUNTS.items():
        try:
            d = social.pe_get(key, f"/accounts/{acc}/insights").get("data") or {}
        except Exception:
            lines.append(f"| {name} | — | — | — |")
            continue
        m = {x.get("key"): x.get("value") for x in d.get("metrics") or []}
        react = m.get("total_interactions")
        if react is None:
            react = sum(v or 0 for k, v in m.items() if k in ("likes", "replies", "reposts", "quotes")) or None
        lines.append(f"| {name} | {fmt_num(d.get('followers'))} | {fmt_num(m.get('views') or m.get('impressions'))} | {fmt_num(react)} |")
    return lines


def build(key, days):
    db = sqlite3.connect(os.path.join(HERE, "out", "seedpipeline.sqlite"), timeout=60)
    rows = rows_from(fetch_posts(key), creative_lookup(db))
    end = datetime.now(JST)
    start = end - timedelta(days=days)
    week = [r for r in rows if r["when"] >= start]
    road_rows = [r for r in rows if r["title"] != "告知・その他"]
    week_road = [r for r in week if r["title"] != "告知・その他"]

    L = [f"## 週次レポート（{start:%Y-%m-%d}〜{end:%Y-%m-%d}、{end:%m/%d %H:%M} 時点）", ""]
    L += ["### アカウント", ""] + account_lines(key) + [""]
    L += ["### 今週の紹介投稿（媒体別）", ""] + table_by(week_road, lambda r: r["platform"], "媒体") + [""]
    L += ["### 形式の比較（今週）", ""] + table_by(week_road, lambda r: f"{r['platform']}・{r['format']}", "媒体・形式") + [""]
    L += ["### 形式の比較（累計）", "",
          "公開からの日数が長い投稿ほど数字が積み上がる点に注意。"] + [""] + \
         table_by(road_rows, lambda r: f"{r['platform']}・{r['format']}", "媒体・形式") + [""]
    top = sorted([r for r in week_road if r["views"] is not None], key=lambda r: -r["views"])[:5]
    L += ["### 表示の多かった投稿（今週）", "", "| 公開 | 媒体 | 道 | 形式 | 表示 | いいね | 保存 |", "|---|---|---|---|---|---|---|"]
    for r in top:
        L.append(f"| {r['when']:%m/%d %H:%M} | {r['platform']} | {r['title']} | {r['format']} | {fmt_num(r['views'])} | "
                 f"{fmt_num(r['likes'])} | {fmt_num(r['saves'])} |")
    L += ["", f"今週の紹介投稿 {len(week_road)} 件（媒体ごとに 1 件と数える）。"
          "X は投稿ごとの数字が PostEverywhere 経由では取得できないため、表では「—」。", ""]
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--print", action="store_true", help="追記せず、画面に出すだけ")
    args = ap.parse_args()
    key = os.environ.get("PE_API_KEY", "").strip()
    if not key:
        sys.exit("PE_API_KEY がありません（source ~/.zekkei_pe）")
    section = build(key, args.days)
    print(section)
    if args.print:
        return
    folder = DRIVE if os.path.isdir(DRIVE) else os.path.join(HERE, "out", "reports")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, REPORT_NAME)
    head = "# 絶景道 SNS 反響レポート\n\n毎週金曜に自動で追記（新しい週が上）。作成: tools/seedpipeline/20261223_weekly_report.py\n\n"
    old = open(path, encoding="utf-8").read() if os.path.exists(path) else head
    # 以前の見出し（説明文が違っていても）を外し、週ごとの本文だけを残す
    body = old[old.find("## "):] if old.startswith("# 絶景道 SNS 反響レポート") and "## " in old else (
        "" if old.startswith("# 絶景道 SNS 反響レポート") else old)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(head + section + "\n---\n\n" + body)
    os.replace(tmp, path)
    print(f"\n追記しました → {path}")


if __name__ == "__main__":
    main()
