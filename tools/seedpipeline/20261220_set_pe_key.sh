#!/bin/bash
# PostEverywhere の API キーを、この Mac の ~/.zekkei_pe に保存する。
#
# キーは画面に表示せず、チャットやリポジトリにも残さない。
# 手順: 控えを作る → 仮ファイルに書く → 文法と接続を確かめる → 確認できたら置き換える。
# 途中で失敗したら、元のファイルには手を付けずに終わる（置き換え後の失敗は控えから戻す）。
#
# 使い方:  bash tools/seedpipeline/20261220_set_pe_key.sh
#          bash tools/seedpipeline/20261220_set_pe_key.sh --check   （保存済みのキーで接続だけ確かめる）

set -u
DEST="$HOME/.zekkei_pe"
API="https://app.posteverywhere.ai/api/v1"
TS="$(date +%Y%m%d_%H%M%S)"
BACKUP=""
umask 077

# キーを引数に載せずに（他のプログラムから見えないように）接続を確かめる
check_key() {  # $1 = キー。HTTP の状態コードを返す
  printf 'header = "Authorization: Bearer %s"\n' "$1" |
    curl -s -o /dev/null -w '%{http_code}' --max-time 20 -K - "$API/me"
}

if [ "${1:-}" = "--check" ]; then
  [ -f "$DEST" ] || { echo "まだ保存されていません: $DEST"; exit 1; }
  KEY="$(bash -c "source '$DEST' >/dev/null 2>&1; printf '%s' \"\${PE_API_KEY:-}\"")"
  code="$(check_key "$KEY")"
  if [ "$code" = "200" ]; then echo "OK   PostEverywhere に接続できました"; exit 0; fi
  echo "NG   接続できませんでした（HTTP ${code}）"; exit 1
fi

TMP="$(mktemp "${DEST}.tmp.XXXXXX")" || { echo "仮ファイルを作れませんでした。"; exit 1; }
trap 'rm -f "$TMP"' EXIT

printf 'PostEverywhere の API キーを貼り付けて Enter（画面には表示されません）: '
IFS= read -rs KEY
echo
KEY="$(printf '%s' "$KEY" | tr -d '[:space:]')"

if ! printf '%s' "$KEY" | grep -Eq '^pe_live_[A-Za-z0-9_-]+$'; then
  echo "pe_live_ で始まるキーではないようです。何も変更せずに終わります。"
  exit 1
fi

# 1. 控え
if [ -f "$DEST" ]; then
  BACKUP="${DEST}.bak.${TS}"
  cp -p "$DEST" "$BACKUP" || { echo "控えを作れませんでした。何も変更せずに終わります。"; exit 1; }
  echo "控え: $BACKUP"
fi

# 2. 仮ファイルへ書き出し
printf '# PostEverywhere の API キー（%s に保存）\nexport PE_API_KEY=%s\n' "$TS" "$KEY" > "$TMP"

# 3. 文法の確認と、読み込んだキーでの接続確認
if ! bash -n "$TMP"; then
  echo "書き出した内容の文法に誤りがあります。何も変更せずに終わります。"
  exit 1
fi
LOADED="$(bash -c "source '$TMP' >/dev/null 2>&1; printf '%s' \"\${PE_API_KEY:-}\"")"
if [ "$LOADED" != "$KEY" ]; then
  echo "書き出したキーを読み戻せませんでした。何も変更せずに終わります。"
  exit 1
fi
code="$(check_key "$LOADED")"
if [ "$code" != "200" ]; then
  echo "このキーでは PostEverywhere に接続できませんでした（HTTP ${code}）。"
  echo "キーの権限（Read と Write）と、コピーの漏れを確かめてください。何も変更せずに終わります。"
  exit 1
fi

# 4. 置き換え（失敗したら控えから戻す）
if ! mv "$TMP" "$DEST"; then
  echo "置き換えに失敗しました。"
  [ -n "$BACKUP" ] && cp -p "$BACKUP" "$DEST" && echo "控えから元に戻しました。"
  exit 1
fi
chmod 600 "$DEST"

if [ "$(bash "$0" --check >/dev/null 2>&1; echo $?)" != "0" ]; then
  echo "保存後の確認に失敗しました。"
  if [ -n "$BACKUP" ]; then cp -p "$BACKUP" "$DEST" && echo "控えから元に戻しました。"; else rm -f "$DEST"; fi
  exit 1
fi

echo "保存しました: ${DEST}（この Mac のあなただけが読める設定）"
echo "OK   PostEverywhere に接続できました"
