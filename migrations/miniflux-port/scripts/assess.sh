#!/bin/sh
# Assess Miniflux on CockroachDB the way the port started: run unpatched Miniflux 2.3.5's migrations on a
# fresh miniflux_assess database and print where they stop. With --replay, do it again after each commit on
# the cockroachdb branch until the migrations run to the end, so each change shows the failure it fixes.
# Builds in a temporary git worktree, so miniflux/ stays as it is.
# Drops and recreates miniflux_assess, so point it only at a database created for testing.
set -eu
cd "$(dirname "$0")/../miniflux"
HOST="${CRDB_HOST:-127.0.0.1:26257}"
# CRDB_SQL runs SQL on the node, for example "docker exec crdb ./cockroach sql --insecure" in CI.
CRDB_SQL="${CRDB_SQL:-cockroach sql --insecure --host=$HOST}"
REPLAY=0
[ "${1:-}" = "--replay" ] && REPLAY=1
WT="$(mktemp -d)"
trap 'git worktree remove --force "$WT" 2>/dev/null; rm -rf "$WT"' EXIT
git worktree add --quiet --detach "$WT" 2.3.5

# migrate prints "<label>  <result>" for the commit checked out in the worktree; it fails once they all run.
migrate() {
  (cd "$WT" && go build -o miniflux-assess .)
  $CRDB_SQL -e "DROP DATABASE IF EXISTS miniflux_assess CASCADE" -e "CREATE DATABASE miniflux_assess" >/dev/null 2>&1
  if out="$(DATABASE_URL="postgresql://root@$HOST/miniflux_assess?sslmode=disable" "$WT/miniflux-assess" -migrate 2>&1)"; then
    printf '%-62s  %s\n' "$1" "all migrations ran"
    return 1
  fi
  printf '%-62s  %s\n' "$1" "$(printf '%s\n' "$out" | grep -v 'Running database migrations' | tail -1)"
}

migrate "Miniflux 2.3.5" || exit 0
[ "$REPLAY" = 1 ] || exit 0
for c in $(git rev-list --reverse 2.3.5..cockroachdb); do
  git -C "$WT" checkout --quiet --detach "$c"
  migrate "+ $(git log -1 --format='%h %s' "$c" | cut -c1-60)" || break
done
