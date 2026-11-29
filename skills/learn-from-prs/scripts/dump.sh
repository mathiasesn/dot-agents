#!/usr/bin/env bash
# Usage: dump.sh <out-dir> <since YYYY-MM-DD> <owner/repo>...
# Dumps every PR you authored or reviewed since <since> to <out-dir>/<repo>-<n>.txt
# and writes <out-dir>/index.tsv (repo, number, role, author, state, title).
set -euo pipefail
out=$1 since=$2; shift 2
mkdir -p "$out"; : > "$out/index.tsv"
me=$(gh api user -q .login)
for repo in "$@"; do
  r=${repo#*/}
  for role in authored reviewed; do
    q="author:$me created:>=$since"; [ $role = reviewed ] && q="reviewed-by:$me -author:$me updated:>=$since"
    gh pr list -R "$repo" --state all --search "$q -author:app/dependabot" -L 200 \
      --json number,title,state,author -q ".[]|[\"$r\",.number,\"$role\",.author.login,.state,.title]|@tsv" >> "$out/index.tsv"
  done
done
while IFS=$'\t' read -r r n _; do
  repo=$(printf '%s\n' "$@" | grep "/$r$")
  {
    gh pr view "$n" -R "$repo" --json title,author,state,body,reviews,comments -q '"# \(.title) [\(.author.login)] \(.state)\n## BODY\n\(.body)\n## REVIEWS\n" + ([.reviews[]|select(.body!="")|"--- \(.author.login) \(.state) \(.submittedAt)\n\(.body)"]|join("\n")) + "\n## COMMENTS\n" + ([.comments[]|"--- \(.author.login) \(.createdAt)\n\(.body)"]|join("\n"))'
    echo "## INLINE"
    gh api --paginate "repos/$repo/pulls/$n/comments" -q '.[]|"--- \(.user.login) \(.created_at) \(.path):\(.line // .original_line) reply_to=\(.in_reply_to_id // "")\n\(.body)"'
  } > "$out/$r-$n.txt" 2>&1 &
  while [ "$(jobs -r | wc -l)" -ge 8 ]; do wait -n; done
done < <(sort -u -k1,2 "$out/index.tsv")
wait
echo "me=$me prs=$(cut -f1,2 "$out/index.tsv" | sort -u | wc -l)"; wc -c "$out"/*.txt | sort -n | tail -3
