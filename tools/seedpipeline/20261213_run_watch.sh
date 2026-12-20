#!/bin/bash
# 監視中のチャンネルの新着動画を取り込み、アプリに反映する（毎日用）。
# launchd（20261213_install_watch.sh で登録）から呼ばれる前提。手動実行も可。
#
#   新着の検知 → その日の新着だけを取り込み → 写真の審査と差し替え → 書き出し → Supabase へ流し込み
#   → 紹介投稿の予約（PostEverywhere。止めるときは out/.social_pause を置く）
#
# 週一の収集（20260904_run_daily.sh）は検索から広く拾う。こちらは貢献の多い投稿者の新着だけを見る。
# 新着が無い日は、書き出しと流し込みを行わずに終わる。
set -uo pipefail
export PATH="/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export LANG="ja_JP.UTF-8"
cd "$(dirname "$0")"
REPO="$(git rev-parse --show-toplevel)"
mkdir -p out/logs out/daily
LOG="out/logs/watch_$(date +%Y%m%d_%H%M).log"
exec > >(tee -a "$LOG") 2>&1

# 前回の実行がまだ続いていたら、重ねて走らせない
LOCK="out/.watch.lock"
if ! mkdir "$LOCK" 2>/dev/null; then
  echo "== $(date '+%Y-%m-%d %H:%M') 前回の実行が続いているため、今回は見送ります（$LOCK） =="
  exit 0
fi
trap 'rmdir "$LOCK" 2>/dev/null' EXIT

echo "== $(date '+%Y-%m-%d %H:%M') 新着の取り込み 開始 =="
if [[ ! -f "$HOME/.zekkei_keys" ]]; then
  echo "キーファイル ~/.zekkei_keys がありません。20260904_setup_keys.sh を実行してください。"; exit 1
fi
# shellcheck disable=SC1090
source "$HOME/.zekkei_keys"

# 1. コードの更新を取り込む
(cd "$REPO" && git pull --no-rebase --no-edit --quiet) || (cd "$REPO" && git merge --abort 2>/dev/null; echo "git pull に失敗しました（手元の変更と衝突）。既存のコードで続行します。")

# 2. 新着の検知と取り込み（終了コード 10 = 新着なし）
python3 20260904_seed_pipeline.py watch --days 3
RC=$?
if [[ $RC -eq 10 ]]; then
  echo "== $(date '+%Y-%m-%d %H:%M') 新着はありません。終了します =="
  exit 0
elif [[ $RC -ne 0 ]]; then
  echo "== $(date '+%Y-%m-%d %H:%M') 取り込みに失敗しました (exit $RC)。アプリには反映していません =="
  exit $RC
fi

# 3. 写真: 新しく付いた写真を審査し、評価の低いものは差し替える（元の写真は記録に残り、--undo-swaps で戻せる）
python3 20261211_photo_review.py --limit 400 --html out/daily/latest_photo_review.html || echo "写真の審査に失敗しました（続行します）"
python3 20261211_photo_review.py --find-swaps --limit 150 --swaps-html out/daily/latest_photo_swaps.html || echo "差し替え案の作成に失敗しました（続行します）"
python3 20261211_photo_review.py --apply-swaps --swaps-html out/daily/latest_photo_swaps.html || echo "差し替えの反映に失敗しました（続行します）"

# 4. 書き出し
python3 20260904_seed_pipeline.py export || { echo "書き出しに失敗しました。アプリには反映していません"; exit 1; }

# 5. Supabase へ流し込む
STATUS=0
if [[ -f "$HOME/.zekkei_supabase" ]]; then
  # shellcheck disable=SC1090
  source "$HOME/.zekkei_supabase"
  (cd "$REPO/tools/supabase" && python3 20260905_db_admin.py seed) || { echo "Supabase への流し込みに失敗しました"; STATUS=1; }
  (cd "$REPO/tools/supabase" && python3 20260905_db_admin.py ping) || echo "!! 重要: Supabase に到達できません。プロジェクトが一時停止されている可能性があります。"
else
  echo "~/.zekkei_supabase が無いため、Supabase への流し込みは行っていません"
fi
# 6. 紹介投稿の予約（12:00 公開。止めるときは out/.social_pause を置く。失敗してもアプリの反映には影響しない）
if [[ -f "$HOME/.zekkei_pe" ]]; then
  # shellcheck disable=SC1090
  source "$HOME/.zekkei_pe"
  python3 20261220_pe_drafts.py || echo "紹介投稿の予約に失敗しました（続行します）"
else
  echo "~/.zekkei_pe が無いため、紹介投稿は予約していません（20261220_set_pe_key.sh で保存できます）"
fi

echo "== $(date '+%Y-%m-%d %H:%M') 終了 (exit $STATUS) =="
exit $STATUS
