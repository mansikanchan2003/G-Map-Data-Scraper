#!/bin/sh
# Chat with DISHA's bridge to Claude CLI (23 Dec 2026). The chat answers most questions itself, from
# the project index, in milliseconds; a question it cannot settle waits in the app's queue
# (disha_chat_questions) for this loop, which runs on the server host (Claude CLI cannot run inside
# the container). Every 2 seconds it asks the app for waiting questions
# (`python -m src.services.disha_chat pending`, which is also the bridge's heartbeat: without one for
# 2 minutes the chat says Claude is not reachable), asks Claude each one's prompt, and hands the
# reply back (`... ingest <id>`). `pending --wait 50` waits inside the container for a question
# (checking each second), so one process starts a minute while nobody asks. The app checks the reply, records it against DISHA's Claude budget
# (claude_budget, and CHAT_CLAUDE_MAX_PER_DAY for the chat), caches it, and shows it.
#
# Each prompt is small: the question with emails and numbers taken out and the 8 most relevant
# entries of the project index (at most about 3,000 tokens), and Claude answers in one turn with
# Haiku by default (CHAT_CLAUDE_MODEL below), so a question costs a few thousand tokens.
#
# Runs from mansi's own crontab: started at boot, and once a minute as a fallback (the lock makes
# the extra starts exit at once while the loop runs):
#   @reboot   $HOME/AUTOGMAP/scripts/run_chat_bridge.sh >> $HOME/autogmap_chat_bridge.log 2>&1
#   * * * * * $HOME/AUTOGMAP/scripts/run_chat_bridge.sh >> $HOME/autogmap_chat_bridge.log 2>&1
# Claude runs with ASK_USER's own Claude CLI login (default mansi); run as root, the Claude step still
# runs as ASK_USER, so root never signs in. Claude may only answer: no tools (no shell, no files, no
# web), one turn, in an empty folder. One loop at a time.
#
# 25 Dec 2026: no chat question had ever been answered. The CLI ran with every built-in tool and the
# user's MCP servers still loaded (only some tools were disallowed, so about 37,000 tokens of tool
# definitions per call, two or three calls a day's budget), and with --max-turns 1 a reply that
# reached for a tool ends as error_max_turns; on any non-zero exit the bridge threw the CLI's output
# away and logged "answered" all the same. Now tools are off for real (--tools "", no MCP, no slash
# commands, no session file, a one-line system prompt: about 3,000 tokens a call), the CLI's own
# result is kept on a failure (subtype, exit code, a short stderr tail), and the log says per question
# whether it was answered and, if not, why (never the question or the answer).
set -u
ASK_USER="${ASK_USER:-mansi}"
CONTAINER="${ASK_CONTAINER:-autogmap-backend-1}"
POLL="${CHAT_BRIDGE_POLL:-2}"
MODEL="${CHAT_CLAUDE_MODEL:-haiku}"
case "$MODEL" in *[!A-Za-z0-9._-]*) echo "CHAT_CLAUDE_MODEL must be a plain model name"; exit 1;; esac
export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
# Where ASK_USER's claude is: cron's PATH does not hold npm's or nvm's folders.
CLAUDE_PATHS='$HOME/.local/bin:$HOME/.npm-global/bin:$HOME/.claude/local:$HOME/bin:/usr/local/bin:/usr/bin:/bin'
exec 9>"${TMPDIR:-/tmp}/autogmap_chat_bridge.lock"
flock -n 9 || exit 0
# 25 Dec 2026: the loop ran the 23 Dec version of this file for two days. A deploy replaces the file,
# but a running loop keeps the code it started with, and the lock makes cron's per-minute start exit
# at once. So remember this file's checksum and stop when a deploy changes it: cron starts the new
# version within a minute.
self=$(readlink -f "$0" 2>/dev/null || echo "$0")
self_sum=$(md5sum < "$self" 2>/dev/null)

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
# A kill must stop the loop: the trap used to only clean up, so the loop ran on without its folder,
# dying later on an error or, if killed during its pause, looping for good while holding the lock.
trap 'exit 130' INT
trap 'exit 143' TERM

