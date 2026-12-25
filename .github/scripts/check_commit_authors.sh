#!/usr/bin/env bash
# Exit 1 if any commit in <base>..<head> credits Claude as an author, committer or co-author.
set -euo pipefail

failed=0
commits=$(git rev-list "$1..$2")
for commit in $commits; do
  credits=$(git show -s --format='Author: %an <%ae>%nCommitter: %cn <%ce>%n%B' "$commit" |
    grep -iE '^(author|committer|co-authored-by):.*(claude|anthropic)' || true)
  if [ -n "$credits" ]; then
    echo "Commit $commit credits Claude:"
    echo "$credits"
    failed=1
  fi
done
exit "$failed"
