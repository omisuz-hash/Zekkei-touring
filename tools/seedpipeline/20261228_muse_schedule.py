#!/usr/bin/env python3
"""14 日間の投稿実験（Muse 案）を、Instagram・Threads に 20:00 で予約する。

  source ~/.zekkei_pe
  python3 20261228_muse_schedule.py --dry-run          予約の中身を表示するだけ
  python3 20261228_muse_schedule.py                    まだ予約していない日をすべて予約
  python3 20261228_muse_schedule.py --only 20261230    1 日だけ

制作物は out/muse/<日付>/（20261228_muse_posts.py が作成）。予約の記録は out/muse/schedule.json。
再実行しても、記録のある日は二重に予約しない。
"""
import argparse
import glob
import json
import os
import re
import sys
from datetime import datetime
from importlib import import_module

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from seedpipeline import social  # noqa: E402

OUT = os.path.join(HERE, "out", "muse")
LOG = os.path.join(OUT, "schedule.json")
IG, TH = social.ACCOUNTS["instagram"], social.ACCOUNTS["threads"]


def texts(date):
    """本文.md から Instagram と Threads の本文を取る（写真の撮影者表記を含む）"""
    md = open(os.path.join(OUT, date, f"{date}_本文.md"), encoding="utf-8").read()
    ig = re.search(r"## Instagram\n\n(.*?)\n\n## Threads", md, re.S).group(1).strip()
    th = re.search(r"## Threads\n\n(.*)", md, re.S).group(1).strip()
    return ig, th


def media(date, kind):
    d = os.path.join(OUT, date)
    if kind == "carousel":
        return sorted(glob.glob(os.path.join(d, f"{date}_ig_*.jpg"))), os.path.join(d, f"{date}_threads.jpg")
    if kind == "reel":
        v = os.path.join(d, f"{date}_reel.mp4")
        return [v], v
    raise ValueError(kind)


def create(key, account, content, media_ids, when, platform, reel=False):
    body = {"content": content, "account_ids": [account], "media_ids": media_ids,
            "scheduled_for": when, "timezone": "Asia/Tokyo",
            "platform_content": {platform: {"content": content}}}
    if reel:
        body["platform_content"][platform]["contentType"] = "Reels"
    if platform == "threads":   # 2026-12-30 に Chat 側で全件に付けたトピック。新しく作る投稿にもそろえる
        body["platform_content"]["threads"]["settings"] = {"topicTag": "ツーリング"}
    r = social.pe_post(key, "/posts", body)
    return (r.get("data") or {}).get("id") or r.get("id")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only")
    args = ap.parse_args()
    key = os.environ.get("PE_API_KEY", "").strip()
    if not key and not args.dry_run:
        sys.exit("PE_API_KEY がありません（source ~/.zekkei_pe）")
    plan = import_module("20261228_muse_plan").PLAN
    log = json.load(open(LOG, encoding="utf-8")) if os.path.exists(LOG) else {}
    for date, spec in plan.items():
        if args.only and date != args.only:
            continue
        if date in log:
            print(f"済み: {date}")
            continue
        kind = spec["type"]
        when = f"{date[:4]}-{date[4:6]}-{date[6:]}T20:00:00+09:00"
        if kind == "file":
            igm, thm, kind_ig = [os.path.join(HERE, spec["file"])], os.path.join(HERE, spec["file"]), "reel"
            ig, th = spec["ig"], spec["th"]
        else:
            igm, thm = media(date, kind)
            kind_ig = kind
            ig, th = texts(date)
        missing = [p for p in igm + [thm] if not os.path.exists(p)]
        if missing:
            print(f"!! {date}: 制作物がありません {missing}")
            continue
        print(f"== {date} {kind_ig}・Instagram {len(igm)} 点・Threads 1 点・{when}")
        if args.dry_run:
            print("   IG:", ig.split("\n")[0], "／ TH:", th.split("\n")[0])
            continue
        ctype = lambda p: "video/mp4" if p.endswith(".mp4") else "image/jpeg"
        ig_ids = [social.pe_upload(key, p, ctype(p)) for p in igm]
        th_id = ig_ids[0] if thm == igm[0] else social.pe_upload(key, thm, ctype(thm))
        rec = {"when": when, "type": kind_ig}
        rec["instagram"] = create(key, IG, ig, ig_ids, when, "instagram", reel=(kind_ig == "reel"))
        rec["threads"] = create(key, TH, th, [th_id], when, "threads")
        rec["created_at"] = datetime.now().isoformat(timespec="seconds")
        log[date] = rec
        json.dump(log, open(LOG, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print(f"   予約しました: Instagram {rec['instagram']}・Threads {rec['threads']}")


if __name__ == "__main__":
    main()