find_claude='
  export PATH="'"$CLAUDE_PATHS"':$PATH"
  for n in $HOME/.nvm/versions/node/*/bin; do [ -x "$n/claude" ] && PATH="$PATH:$n"; done
'
# Claude answers in one reply with no tools at all: --tools "" (no built-in tool), --strict-mcp-config
# (none of the user's MCP servers), --disallowedTools kept as a second lock. --max-turns 2 leaves
# room for the reply after a refused tool call (it is accepted though `claude --help` does not list it).
ask_claude_modern=$find_claude'
  d=$(mktemp -d); cd "$d" || exit 1
  claude -p --output-format json --max-turns 2 --model '"$MODEL"' \
    --tools "" --strict-mcp-config --disable-slash-commands --no-session-persistence \
    --system-prompt "You answer the DISHA team'"'"'s questions in one reply. You have no tools. Reply with JSON only, exactly as the user'"'"'s message asks." \
    --disallowedTools "Bash Edit Write MultiEdit NotebookEdit Read Glob Grep WebFetch WebSearch Task Agent TodoWrite" \
    2> "$d.err"
  s=$?; cd /; tail -c 300 "$d.err" > "$d.tail" 2>/dev/null; cat "$d.tail" >&2; rm -rf "$d" "$d.err" "$d.tail"; exit $s
'
as_user() {   # as_user <script>: runs it as ASK_USER (stdin and stdout passed through)
  if [ "$(id -un)" = "$ASK_USER" ]; then sh -c "$1"; else sudo -u "$ASK_USER" -H sh -c "$1"; fi
}
ver=$(as_user "$find_claude"'
  command -v claude >/dev/null 2>&1 && echo "$(command -v claude) $(claude --version 2>&1 | head -1)" || echo "NOT FOUND"' < /dev/null 2>&1)
# An older claude CLI may not know the switches above: then run with the old ones (tools refused by
# --disallowedTools, which works everywhere) rather than failing every question.
ask_claude_legacy=$find_claude'
  d=$(mktemp -d); cd "$d" || exit 1
  claude -p --output-format json --max-turns 2 --model '"$MODEL"' \
    --disallowedTools "Bash Edit Write MultiEdit NotebookEdit Read Glob Grep WebFetch WebSearch Task Agent TodoWrite" \
    2> "$d.err"
  s=$?; cd /; tail -c 300 "$d.err" > "$d.tail" 2>/dev/null; cat "$d.tail" >&2; rm -rf "$d" "$d.err" "$d.tail"; exit $s
'
cli_help=$(as_user "$find_claude"'
  claude --help 2>&1' < /dev/null 2>/dev/null)
flags=modern
for f in --tools --strict-mcp-config --disable-slash-commands --no-session-persistence --system-prompt; do
  printf '%s' "$cli_help" | grep -qE -- "(^|[[:space:],])$f([[:space:],=]|\$)" || flags=legacy
done
if [ "$flags" = modern ]; then ask_claude=$ask_claude_modern; else ask_claude=$ask_claude_legacy; fi
echo "$(date '+%F %T') chat bridge started (claude: $ver, model $MODEL, flags $flags)"
while :; do
  if [ "$(md5sum < "$self" 2>/dev/null)" != "$self_sum" ]; then
    echo "$(date '+%F %T') chat bridge stopping: a deploy changed this script (cron starts the new one within a minute)"
    exit 0
  fi
  # docker exec, not docker compose: compose reads .env, which only root may read.
  if ! docker exec -i "$CONTAINER" python -m src.services.disha_chat pending --wait 50 < /dev/null > "$work/pending.json"; then
    sleep 10; continue   # the app is restarting (a deploy): try again shortly
  fi
  if [ "$(cat "$work/pending.json")" != "[]" ]; then
    # One line per question: its id, then its prompt (JSON-escaped), read with python3 on the host.
    python3 -c 'import json,sys; [print(q["id"]+"\t"+json.dumps(q["prompt"])) for q in json.load(open(sys.argv[1]))]' \
      "$work/pending.json" > "$work/list.tsv" || : > "$work/list.tsv"
    while IFS="$(printf '\t')" read -r id prompt; do
      printf '%s' "$prompt" | python3 -c 'import json,sys; sys.stdout.write(json.loads(sys.stdin.read()))' > "$work/prompt.txt"
      as_user "$ask_claude" < "$work/prompt.txt" > "$work/answer.json" 2> "$work/err.txt"
      code=$?
      if [ "$code" -ne 0 ]; then
        # Keep the CLI's own result when it printed one (error_max_turns, is_error ...); otherwise say
        # how it ended: its exit code and the end of what it wrote to stderr (no prompt is in there).
        python3 - "$work/answer.json" "$work/err.txt" "$code" <<'PY' || echo '{"is_error": true, "subtype": "cli_exit", "result": ""}' > "$work/answer.json"
import json, sys
out, err, code = sys.argv[1], sys.argv[2], sys.argv[3]
text = open(out, errors="replace").read().strip()
try:
    o = json.loads(text)
    if isinstance(o, dict) and o.get("type") == "result":
        o.setdefault("is_error", True)
        o["exit_code"] = int(code)
        json.dump(o, open(out, "w"))
        sys.exit(0)
except ValueError:
    pass
tail = open(err, errors="replace").read()[-300:]
json.dump({"is_error": True, "subtype": "cli_exit_" + code, "result": tail}, open(out, "w"))
PY
      fi
      res=$(docker exec -i "$CONTAINER" python -m src.services.disha_chat ingest "$id" < "$work/answer.json" 2>&1 | tail -1)
      echo "$(date '+%F %T') $id exit=$code $(printf '%s' "$res" | python3 -c 'import json,sys
try:
    r = json.loads(sys.stdin.read()); print("answered" if r.get("ok") else "FAILED reason=%s subtype=%s detail=%s" % (r.get("reason"), r.get("subtype", ""), r.get("detail", "")))
except ValueError:
    print("ingest did not reply")')"
    done < "$work/list.tsv"
  fi
  sleep "$POLL"
done
