"""Check a database moved by move.sh through the ported app's API: counts, search and new entries.

Expects the data from seed.py, moved by move.sh, and the ported Miniflux running on it:

    DATABASE_URL='postgresql://root@127.0.0.1:26257/miniflux_moved?sslmode=disable' \
      LISTEN_ADDR=127.0.0.1:8082 FETCHER_ALLOW_PRIVATE_NETWORKS=1 POLLING_FREQUENCY=1440 ./miniflux/miniflux &
    python3 molt/check.py
"""
import importlib.util, json, os, sys, threading, time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

here = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("seed", os.path.join(here, "seed.py"))
seed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(seed)
seed.BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8082"
users = {"admin": seed.auth("admin", "test123"), "reader": seed.auth("reader", "test1234")}

for u, who in users.items():
    counts = {s: seed.api("GET", f"/v1/entries?status={s}&limit=1", who=who)["total"] for s in ("unread", "read")}
    starred = seed.api("GET", "/v1/entries?starred=true&limit=1", who=who)["total"]
    feeds = len(seed.api("GET", "/v1/feeds", who=who))
    print(f"{u}: {feeds} feeds, {counts['unread']} unread, {counts['read']} read, {starred} starred")

hits = seed.api("GET", "/v1/entries?search=4.17.1", who=users["admin"])
print("search 4.17.1:", hits["total"], [e["title"] for e in hits["entries"]])
print("search 'the':", seed.api("GET", "/v1/entries?search=the", who=users["admin"])["total"])
print("search 'café notes':", seed.api("GET", "/v1/entries?search=caf%C3%A9%20notes&limit=1", who=users["admin"])["total"])

before = max(e["id"] for e in seed.api("GET", "/v1/entries?order=id&direction=desc&limit=1", who=users["admin"])["entries"])
seed.write_feeds(5)


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


server = ThreadingHTTPServer(("127.0.0.1", 8091), partial(Quiet, directory=seed.ROOT))
threading.Thread(target=server.serve_forever, daemon=True).start()
feed_id = seed.api("GET", "/v1/feeds", who=users["admin"])[0]["id"]
seed.api("PUT", f"/v1/feeds/{feed_id}/refresh", who=users["admin"])
server.shutdown()
new = [e for e in seed.api("GET", f"/v1/feeds/{feed_id}/entries?order=id&direction=desc&limit=10", who=users["admin"])["entries"] if e["id"] > before]
print(f"refresh after the move: {len(new)} new entries, ids {min(e['id'] for e in new) if new else '-'}..{max(e['id'] for e in new) if new else '-'} (highest copied id {before})")
