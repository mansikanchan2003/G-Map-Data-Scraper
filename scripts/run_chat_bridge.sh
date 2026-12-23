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
set -u
ASK_USER="${ASK_USER:-mansi}"
CONTAINER="${ASK_CONTAINER:-autogmap-backend-1}"
POLL="${CHAT_BRIDGE_POLL:-2}"
MODEL="${CHAT_CLAUDE_MODEL:-haiku}"
case "$MODEL" in *[!A-Za-z0-9._-]*) echo "CHAT_CLAUDE_MODEL must be a plain model name"; exit 1;; esac
export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
exec 9>"${TMPDIR:-/tmp}/autogmap_chat_bridge.lock"
flock -n 9 || exit 0

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT INT TERM

ask_claude='
  export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
  d=$(mktemp -d); cd "$d" || exit 1
  claude -p --output-format json --max-turns 1 --model '"$MODEL"' \
    --disallowedTools "Bash Edit Write MultiEdit NotebookEdit Read Glob Grep WebFetch WebSearch Task TodoWrite"
  s=$?; cd / && rm -rf "$d"; exit $s
'
echo "$(date '+%F %T') chat bridge started"
while :; do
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
      if [ "$(id -un)" = "$ASK_USER" ]; then
        sh -c "$ask_claude" < "$work/prompt.txt" > "$work/answer.json" || echo '{"is_error": true, "result": ""}' > "$work/answer.json"
      else
        sudo -u "$ASK_USER" -H sh -c "$ask_claude" < "$work/prompt.txt" > "$work/answer.json" \
          || echo '{"is_error": true, "result": ""}' > "$work/answer.json"
      fi
      docker exec -i "$CONTAINER" python -m src.services.disha_chat ingest "$id" < "$work/answer.json" > /dev/null
      echo "$(date '+%F %T') answered $id"
    done < "$work/list.tsv"
  fi
  sleep "$POLL"
done
