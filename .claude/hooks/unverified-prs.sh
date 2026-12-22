#!/usr/bin/env bash
# SessionStart hook: list merged PRs that have no `verified` / `verify-failed` label yet,
# so the orchestrator dispatches the verifier. Silent if gh is missing or not authenticated.
cd "${CLAUDE_PROJECT_DIR:-$(pwd)}" || exit 0
command -v gh >/dev/null 2>&1 || exit 0
gh auth status >/dev/null 2>&1 || { echo "Note: gh is not authenticated; automatic PR creation and post-merge verification are unavailable until 'gh auth login'."; exit 0; }
prs=$(gh pr list --state merged --base main --limit 20 \
  --json number,title,labels \
  --jq '.[] | select([.labels[].name] | index("verified") or index("verify-failed") | not) | "#\(.number) \(.title)"' 2>/dev/null)
if [ -n "$prs" ]; then
  echo "Merged PRs not yet verified (dispatch the verifier agent for each):"
  echo "$prs"
fi
