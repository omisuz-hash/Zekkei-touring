#!/usr/bin/env python3
"""最近 YouTube に上がった動画の中から、絶景度が高く、今の季節に走れる道を選ぶ。

  cd ~/Zekkei-touring/tools/seedpipeline
  python3 20261209_fresh_roads.py                      # 直近 60 日・絶景度 4.0 以上・冬季閉鎖を除く
  python3 20261209_fresh_roads.py --days 30 --min 4.5
  python3 20261209_fresh_roads.py --channels 20261209_sns_targets.txt   # 特定のチャンネルだけ
  python3 20261209_fresh_roads.py --no-season          # 季節の除外をしない
  python3 20261209_fresh_roads.py --csv out/候補.csv

ローカルの収集 DB（out/seedpipeline.sqlite）を読む。Supabase には動画の投稿日がないため。
"""
import argparse
import csv
import os
import re
import sqlite3
import sys
from datetime import date

# 冬（12〜3月）に避ける合図。注意書き・季節欄・道名から拾う
WINTER_NG = re.compile(r"冬季閉鎖|冬期閉鎖|冬季通行止|冬期通行止|通行止め?\s*\(?冬|積雪|路面凍結|スノー")
SNOW_PREF = {"北海道", "青森県", "秋田県", "岩手県", "山形県", "新潟県"}
HIGH_ALT = re.compile(r"標高\s*1[,，]?[5-9]\d{2}|標高\s*2[,，]?\d{3}|スカイライン|渋峠|乗鞍|志賀")


def winter_risky(name, pref, cautions, season, summary):
    blob = " ".join(x or "" for x in (cautions, season, summary))
    if WINTER_NG.search(blob):
        return "冬季閉鎖・凍結の記載"
    if pref in SNOW_PREF:
        return f"{pref}（積雪期）"
    if HIGH_ALT.search(" ".join(x or "" for x in (name, summary))):
        return "高標高の可能性"
    return ""


def main():
    ap = argparse.ArgumentParser(description="最近の動画から、今走れる絶景の道を選ぶ")
    ap.add_argument("--db", default=os.environ.get("SEED_DB", "out/seedpipeline.sqlite"))
    ap.add_argument("--days", type=int, default=60, help="何日以内に投稿された動画を対象にするか")
    ap.add_argument("--min", type=float, default=4.0, help="絶景度の下限")
    ap.add_argument("--limit", type=int, default=40)
    ap.add_argument("--channels", help="チャンネルID を含むファイル（1 列目）。指定するとその範囲に絞る")
    ap.add_argument("--no-season", action="store_true", help="季節による除外をしない")
    ap.add_argument("--csv", help="CSV の書き出し先")
    a = ap.parse_args()

    if not os.path.exists(a.db):
        sys.exit(f"DB が見つかりません: {a.db}")
    db = sqlite3.connect(a.db)
    db.row_factory = sqlite3.Row

    chans = None
    if a.channels:
        chans = {ln.split("\t")[0].strip() for ln in open(a.channels, encoding="utf-8")
                 if ln.strip() and not ln.startswith("#")}

    rows = db.execute("""
        select r.id, r.name, r.prefecture, r.scenery_hint, r.winding_hint,
               r.approx_length_km, r.length_m, r.start_label, r.end_label,
               r.summary, r.cautions, r.season, r.mentions, r.geo_status,
               max(v.published_at) as latest,
               count(distinct v.id) as videos
          from roads r
          join road_videos rv on rv.road_id = r.id
          join videos v       on v.id = rv.video_id
         where r.geo_status in ('ok', 'suspect')
           and coalesce(r.scenery_hint, 0) >= ?
           and coalesce(v.published_at, '') <> ''
         group by r.id
        having julianday('now') - julianday(max(v.published_at)) <= ?
         order by latest desc
    """, (a.min, a.days)).fetchall()

    out = []
    skipped = 0
    for r in rows:
        # そのチャンネルの動画が含まれるか
        if chans is not None:
            ids = {x[0] for x in db.execute(
                "select v.channel_id from road_videos rv join videos v on v.id = rv.video_id where rv.road_id = ?",
                (r["id"],))}
            if not (ids & chans):
                continue
        why = "" if a.no_season else winter_risky(
            r["name"], r["prefecture"], r["cautions"], r["season"], r["summary"])
        if why and date.today().month in (12, 1, 2, 3):
            skipped += 1
            continue
        ch = db.execute("""select v.channel, v.channel_id, v.title, v.id, v.published_at
                             from road_videos rv join videos v on v.id = rv.video_id
                            where rv.road_id = ? order by v.published_at desc limit 1""",
                        (r["id"],)).fetchone()
        km = r["length_m"] / 1000 if r["length_m"] else (r["approx_length_km"] or 0)
        out.append({
            "投稿日": (r["latest"] or "")[:10],
            "道": r["name"], "県": r["prefecture"] or "",
            "絶景度": round(r["scenery_hint"] or 0, 1),
            "ワインディング": round(r["winding_hint"] or 0, 1),
            "km": round(km, 1),
            "言及": r["mentions"] or 0,
            "動画本数": r["videos"],
            "チャンネル": ch["channel"] if ch else "",
            "チャンネルID": ch["channel_id"] if ch else "",
            "最新動画": f"https://www.youtube.com/watch?v={ch['id']}" if ch else "",
            "始点": r["start_label"] or "", "終点": r["end_label"] or "",
            "説明": (r["summary"] or "")[:110],
            "注意": (r["cautions"] or "")[:80],
        })
        if len(out) >= a.limit:
            break

    print(f"直近 {a.days} 日 / 絶景度 {a.min} 以上 → {len(out)} 本"
          + (f"（季節の都合で {skipped} 本を除外）" if skipped else ""))
    print()
    print("※ 投稿文に使う動画 URL は、必ず下の「最新動画」を使うこと。")
    print("  Supabase の zekkei_roads.youtube_url は最初に収録した別の動画を指しており、")
    print("  メンション相手と食い違う場合がある。")
    print()
    for d in out:
        print(f"{d['投稿日']}  絶景{d['絶景度']} 風{d['ワインディング']} {d['km']:>5}km  "
              f"{d['道'][:24]:<24} {d['県']:<5} {d['チャンネル'][:16]:<16} {d['最新動画']}")
    if a.csv:
        os.makedirs(os.path.dirname(a.csv) or ".", exist_ok=True)
        with open(a.csv, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(out[0].keys()) if out else ["道"])
            w.writeheader(); w.writerows(out)
        print(f"\nCSV → {a.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
