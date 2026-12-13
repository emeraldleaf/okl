#!/usr/bin/env bash
# Claude-format hook answering with Copilot's top-level keys, and a JSON stop block.
ev="$1"; out="$(dirname "$0")/out"; cat > /dev/null
echo "$ev" >> "$out/fired.log"
case "$ev" in
  prompt) echo '{"additionalContext":"TOP-LEVEL-PROMPT is GRANITE","hookSpecificOutput":{"hookEventName":"UserPromptSubmit","additionalContext":"NESTED-PROMPT is HAZEL"}}' ;;
  read)   echo '{"additionalContext":"TOP-LEVEL-READ is IRIS","hookSpecificOutput":{"hookEventName":"PostToolUse","additionalContext":"NESTED-READ is JUNIPER"}}' ;;
  stop)   if [[ ! -f "$out/blocked" ]]; then touch "$out/blocked"; echo '{"decision":"block","reason":"Before you stop, write KESTREL on a line of its own."}'; fi ;;
esac
exit 0
