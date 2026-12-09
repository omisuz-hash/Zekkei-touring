#!/usr/bin/env python3
"""監視中のチャンネルの新着動画を拾い、その道が収録済みかを照合する（標準ライブラリのみ）。

  cd ~/Zekkei-touring/tools/seedpipeline
  python3 20261210_new_uploads.py                 # 直近 7 日
  python3 20261210_new_uploads.py --days 3
  python3 20261210_new_uploads.py --only-new      # 未収録の動画だけ
  python3 20261210_new_uploads.py --csv out/20261210_new.csv
  python3 20261210_new_uploads.py --days 2 --catch-up   # 未取込の新着をその場で取り込む

YouTube の channel RSS を読む。API の枠を使わないので毎日回せる。
投稿者が動画を上げた直後に、その道を紹介する投稿を出すための材料。
"""
import argparse
import csv
import os
import re
import sqlite3
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

RSS = "https://www.youtube.com/feeds/videos.xml?channel_id={}"
UA = {"User-Agent": "zekkeido-feed/1.0"}


def feed(cid: str, timeout: int = 25) -> list[dict]:
    try:
        x = urllib.request.urlopen(urllib.request.Request(RSS.format(cid), headers=UA),
                                   timeout=timeout).read().decode("utf-8", "ignore")
    except Exception as e:
        print(f"  (取得できず {cid}: {str(e)[:60]})", file=sys.stderr)
        return []
    out = []
    for e in re.findall(r"<entry>(.*?)</entry>", x, re.S):
        def g(tag):
            m = re.search(rf"<{tag}>(.*?)</{tag}>", e, re.S)
            return m.group(1).strip() if m else ""
        out.append({"id": g("yt:videoId"), "title": g("title"),
                    "published": g("published"), "channel": g("name")})
    return out


def unescape(s: str) -> str:
    for a, b in (("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&#39;", "'")):
        s = s.replace(a, b)
    return s


def main() -> int:
    ap = argparse.ArgumentParser(description="監視中チャンネルの新着動画と、その道の収録状況")
    ap.add_argument("--channels", default="20261210_watch_channels.tsv")
    ap.add_argument("--db", default=os.environ.get("SEED_DB", "out/seedpipeline.sqlite"))
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--only-new", action="store_true", help="まだ取り込んでいない動画だけ出す")
    ap.add_argument("--csv")
    ap.add_argument("--catch-up", action="store_true",
                    help="未取込の新着を収集対象に入れ、取得→抽出→形状→スポットまで回す（週一の収集を待たない）")
    a = ap.parse_args()

    if not os.path.exists(a.channels):
        sys.exit(f"監視リストがありません: {a.channels}")
    chans = []
    for ln in open(a.channels, encoding="utf-8"):
        if ln.startswith("#") or not ln.strip():
            continue
        p = ln.rstrip("\n").split("\t")
        if p[0].startswith("UC"):
            chans.append({"id": p[0], "name": p[1] if len(p) > 1 else "",
                          "subs": p[2] if len(p) > 2 else "", "x": p[3] if len(p) > 3 else "",
                          "dm": p[4] if len(p) > 4 else ""})

    db = sqlite3.connect(a.db) if os.path.exists(a.db) else None
    if db:
        db.row_factory = sqlite3.Row
    roads = []
    if db:
        roads = [dict(r) for r in db.execute(
            "select id, name, prefecture, scenery_hint, geo_status from roads where geo_status in ('ok','suspect')")]
    roads.sort(key=lambda r: -len(r["name"] or ""))   # 長い名前から当てる

    since = datetime.now(timezone.utc) - timedelta(days=a.days)
    rows = []
    print(f"{len(chans)} チャンネルの RSS を確認中…", file=sys.stderr)
    for c in chans:
        for v in feed(c["id"]):
            if not v["id"] or not v["published"]:
                continue
            try:
                pub = datetime.fromisoformat(v["published"].replace("Z", "+00:00"))
            except ValueError:
                continue
            if pub < since:
                continue
            title = unescape(v["title"])
            known, hit = "", ""
            if db:
                r = db.execute("select status from videos where id=?", (v["id"],)).fetchone()
                known = "収録済" if r else "未取込"
                if r:
                    names = [x[0] for x in db.execute(
                        "select rd.name from road_videos rv join roads rd on rd.id=rv.road_id where rv.video_id=?",
                        (v["id"],))]
                    hit = " / ".join(names[:3])
                if not hit:   # 題名から既存の道を当てる
                    m = [rd["name"] for rd in roads if rd["name"] and len(rd["name"]) >= 4 and rd["name"] in title]
                    hit = ("題名一致: " + " / ".join(m[:2])) if m else ""
            if a.only_new and known == "収録済":
                continue
            rows.append({"投稿日": v["published"][:10], "チャンネル": c["name"], "登録者数": c["subs"],
                         "X": c["x"], "DM": c["dm"], "状態": known, "該当する道": hit,
                         "題名": title, "URL": f"https://www.youtube.com/watch?v={v['id']}"})

    rows.sort(key=lambda r: r["投稿日"], reverse=True)
    print(f"\n直近 {a.days} 日の新着 {len(rows)} 本\n")
    print(f"{'投稿日':<11}{'状態':<7}{'DM':<5}{'チャンネル':<22}{'該当する道':<24}題名")
    print("-" * 132)
    for r in rows:
        print(f"{r['投稿日']:<11}{r['状態']:<7}{(r['DM'] or '-'):<5}{r['チャンネル'][:20]:<22}"
              f"{(r['該当する道'] or '—')[:22]:<24}{r['題名'][:40]}")
    if a.catch_up:
        fresh = [r for r in rows if r["状態"] == "未取込"]
        if not fresh:
            print("\n未取込の新着はありません。")
        else:
            print(f"\n未取込 {len(fresh)} 本を取り込みます（Gemini と地図 API を使います）")
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            from seedpipeline.config import Config
            from seedpipeline.pipeline import Pipeline
            cfg = Config()
            # 形状付けのキーは GOOGLE_MAPS_API_KEY 一本でも、Geocoding と Routes に
            # 分けてあっても良い。各段階は必要になった時点で自分で確かめる
            cfg.require("youtube_api_key", "gemini_api_key")
            if not (cfg.google_geocoding_api_key and cfg.google_routes_api_key):
                print("  （地図のキーが未設定のため、形状とスポットは飛ばします）")
            p = Pipeline(cfg)
            items = [{"id": r["URL"].rsplit("=", 1)[-1], "title": r["題名"], "channel": r["チャンネル"]}
                     for r in fresh]
            n = p.store.add_discovered(items, "watch:new_uploads")
            print(f"  収集対象に追加: {n} 本")
            stages = [("取得", p.fetch, {}), ("抽出", p.extract, {})]
            if cfg.google_geocoding_api_key and cfg.google_routes_api_key:
                stages += [("形状", p.georeference, {}), ("スポット", p.spots, {})]
            for name, fn, kw in stages:
                try:
                    got = fn(**kw)
                    print(f"  {name}: {got}")
                except Exception as e:
                    print(f"  {name} で中断: {str(e)[:120]}")
                    break
            print("\n次の手順:")
            print("  python3 20260904_seed_pipeline.py export")
            print("  cd ../supabase && source ~/.zekkei_supabase && python3 20260905_db_admin.py seed")

    if a.csv and rows:
        os.makedirs(os.path.dirname(a.csv) or ".", exist_ok=True)
        with open(a.csv, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader(); w.writerows(rows)
        print(f"\nCSV → {a.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
