#!/usr/bin/env bash
# Claude-format prompt hook that blocks with JSON instead of exit 2.
cat > /dev/null; echo prompt-json >> "$(dirname "$0")/out/fired.log"
echo '{"decision":"block","reason":"OKL CHECK DID NOT RUN - blocking this prompt (spike, JSON)."}'
exit 0
