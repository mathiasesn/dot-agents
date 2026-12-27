#!/usr/bin/env bash
# Usage: dump.sh <out-dir> <since YYYY-MM-DD> <owner/repo>...
# Dumps every PR you authored or reviewed since <since> to
# <out-dir>/<owner_repo>-<n>.txt and writes <out-dir>/index.tsv
# (owner/repo, number, role, author, state, title). PRs that fail to fetch are
# listed in <out-dir>/failed.txt and counted in the summary.
set -euo pipefail
out=$1 since=$2; shift 2
mkdir -p "$out"; : > "$out/index.tsv.tmp"; : > "$out/failed.txt.tmp"
me=$(gh api user -q .login)
for repo in "$@"; do
  for role in authored reviewed; do
    q="author:$me created:>=$since"; [ $role = reviewed ] && q="reviewed-by:$me -author:$me updated:>=$since"
    gh pr list -R "$repo" --state all --search "$q -author:app/dependabot" -L 1000 \
      --json number,title,state,author \
      -q '.[]|[.number,"'"$role"'",(.author.login // "ghost"),.state,.title]|@tsv' |
      while IFS= read -r line; do
        printf '%s\t%s\n' "$repo" "$line" >> "$out/index.tsv.tmp"
      done
  done
done
fetch() {  # fetch <repo> <n>: one PR's dump; a failure is recorded, never fatal
  local repo=$1 n=$2 ok=1
  {
    gh pr view "$n" -R "$repo" --json title,author,state,body,reviews,comments -q '"# \(.title) [\(.author.login)] \(.state)\n## BODY\n\(.body)\n## REVIEWS\n" + ([.reviews[]|select(.body!="")|"--- \(.author.login) \(.state) \(.submittedAt)\n\(.body)"]|join("\n")) + "\n## COMMENTS\n" + ([.comments[]|"--- \(.author.login) \(.createdAt)\n\(.body)"]|join("\n"))' || ok=0
    echo "## INLINE"
    gh api --paginate "repos/$repo/pulls/$n/comments" -q '.[]|"--- \(.user.login) \(.created_at) \(.path):\(.line // .original_line) reply_to=\(.in_reply_to_id // "")\n\(.body)"' || ok=0
    [ $ok = 1 ] || echo "## FETCH FAILED"
  } > "$out/${repo//\//_}-$n.txt" 2>&1
  [ $ok = 1 ] || echo "$repo#$n" >> "$out/failed.txt.tmp"
}
# From here the old PR files are overwritten, so the old index no longer describes them.
rm -f "$out/index.tsv" "$out/failed.txt"
while IFS=$'\t' read -r repo n _; do
  fetch "$repo" "$n" &
  while [ "$(jobs -r | wc -l)" -ge 8 ]; do wait -n || true; done
done < <(sort -u -k1,2 "$out/index.tsv.tmp")
wait || true
mv "$out/index.tsv.tmp" "$out/index.tsv"
mv "$out/failed.txt.tmp" "$out/failed.txt"
count=$(cut -f1,2 "$out/index.tsv" | sort -u | wc -l)
echo "me=$me prs=$count failed=$(wc -l < "$out/failed.txt")"
if [ "$count" -gt 0 ]; then wc -c "$out"/*.txt | sort -n | tail -3; fi
