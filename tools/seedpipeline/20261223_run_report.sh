#!/bin/bash
# 紹介投稿の週次レポートを作り、Google Drive のレポートに追記する（launchd から毎週月曜に呼ばれる）。
set -uo pipefail
export PATH="/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export LANG="ja_JP.UTF-8"
cd "$(dirname "$0")"
mkdir -p out/logs
LOG="out/logs/report_$(date +%Y%m%d_%H%M).log"
exec > >(tee -a "$LOG") 2>&1
echo "== $(date '+%Y-%m-%d %H:%M') 週次レポート 開始 =="
if [[ ! -f "$HOME/.zekkei_pe" ]]; then
  echo "~/.zekkei_pe がありません（20261220_set_pe_key.sh で保存できます）"; exit 1
fi
# shellcheck disable=SC1090
source "$HOME/.zekkei_pe"
python3 20261223_weekly_report.py --days 7
echo "== $(date '+%Y-%m-%d %H:%M') 終了 (exit $?) =="
