#!/usr/bin/env bash
# 把派工單交給自己架的模型(OpenAI 相容端點),由 opencode 動手改檔。
#   local-model.sh check <工作目錄>
#   local-model.sh run   <工作目錄> <派工單檔>
#   local-model.sh retry <工作目錄> <回饋檔> <SESSION>
# 環境變數:LOCAL_LLM_BASE_URL(含 /v1)、LOCAL_LLM_MODEL、LOCAL_LLM_API_KEY(選填)、LOCAL_LLM_TIMEOUT(秒,預設 540)
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
KIT="$HERE/opencode.json"
# Git Bash 底下的 opencode 是 Windows 程式,設定檔路徑要轉成它看得懂的寫法
command -v cygpath >/dev/null 2>&1 && KIT=$(cygpath -m "$KIT")

blocked() { echo "BLOCKED: $1"; exit 1; }

need_env() {
  [ -n "${LOCAL_LLM_BASE_URL:-}" ] || blocked "沒有設定 LOCAL_LLM_BASE_URL"
  [ -n "${LOCAL_LLM_MODEL:-}" ] || blocked "沒有設定 LOCAL_LLM_MODEL"
  # 設定檔裡的 apiKey 一定要有值;端點不需要金鑰時給一個佔位字
  export LOCAL_LLM_BASE_URL LOCAL_LLM_MODEL LOCAL_LLM_API_KEY="${LOCAL_LLM_API_KEY:-none}"
}

need_repo() {
  git -C "$1" rev-parse --show-toplevel >/dev/null 2>&1 || blocked "工作目錄不是 git repo,無法核對改動"
}

# 目前工作目錄的內容指紋:已追蹤檔的差異加上未追蹤檔的雜湊
fingerprint() {
  (cd "$1" && { git status --short; git diff HEAD 2>/dev/null; git ls-files -o --exclude-standard -z | xargs -0 -r cksum; } | cksum)
}

check() {
  command -v opencode >/dev/null 2>&1 || blocked "找不到 opencode,請先執行 npm i -g opencode-ai"
  need_repo "$1"; need_env
  # 金鑰從標準輸入交給 curl,不出現在行程列表
  code=$(printf 'header = "Authorization: Bearer %s"\n' "$LOCAL_LLM_API_KEY" |
    curl -s -K - -m 60 -o /dev/null -w '%{http_code}' "${LOCAL_LLM_BASE_URL%/}/chat/completions" \
      -H 'Content-Type: application/json' \
      --data-binary "{\"model\":\"$LOCAL_LLM_MODEL\",\"messages\":[{\"role\":\"user\",\"content\":\"hi\"}],\"max_tokens\":1}")
  case $code in
    200) ;;
    000) blocked "連不上端點(沒有啟動、位址錯誤或逾時)" ;;
    401|403) blocked "端點拒絕金鑰(HTTP $code)" ;;
    404) blocked "端點沒有這個模型,或路徑少了 /v1(HTTP 404)" ;;
    *) blocked "端點回 HTTP $code" ;;
  esac
  OPENCODE_CONFIG="$KIT" opencode models local 2>/dev/null | tr -d '\r' | grep -qxF "local/$LOCAL_LLM_MODEL" \
    || blocked "opencode 讀不到設定檔裡的模型"
  echo "OK: 端點、模型與工作目錄都可用"
  echo "既有的未提交改動:"; git -C "$1" status --short
}

# 參數:工作目錄、提示檔、SESSION(重試時才有)
launch() {
  dir=$1; session=${3:-}
  need_repo "$dir"; need_env
  [ -s "$2" ] || blocked "找不到派工單檔,或檔案是空的"
  events=$(mktemp) && errlog=$(mktemp) || blocked "無法建立暫存檔"
  prompt="$(cat "$2")

- Do not commit, push, or reset. Leave all changes in the working tree.
- Do not create or modify files outside the working directory.
- When the tests pass, stop and summarize what you changed."
  before=$(fingerprint "$dir")
  OPENCODE_CONFIG="$KIT" OPENCODE_DISABLE_CLAUDE_CODE=1 timeout "${LOCAL_LLM_TIMEOUT:-540}" \
    opencode run --format json --dir "$dir" ${session:+-s "$session"} "$prompt" > "$events" 2> "$errlog" < /dev/null
  rc=$?
  echo "SESSION=$(grep -o '"sessionID":"[^"]*"' "$events" | head -n 1 | cut -d'"' -f4)"
  echo "EVENTS=$events"
  echo "ERRLOG=$errlog"
  echo "改動清單:"; git -C "$dir" status --short; git -C "$dir" --no-pager diff --stat
  [ "$rc" -eq 124 ] && blocked "超過時間上限還沒完成"
  [ "$rc" -eq 0 ] || blocked "opencode 結束碼 $rc,細節在 ERRLOG 檔"
  # opencode 遇到端點錯誤時可能仍以 0 結束,錯誤只寫在事件檔
  grep -q '"type":"error"' "$events" && blocked "opencode 回報錯誤,細節在 EVENTS 檔"
  [ "$before" != "$(fingerprint "$dir")" ] || blocked "模型沒有改任何檔案"
}

case ${1:-} in
  check) [ $# -eq 2 ] || blocked "用法:check <工作目錄>"; check "$2" ;;
  run)   [ $# -eq 3 ] || blocked "用法:run <工作目錄> <派工單檔>"; launch "$2" "$3" ;;
  retry) [ $# -eq 4 ] || blocked "用法:retry <工作目錄> <回饋檔> <SESSION>"; launch "$2" "$3" "$4" ;;
  *) blocked "用法:local-model.sh check|run|retry ..." ;;
esac
