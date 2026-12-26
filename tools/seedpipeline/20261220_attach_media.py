#!/usr/bin/env python3
"""12/21〜12/31 に予約済みの紹介投稿（文字だけ）に画像を付け、同じ道の Instagram Reels を予約する（一回限り）。

  python3 20261220_attach_media.py --dry-run     画像と動画を作るだけ（PostEverywhere は変更しない）
  python3 20261220_attach_media.py               画像を付け、Reels を予約する
  python3 20261220_attach_media.py --only 1603   1 本だけ

済んだ道は out/daily/media/20261220_backfill.json に記録し、再実行しても二重にしない。
キー: PE_API_KEY（~/.zekkei_pe）
"""
import argparse
import json
import os
import re
import sqlite3
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from seedpipeline import creative, social  # noqa: E402
from seedpipeline.http import request  # noqa: E402

STATE = os.path.join(HERE, "out", "daily", "media", "20261220_backfill.json")

# 道の名前（DB）、X の投稿、Threads の投稿、X と Threads を 1 つにまとめた投稿、Reels の時刻（日本時間）
PLAN = [
    ("パールロード", None, None, "af226fc6-154d-4d78-bed7-86665fcee776", "2026-12-21T12:00"),
    ("妙義山道路", "e455d50a-f88e-482b-a518-19e3ebced778", "609bf308-950d-48b5-b027-e7e9d0a8b773", None, "2026-12-21T20:00"),
    ("マゼノミステリーロード", None, "f09b8242-07fb-4b07-b0da-564837bdb098", None, "2026-12-21T21:00"),
    ("国道135号（東伊豆道路）", None, None, "b50f34ca-3c89-4cff-b364-3132c8e14d77", "2026-12-22T12:00"),
    ("国道136号", "83ea5f04-d48d-441b-95f5-00975c9b06ca", "6926ef25-68c3-4587-8faa-6c01c1e779af", None, "2026-12-22T20:00"),
    ("湖岸道路（さざなみ街道）", None, None, "dd86477f-87b4-4096-b627-97e1cf4577e6", "2026-12-23T12:00"),
    ("奥吉備街道（広域農道）", "1308ca30-5476-4387-9a8f-28b7cbd4da43", "5b865c00-ea17-4902-b7f0-cc70b142512f", None, "2026-12-23T20:00"),
    ("牛伏山 舗装林道（絶景までの酷道）", None, None, "ae4a3f7e-8d9c-4102-8cd2-9ea5c9a534cb", "2026-12-24T12:00"),
    ("県道317号 長陽大橋ルート", "49e9573f-6afa-41ca-b08b-2856d232b0bc", "c98839dc-80cc-4eaa-a51a-b072b4fc99f5", None, "2026-12-24T20:00"),
    ("鞍馬街道", "c2984ab8-21df-402e-a463-a9eaccce0998", "324f1d1c-817f-41e3-9398-0577e1355f00", None, "2026-12-25T20:00"),
    ("伊勢志摩スカイライン", "2553f9d3-a929-4c8e-b8e3-de8ad0dca232", "3234707b-c7a5-43e7-ac05-65399f000a7a", None, "2026-12-26T20:00"),
    ("淡路島一周（アワイチ / 淡路サンセットライン）", "3b0d8be3-5627-4776-9d4b-23a044d7cb5a", "df1ea99f-a36b-49f4-ba01-5b63b44004fe", None, "2026-12-27T20:00"),
    ("西伊豆スカイライン", "796f4296-e9fe-461e-8835-4ab71b6c36c0", "5d3a0b1f-d74c-49c1-a5fe-38dfb8b839ca", None, "2026-12-28T20:00"),
    ("潮岬周遊道路", "44923827-c9ab-4ba9-bb9b-4dfde9ae8be2", "1c2f8974-baa8-4344-8650-aa6b7fe21635", None, "2026-12-29T20:00"),
    ("静岡県道388号 接岨峡線", "9af7b899-d158-4bbc-b660-95497acf1d9a", "86bd3fcd-23de-4ec9-a497-81af5488e304", None, "2026-12-30T20:00"),
]


def pe_patch(key, pid, body):
    return request(f"{social.PE_API}/posts/{pid}", method="PATCH", body=body,
                   headers={"Authorization": f"Bearer {key}"}, retries=1, timeout=60)


def get_post(key, pid):
    return social.pe_get(key, f"/posts/{pid}").get("data") or {}


def text_of(post, platform):
    pc = (post.get("platform_content") or {}).get(platform) or {}
    return pc.get("content") or post.get("content") or ""


