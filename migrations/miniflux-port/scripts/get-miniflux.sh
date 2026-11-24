#!/bin/sh
# Clone Miniflux 2.3.5 into ./miniflux and apply the CockroachDB patches as commits, one per change.
set -eu
cd "$(dirname "$0")/.."
TAG=2.3.5
COMMIT=faecfa2fac61a91f4f69550bb1afd506c4b51749
if [ ! -d miniflux ]; then
  git init --quiet miniflux
  git -C miniflux fetch --quiet --depth 1 https://github.com/miniflux/v2.git "refs/tags/$TAG:refs/tags/$TAG"
fi
cd miniflux
[ "$(git rev-parse "$TAG^{commit}")" = "$COMMIT" ] || { echo "tag $TAG is not $COMMIT"; exit 1; }
if git rev-parse --verify --quiet cockroachdb >/dev/null; then
  echo "miniflux/ already has the cockroachdb branch"; exit 0
fi
git checkout --quiet -b cockroachdb "$COMMIT"
git -c user.name="miniflux-port" -c user.email="miniflux-port@example.invalid" am --quiet --committer-date-is-author-date ../patches/*.patch
git log --oneline "$COMMIT"..HEAD
