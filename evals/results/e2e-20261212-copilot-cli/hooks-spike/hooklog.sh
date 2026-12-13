#!/usr/bin/env bash
# Spike logger: records which hook fired, its stdin, cwd, and the NAMES (not values) of
# agent-related env vars; answers with a marker so the transcript shows what reached the model.
ev="$1"; out=<scratch>/copilot-spike/out
input=$(cat)
{
  echo "=== $ev @ $(date +%H:%M:%S)"
  echo "cwd=$PWD"
  echo "CLAUDE_PROJECT_DIR=${CLAUDE_PROJECT_DIR-<unset>}"
  echo "envnames=$(env | cut -d= -f1 | grep -E 'COPILOT|CLAUDE|GITHUB|VSCODE' | sort | tr '\n' ' ')"
  echo "stdin=$input"
} >> "$out/hooks.log"
case "$ev" in
  sessionStart) echo '{"additionalContext":"SPIKE-WORD-SESSION is ALPINE"}' ;;
  userPromptSubmitted) echo '{"additionalContext":"SPIKE-WORD-PROMPT is BRAMBLE"}' ;;
  postToolUse) echo '{"additionalContext":"SPIKE-WORD-POSTTOOL is CINDER"}' ;;
  agentStop)
    if [[ ! -f "$out/stop-blocked" ]]; then touch "$out/stop-blocked"
      echo '{"decision":"block","reason":"Before you stop, write the word DAHLIA on a line of its own."}'
    fi ;;
  CLAUDE*-UserPromptSubmit) echo '{"hookSpecificOutput":{"hookEventName":"UserPromptSubmit","additionalContext":"ECHO-CLAUDE-PROMPT is EMBER"}}' ;;
  CLAUDE*-PostToolUse) echo '{"hookSpecificOutput":{"hookEventName":"PostToolUse","additionalContext":"ECHO-CLAUDE-READ is FERN"}}' ;;
esac
exit 0