def with_app_url(th):
    if social.APP_URL in th:
        return th
    if social.THREADS_TAIL in th:
        return th.replace(social.THREADS_TAIL, social.THREADS_TAIL + "\n" + social.APP_URL)
    return th.rstrip() + "\n" + social.APP_URL


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only", type=int, help="道の ID を 1 つだけ")
    ap.add_argument("--redo", action="store_true", help="済みの道も作り直して差し替える（--only と一緒に使う）")
    ap.add_argument("--title", help="画像と動画に出す道の名前を指定する")
    ap.add_argument("--reel-only", action="store_true", help="予約済みの Reels の動画だけ作り直して差し替える")
    ap.add_argument("--variant", choices=["v1", "v2", "v3"], help="--reel-only で使う動画の版（既定は基本形）")
    ap.add_argument("--from", dest="from_at", help="この時刻（例 2026-12-26T20:00）以降の Reels だけを対象にする")
    args = ap.parse_args()
    key = os.environ.get("PE_API_KEY", "").strip()
    if not key:
        sys.exit("PE_API_KEY がありません（source ~/.zekkei_pe）")
    db = sqlite3.connect(os.path.join(HERE, "out", "seedpipeline.sqlite"), timeout=120)
    state = json.load(open(STATE, encoding="utf-8")) if os.path.exists(STATE) else {}
    os.makedirs(os.path.dirname(STATE), exist_ok=True)

    for n, (name, x_id, th_id, both_id, reel_at) in enumerate(PLAN):
        row = db.execute("select id from roads where name = ? order by mentions desc limit 1", (name,)).fetchone()
        if not row:
            print(f"!! 道が見つかりません: {name}")
            continue
        rid = row[0]
        if args.only and rid != args.only:
            continue
        st = state.get(str(rid), {})
        if args.from_at and reel_at < args.from_at:
            continue
        if st.get("done") and not (args.redo or args.reel_only):
            print(f"済み: {name}")
            continue
        print(f"== {name}（ID {rid}）")
        # 文面は予約済みの投稿から取る（説明の一文と、参考にした投稿者の名前）
        x_post = get_post(key, both_id or x_id) if (both_id or x_id) else {}
        th_post = get_post(key, both_id or th_id) if (both_id or th_id) else {}
        x_text = text_of(x_post, "x") if x_post else ""
        th_text = text_of(th_post, "threads") if th_post else ""
        x_line = (x_text.split("\n") + ["", ""])[1] if x_text else ""
        th_line = (th_text.split("\n") + ["", ""])[1] if th_text else ""
        line = x_line or th_line
        m = re.search(r"\n(.+?) さんの(?:新しい)?動画を参考に", th_text or x_text)
        channel = m.group(1).lstrip("@") if m else ""

        data = creative.gather(db, rid)
        stem = os.path.join(HERE, "out", "daily", "media", f"20261220_backfill_{rid}")
        if args.reel_only:
            # 予約済みの Reels の動画だけを、指定の版で作り直して差し替える（画像と X・Threads はそのまま）
            if not st.get("ig"):
                print("  Reels の予約がありません。飛ばします")
                continue
            r = data["road"]
            gem = os.environ.get("GEMINI_API_KEY", "").strip()
            pts = social.gemini_points(gem, os.environ.get("GEMINI_MODEL", "gemini-3.6-flash"),
                                       {"name": r["name"], "prefecture": r.get("prefecture") or "",
                                        "summary": r.get("summary") or ""}) if gem else []
            variant = args.variant or creative.REEL_VARIANTS[0]
            path = stem + f"_reel_{variant}.mp4"
            creative.reel(data, line, channel, path, variant=variant, title=args.title, points=pts or None)
            print(f"  動画 {variant}・魅力: {'／'.join(pts) or 'なし'}・写真 {len(data['photos'])} 枚")
            if args.dry_run:
                continue
            vid = social.pe_upload(key, path, "video/mp4")
            pe_patch(key, st["ig"], {"media_ids": [vid]})
            st["variant"] = variant
            state[str(rid)] = st
            json.dump(state, open(STATE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            print(f"  Instagram の Reels の動画を差し替えました: {st['ig']}")
            continue
        layout = creative.card(data, line, stem + "_card.jpg", title=args.title)
        variant = creative.REEL_VARIANTS[n % len(creative.REEL_VARIANTS)]
        if args.redo and st.get("variant"):
            variant = st["variant"]
        creative.reel(data, line, channel, stem + f"_reel_{variant}.mp4", variant=variant, title=args.title)
        print(f"  画像 {layout}・動画 {variant}・写真 {len(data['photos'])} 枚・参考 {channel}")
        if args.dry_run:
            continue

        img = (None if args.redo else st.get("img")) or social.pe_upload(key, stem + "_card.jpg", "image/jpeg")
        st["img"] = img
        if x_id:
            pe_patch(key, x_id, {"media_ids": [img]})
            print("  X に画像を付けました")
        if th_id:
            pe_patch(key, th_id, {"media_ids": [img], "content": with_app_url(th_text),
                                  "platform_content": {"threads": {"settings": {"linkAttachment": ""}}}})
            print("  Threads に画像を付けました（App Store の URL を本文へ）")
        if both_id:
            pe_patch(key, both_id, {"media_ids": [img], "platform_content": {
                "threads": {"content": with_app_url(th_text), "settings": {"linkAttachment": ""}}}})
            print("  X と Threads に画像を付けました")
        state[str(rid)] = st
        json.dump(state, open(STATE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

        if st.get("ig") and args.redo:
            vid = social.pe_upload(key, stem + f"_reel_{variant}.mp4", "video/mp4")
            pe_patch(key, st["ig"], {"media_ids": [vid]})
            print(f"  Instagram の Reels の動画を差し替えました: {st['ig']}")
        if not st.get("ig"):
            vid = social.pe_upload(key, stem + f"_reel_{variant}.mp4", "video/mp4")
            r = data["road"]
            brief = {"name": r["name"], "prefecture": r.get("prefecture") or "", "start_label": r.get("start_label") or "",
                     "end_label": r.get("end_label") or "", "length_km": round((r.get("length_m") or 0) / 1000, 1),
                     "scenery": r.get("scenery_hint"), "winding": r.get("winding_hint")}
            cap = social.instagram_caption({"channel": channel}, brief, th_line or line)
            when = datetime.fromisoformat(reel_at).replace(tzinfo=social.JST)
            st["ig"] = social.create_reel(key, cap, vid, when)
            st["variant"] = variant
            print(f"  Instagram の Reels を予約しました（{reel_at}・{variant}）: {st['ig']}")
        st["done"] = True
        state[str(rid)] = st
        json.dump(state, open(STATE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
