#!/usr/bin/env bash
# Claude-format prompt hook that fails closed the way okl's does: exit 2 with a reason on stderr.
cat > /dev/null; echo prompt >> "$(dirname "$0")/out/fired.log"
echo "OKL CHECK DID NOT RUN - blocking this prompt (spike)." >&2
exit 2
