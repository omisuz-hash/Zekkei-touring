#!/usr/bin/env python3
"""新着動画で見つかった道の紹介投稿を、PostEverywhere に予約する。

毎日の取り込み（20261213_run_watch.sh）の最後に呼ばれる。手動でも実行できる。
既定は承認なしの直接予約。--draft を付けると、Approvals に承認待ちとして入れる。
止めたいときは out/.social_pause を置く（touch out/.social_pause、再開は rm out/.social_pause）。

  python3 20261220_pe_drafts.py --dry-run        文面だけ作って表示（登録しない）
  python3 20261220_pe_drafts.py                  最新の取り込み結果から予約する
  python3 20261220_pe_drafts.py --draft          承認待ちの下書きとして入れる
  python3 20261220_pe_drafts.py --news out/daily/20261217_0701_news.json --max 1 --at 2026-12-22T12:00
                                                 過去の取り込み結果から、時刻を指定して予約する

キー: PE_API_KEY（~/.zekkei_pe）、GEMINI_API_KEY（~/.zekkei_keys。無ければ説明文は要約から作る）
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from seedpipeline import social  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="紹介投稿を PostEverywhere に予約する")
    ap.add_argument("--news", help="取り込み結果の JSON（既定は out/daily の最新）")
    ap.add_argument("--db", default=os.path.join(HERE, "out", "seedpipeline.sqlite"))
    ap.add_argument("--max", type=int, default=social.MAX_PER_RUN, help="1 回に作る投稿の上限")
    ap.add_argument("--draft", action="store_true", help="承認待ちの下書きとして入れる（既定は直接予約）")
    ap.add_argument("--dry-run", action="store_true", help="文面を作って表示するだけ（PostEverywhere に登録しない）")
    ap.add_argument("--no-gemini", action="store_true", help="説明文を要約から作る（Gemini を使わない）")
    ap.add_argument("--no-media", action="store_true", help="画像と動画を作らない（文字だけで投稿する）")
    ap.add_argument("--at", help="公開時刻を指定する（日本時間。例 2026-12-22T12:00）。2 本目以降は 1 時間ずつ後ろ")
    args = ap.parse_args()

    news = args.news or social.latest_news(os.path.join(HERE, "out", "daily"))
    if not news or not os.path.exists(news):
        print("取り込み結果（out/daily/*_news.json）がありません。")
        return 1
    pe_key = os.environ.get("PE_API_KEY", "").strip() or None
    if not pe_key and not args.dry_run:
        print("PE_API_KEY がありません。先に source ~/.zekkei_pe を実行してください（--dry-run なら不要）。")
        return 1
    gem = None if args.no_gemini else (os.environ.get("GEMINI_API_KEY", "").strip() or None)
    model = os.environ.get("GEMINI_MODEL", "gemini-3.6-flash")
    print(f"取り込み結果: {os.path.relpath(news, HERE)}")
    first_at = None
    if args.at:
        from datetime import datetime
        first_at = datetime.fromisoformat(args.at)
        if first_at.tzinfo is None:
            first_at = first_at.replace(tzinfo=social.JST)
        if first_at <= datetime.now(social.JST):
            print("--at には未来の時刻を指定してください。")
            return 1
    draft = args.draft or os.environ.get("ZEKKEI_SOCIAL_MODE", "").strip().lower() == "draft"
    return social.run(args.db, news, pe_key, gem, model, max_n=args.max, dry_run=args.dry_run,
                      report_dir=os.path.join(HERE, "out", "daily"), draft=draft,
                      pause_file=os.path.join(HERE, "out", ".social_pause"), first_at=first_at,
                      media=not args.no_media)


if __name__ == "__main__":
    sys.exit(main())
