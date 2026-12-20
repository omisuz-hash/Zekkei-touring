#!/usr/bin/env python3
"""新着動画で見つかった道の紹介投稿を、PostEverywhere に承認待ちの下書きとして作る。

毎日の取り込み（20261213_run_watch.sh）の最後に呼ばれる。手動でも実行できる。
公開はしない。PostEverywhere の Approvals で承認したものだけが公開される。

  python3 20261220_pe_drafts.py --dry-run        文面だけ作って表示（登録しない）
  python3 20261220_pe_drafts.py                  最新の取り込み結果から下書きを作る
  python3 20261220_pe_drafts.py --news out/daily/20261217_0701_news.json

キー: PE_API_KEY（~/.zekkei_pe）、GEMINI_API_KEY（~/.zekkei_keys。無ければ説明文は要約から作る）
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from seedpipeline import social  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="紹介投稿の下書きを PostEverywhere に作る")
    ap.add_argument("--news", help="取り込み結果の JSON（既定は out/daily の最新）")
    ap.add_argument("--db", default=os.path.join(HERE, "out", "seedpipeline.sqlite"))
    ap.add_argument("--max", type=int, default=social.MAX_PER_RUN, help="1 回に作る下書きの上限")
    ap.add_argument("--dry-run", action="store_true", help="文面を作って表示するだけ（PostEverywhere に登録しない）")
    ap.add_argument("--no-gemini", action="store_true", help="説明文を要約から作る（Gemini を使わない）")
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
    return social.run(args.db, news, pe_key, gem, model, max_n=args.max, dry_run=args.dry_run,
                      report_dir=os.path.join(HERE, "out", "daily"))


if __name__ == "__main__":
    sys.exit(main())
