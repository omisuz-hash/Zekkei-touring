#!/bin/bash
# 「監視中のチャンネルの新着を毎日取り込む」実行を、Mac の launchd に登録する。
#   ./20261213_install_watch.sh           毎日 07:00 と 16:30 に登録
#   ./20261213_install_watch.sh --now     登録して、すぐ 1 回実行
#   ./20261213_install_watch.sh --remove  解除
#
# 週一の収集（com.zekkei.seedpipeline・月曜 03:00）とは別の登録で、互いに触らない。
# 設定ファイルは「控えを取る → 仮の場所に書く → 構文を確かめる → 置き換える」の順で更新し、
# 登録に失敗したら元の設定に戻す。
set -euo pipefail
cd "$(dirname "$0")"
LABEL="com.zekkei.watch"
DIR="$HOME/Library/LaunchAgents"
PLIST="$DIR/$LABEL.plist"
SCRIPT="$(pwd)/20261213_run_watch.sh"
DOMAIN="gui/$(id -u)"
mkdir -p "$DIR" out/logs

if [[ "${1:-}" == "--remove" ]]; then
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  if [[ -f "$PLIST" ]]; then
    cp "$PLIST" "$PLIST.removed.$(date +%Y%m%d%H%M%S)"
    rm -f "$PLIST"
  fi
  echo "解除しました（設定の控えは $DIR に残しています）。"; exit 0
fi

[[ -f "$HOME/.zekkei_keys" ]] || { echo "先に ./20260904_setup_keys.sh でキーを登録してください。"; exit 1; }
[[ -f "$SCRIPT" ]] || { echo "実行スクリプトがありません: $SCRIPT"; exit 1; }
chmod +x "$SCRIPT"

# 1. 仮の場所に書く
TMP="$(mktemp "${TMPDIR:-/tmp}/zekkei_watch.XXXXXX")"
trap 'rm -f "$TMP"' EXIT
cat > "$TMP" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$SCRIPT</string></array>
  <key>StartCalendarInterval</key><array>
    <dict><key>Hour</key><integer>7</integer><key>Minute</key><integer>0</integer></dict>
    <dict><key>Hour</key><integer>16</integer><key>Minute</key><integer>30</integer></dict>
  </array>
  <key>WorkingDirectory</key><string>$(pwd)</string>
  <key>StandardOutPath</key><string>$(pwd)/out/logs/watch_launchd.out</string>
  <key>StandardErrorPath</key><string>$(pwd)/out/logs/watch_launchd.err</string>
  <key>RunAtLoad</key><false/>
</dict></plist>
PL

# 2. 構文を確かめる
plutil -lint "$TMP" >/dev/null || { echo "設定ファイルの構文に誤りがあります。何も変更していません。"; exit 1; }

# 3. 控えを取ってから置き換える
BACKUP=""
if [[ -f "$PLIST" ]]; then
  BACKUP="$PLIST.bak.$(date +%Y%m%d%H%M%S)"
  cp "$PLIST" "$BACKUP"
fi
cp "$TMP" "$PLIST"

# 4. 登録する。失敗したら元に戻す
launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
if launchctl bootstrap "$DOMAIN" "$PLIST" 2>/dev/null && launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; then
  echo "登録しました: 毎日 07:00 と 16:30 に $SCRIPT を実行します。"
else
  echo "登録に失敗しました。元の状態に戻します。"
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  if [[ -n "$BACKUP" ]]; then
    cp "$BACKUP" "$PLIST"
    launchctl bootstrap "$DOMAIN" "$PLIST" 2>/dev/null || true
    echo "以前の設定に戻しました（$BACKUP）。"
  else
    rm -f "$PLIST"
    echo "登録前の状態（未登録）に戻しました。"
  fi
  exit 1
fi
echo "状態確認:  launchctl print $DOMAIN/$LABEL | head -20"
echo "ログ:      ls $(pwd)/out/logs/ | grep watch"
echo "解除:      ./20261213_install_watch.sh --remove"

if [[ " $* " == *" --now "* ]]; then
  echo "今すぐ 1 回実行します（ログは out/logs/watch_*.log に出ます）"
  launchctl kickstart "$DOMAIN/$LABEL"
fi
