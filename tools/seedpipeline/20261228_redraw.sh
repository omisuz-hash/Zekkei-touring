#!/bin/bash
# 始点・終点が県の中心点に飛んだ道を引き直し、アプリに反映する（手動で 1 回実行する用）。
#   ./20261228_redraw.sh            対象を並べるだけ（費用なし・何も変えない）
#   ./20261228_redraw.sh --apply    控えを取る → 引き直す → スポットを取り直す → 書き出し → アプリへ反映 → 結果を push
# 確かめられない道は今の形のまま残し、out/YYYYMMDD_redraw_report.md に一覧を出す。
set -uo pipefail
export PATH="/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export LANG="ja_JP.UTF-8"
cd "$(dirname "$0")" || exit 1
REPO="$(git rev-parse --show-toplevel)"
DB="${SEED_DB:-out/seedpipeline.sqlite}"
[[ -f "$DB" ]] || { echo "収集データ（$DB）がありません。収集を動かしている Mac で実行してください。"; exit 1; }

if [[ "${1:-}" != "--apply" ]]; then
  python3 20260904_seed_pipeline.py redraw; exit $?
fi

mkdir -p out/logs out/backup
exec > >(tee -a "out/logs/redraw_$(date +%Y%m%d_%H%M).log") 2>&1
[[ -f "$HOME/.zekkei_keys" ]] || { echo "キーファイル ~/.zekkei_keys がありません。"; exit 1; }
# shellcheck disable=SC1090
source "$HOME/.zekkei_keys"

# 収集や新着の取り込みと重ねない
if pgrep -f "20260904_run_daily.sh" >/dev/null; then echo "週次の収集が動いています。終わってから実行してください。"; exit 1; fi
LOCK="out/.watch.lock"
mkdir "$LOCK" 2>/dev/null || { echo "新着の取り込みが動いています。終わってから実行してください（$LOCK）。"; exit 1; }
trap 'rmdir "$LOCK" 2>/dev/null' EXIT

# 1. 控え
BACKUP="out/backup/seedpipeline_$(date +%Y%m%d_%H%M%S).sqlite"
python3 -c 'import sqlite3,sys; a=sqlite3.connect(sys.argv[1]); b=sqlite3.connect(sys.argv[2]); a.backup(b); b.close()' "$DB" "$BACKUP" \
  || { echo "控えを取れなかったため中止しました。何も変えていません。"; exit 1; }
echo "控え: $BACKUP"

# 2. 引き直し。途中で中断しても、それまでに直せた分は反映する
python3 20260904_seed_pipeline.py redraw --apply; STATUS=$?
REPORT="out/$(date +%Y%m%d)_redraw_report.md"
[[ -f "$REPORT" ]] || { echo "引き直しに失敗しました。アプリには反映していません。"; exit 1; }

# 3. 直した道のスポット・沿線の名所・写真を取り直す
for stage in spots wiki photos; do
  python3 20260904_seed_pipeline.py "$stage" || echo "$stage に失敗しました（次回の収集で続きから行います）"
done

# 4. 書き出し → アプリへ反映
python3 20260904_seed_pipeline.py export || { echo "書き出しに失敗しました。アプリには反映していません。"; exit 1; }
if [[ -f "$HOME/.zekkei_supabase" ]]; then
  # shellcheck disable=SC1090
  source "$HOME/.zekkei_supabase"
  (cd "$REPO/tools/supabase" && python3 20260905_db_admin.py seed) || { echo "アプリへの反映に失敗しました"; STATUS=1; }
else
  echo "~/.zekkei_supabase が無いため、アプリには反映していません"; STATUS=1
fi

# 5. 結果を push（Claude が確認できるように）
cd "$REPO" || exit 1
git add -f "tools/seedpipeline/$REPORT" tools/seedpipeline/out/"$(date +%Y%m%d)"_{seed_report.md,roads_auto.geojson,seed_roads_auto.sql} 2>/dev/null
if ! git diff --cached --quiet; then
  git commit -q -m "始点・終点の引き直し $(date +%Y-%m-%d)"
  { git pull --no-rebase --no-edit -q || git merge --abort; } ; git push -q && echo "結果を push しました"
fi
echo "== 終了 (exit $STATUS) =="
exit $STATUS
