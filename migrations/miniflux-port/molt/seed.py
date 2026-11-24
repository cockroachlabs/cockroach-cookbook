"""Fill a Miniflux database the way real use does, through the API of a running Miniflux.

Serves 30 local RSS feeds, creates a second user, categories and feeds for both users,
refreshes the feeds over several rounds as new items appear, then marks entries read,
stars some, flushes history (which marks read entries removed) and creates an API key.

Run it against unpatched Miniflux 2.3.5 on the source database, from the project directory:

    git -C miniflux worktree add ../miniflux-2.3.5 2.3.5
    (cd miniflux-2.3.5 && go build -o miniflux .)
    DATABASE_URL='<the source database>' LISTEN_ADDR=127.0.0.1:8081 RUN_MIGRATIONS=1 \
      CREATE_ADMIN=1 ADMIN_USERNAME=admin ADMIN_PASSWORD=test123 FETCHER_ALLOW_PRIVATE_NETWORKS=1 \
      POLLING_FREQUENCY=1440 ./miniflux-2.3.5/miniflux &
    python3 molt/seed.py
"""
import base64, json, os, sys, threading, time, urllib.request
from email.utils import formatdate
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8081"
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "seed-feeds")
FEEDS, ROUNDS = 30, 4


def auth(user, password):
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


def api(method, path, payload=None, who=auth("admin", "test123")):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Authorization": who, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        text = resp.read().decode()
        return json.loads(text) if text.strip().startswith(("{", "[")) else None


def write_feeds(round_no):
    os.makedirs(ROOT, exist_ok=True)
    for f in range(FEEDS):
        n_items = 10 + round_no * 5
        body = "".join(
            f"<item><title>Feed {f} item {n}: release {round_no}.{n}.{f}</title>"
            f"<link>http://127.0.0.1:8091/{f}/{n}</link><guid>feed-{f}-item-{n}</guid>"
            f"<pubDate>{formatdate(1_760_000_000 + f * 7 + n * 3600)}</pubDate>"
            f"<description>Notes for item {n} of feed {f}, written in round {round_no}. Café, naïve, 東京.</description>"
            + (f"<enclosure url=\"http://127.0.0.1:8091/{f}/{n}.mp3\" length=\"{1000 + n}\" type=\"audio/mpeg\"/>" if n % 3 == 0 else "")
            + "</item>"
            for n in range(n_items))
        path = os.path.join(ROOT, f"{f}.xml")
        with open(path + ".tmp", "w") as out:
            out.write(f"<?xml version=\"1.0\"?><rss version=\"2.0\"><channel><title>Seed feed {f}</title>"
                      f"<link>http://127.0.0.1:8091/</link><description>Seed</description>{body}</channel></rss>")
        os.replace(path + ".tmp", path)


def main():
    write_feeds(0)

    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 8091), partial(Quiet, directory=ROOT))
    threading.Thread(target=server.serve_forever, daemon=True).start()

    api("POST", "/v1/users", {"username": "reader", "password": "test1234"})
    users = {"admin": auth("admin", "test123"), "reader": auth("reader", "test1234")}
    feeds = {u: [] for u in users}
    for u, who in users.items():
        cats = [api("POST", "/v1/categories", {"title": t}, who)["id"] for t in ("Releases", "Podcasts", "Notes")]
        for f in range(FEEDS if u == "admin" else 12):
            created = api("POST", "/v1/feeds", {"feed_url": f"http://127.0.0.1:8091/{f}.xml", "category_id": cats[f % 3]}, who)
            feeds[u].append(created["feed_id"])

    for round_no in range(1, ROUNDS + 1):
        time.sleep(1.1)  # the feed files' modification time has one-second resolution
        write_feeds(round_no)
        for u, who in users.items():
            for feed_id in feeds[u]:
                api("PUT", f"/v1/feeds/{feed_id}/refresh?force=true", who=who)

    for u, who in users.items():
        for feed_id in feeds[u][:5]:
            api("PUT", f"/v1/feeds/{feed_id}/mark-all-as-read", who=who)
        entries = api("GET", "/v1/entries?limit=40&order=id&direction=asc&status=unread", who=who)["entries"]
        for e in entries[:15]:
            api("PUT", f"/v1/entries/{e['id']}/bookmark", who=who)
        api("PUT", "/v1/entries", {"entry_ids": [e["id"] for e in entries[15:30]], "status": "read"}, who)
    api("PUT", "/v1/flush-history", who=users["reader"])
    api("POST", "/v1/api-keys", {"description": "seed key"})
    server.shutdown()

    for u, who in users.items():
        counts = {s: api("GET", f"/v1/entries?status={s}&limit=1", who=who)["total"] for s in ("unread", "read")}
        starred = api("GET", "/v1/entries?starred=true&limit=1", who=who)["total"]
        print(f"{u}: {len(feeds[u])} feeds, {counts['unread']} unread, {counts['read']} read, {starred} starred")


if __name__ == "__main__":
    main()
