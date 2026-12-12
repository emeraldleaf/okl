<!-- okl:copilot:start -->
<!-- okl-fingerprint: sha256:bb1ab1a19d8cf1c4cce810d80ea76567fa59a73bf1f3f39b469856c1ad622f99 -->
## Observed Knowledge Ledger

- Before starting a task, call the `okl_check` MCP tool with a concise task description.
- Before reading or editing files, call `okl_check` with those repository-relative paths.
- Follow the returned rules, gates, retractions, and verification instructions. A check
  that reports no matching lessons is different from a check that did not run.
- If `okl_check` is unavailable or reports that OKL is unreachable or refused, say so
  explicitly; do not treat the missing briefing as a clean check. Try the equivalent
  `okl check --task "..."` or `okl check --path ...` command before continuing.
- After completing the task, record a durable, reusable lesson with `okl_record` only
  when the work exposed new repository or cross-repository knowledge.
<!-- okl:copilot:end -->
