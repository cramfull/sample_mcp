#!/usr/bin/env bash
# SessionStart hook: inject the MEMORY.md entry index into Claude's context.
cd "${CLAUDE_PROJECT_DIR:-$(pwd)}" || exit 0
[ -f MEMORY.md ] || exit 0
entries=$(grep -E '^### M-[0-9]{4} ' MEMORY.md | grep -v 'M-0000')
echo "Project memory (MEMORY.md): search it before a task and on any error, e.g. grep -n -i \"<error code|keyword>\" MEMORY.md. Log non-trivial fixes there using its template."
if [ -n "$entries" ]; then
  echo "Known entries:"
  echo "$entries"
else
  echo "Known entries: none yet."
fi
