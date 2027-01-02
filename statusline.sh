#!/bin/sh
input=$(cat)

GREEN=$(printf '\033[32m')
ORANGE=$(printf '\033[33m')
RED=$(printf '\033[31m')
WHITE=$(printf '\033[37m')
RESET=$(printf '\033[0m')

make_bar() {
  pct=$1
  filled=$(( pct / 10 ))
  empty=$(( 10 - filled ))
  if [ "$pct" -le 50 ]; then
    color="$GREEN"
  elif [ "$pct" -le 70 ]; then
    color="$ORANGE"
  else
    color="$RED"
  fi
  bar="${color}"
  i=0; while [ $i -lt $filled ]; do bar="${bar}▰"; i=$((i+1)); done
  bar="${bar}${WHITE}"
  i=0; while [ $i -lt $empty  ]; do bar="${bar}▱"; i=$((i+1)); done
  bar="${bar}${RESET}"
  printf "%s" "$bar"
}

parsed=$(printf '%s' "$input" | python -c "
import json, sys, re
try:
    d = json.load(sys.stdin)
except Exception:
    d = {}
ws = d.get('workspace', {}) or {}
cwd = ws.get('current_dir') or d.get('cwd') or ''
m = d.get('model', {}) or {}
model_name = (m.get('display_name') or m.get('name') or str(m)) if isinstance(m, dict) else str(m)
model_name = re.sub(r' \([^)]*context\)', '', model_name)
rl = d.get('rate_limits', {}) or {}
fh = rl.get('five_hour', {}) or {}
sd = rl.get('seven_day', {}) or {}
cw = d.get('context_window', {}) or {}
print(cwd)
print(model_name)
print(cw.get('used_percentage') or '')
print(fh.get('used_percentage') or '')
print(fh.get('resets_at') or '')
print(sd.get('used_percentage') or '')
print(sd.get('resets_at') or '')
" 2>/dev/null)

dir=$(printf '%s' "$parsed" | sed -n '1p')
model=$(printf '%s' "$parsed" | sed -n '2p')
ctx=$(printf '%s' "$parsed" | sed -n '3p')
five=$(printf '%s' "$parsed" | sed -n '4p')
five_reset=$(printf '%s' "$parsed" | sed -n '5p')
week=$(printf '%s' "$parsed" | sed -n '6p')

short_dir=$(basename "$dir" 2>/dev/null)
branch=$(git -C "$dir" rev-parse --abbrev-ref HEAD 2>/dev/null)

git_dirty=""
if [ -n "$dir" ] && git -C "$dir" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  changed=$(git -C "$dir" status --porcelain 2>/dev/null | wc -l | tr -d ' ')
  if [ "$changed" -gt 0 ] 2>/dev/null; then
    git_dirty="${changed} changed"
  fi
fi

parts=""

if [ -n "$short_dir" ]; then
  parts="$short_dir"
  if [ -n "$branch" ]; then
    parts="${parts} (${branch})"
  fi
fi

if [ -n "$model" ]; then
  [ -n "$parts" ] && parts="$parts | "
  parts="${parts}$model"
  if [ -n "$five_reset" ]; then
    parts="${parts} | $(date -d "@$five_reset" '+%H:%M' 2>/dev/null || date -r "$five_reset" '+%H:%M' 2>/dev/null)"
  fi
fi

if [ -n "$git_dirty" ]; then
  [ -n "$parts" ] && parts="$parts | "
  parts="${parts}${RED}${git_dirty}${RESET}"
fi

line2=""

if [ -n "$ctx" ]; then
  pct=$(printf '%.0f' "$ctx")
  line2="ctx: $(make_bar "$pct") ${pct}%"
fi

if [ -n "$five" ]; then
  [ -n "$line2" ] && line2="$line2 | "
  pct=$(printf '%.0f' "$five")
  line2="${line2}5h: $(make_bar "$pct") ${pct}%"
fi

if [ -n "$week" ]; then
  [ -n "$line2" ] && line2="$line2 | "
  pct=$(printf '%.0f' "$week")
  line2="${line2}7d: $(make_bar "$pct") ${pct}%"
fi

printf "%s" "$parts"
[ -n "$line2" ] && printf "\n%s" "$line2"
