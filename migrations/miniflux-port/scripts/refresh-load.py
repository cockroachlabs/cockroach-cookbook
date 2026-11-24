"""Concurrent feed-refresh load against a local Miniflux, counting CockroachDB retry errors.

Serves FEEDS RSS feeds from a local HTTP server, adds items to every feed each round, and runs
16 threads refreshing feeds (the size of Miniflux's worker pool; some refreshes forced, which
rewrites existing entries) alongside threads that mark entries read, mark feeds read and flush
history. Prints HTTP status counts and the change in CockroachDB's transaction restart metrics.
"""
import base64, collections, json, os, random, re, sys, threading, time, urllib.request
from email.utils import formatdate
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from functools import partial

MINIFLUX = "http://127.0.0.1:8080"
CRDB_VARS = "http://localhost:8089/_status/vars"
FEEDS, ITEMS_PER_ROUND, SECONDS = int(os.environ.get("FEEDS", 40)), 5, int(os.environ.get("SECONDS", 90))
ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "refresh-load-feeds")
AUTH = "Basic " + base64.b64encode(b"admin:test123").decode()
status = collections.Counter()
errors = collections.Counter()
lock = threading.Lock()
items = {f: [] for f in range(FEEDS)}


def write_feeds(round_no):
    os.makedirs(ROOT, exist_ok=True)
    for f in range(FEEDS):
        for _ in range(ITEMS_PER_ROUND):
            n = len(items[f])
            items[f].append(n)
        body = "".join(
            f"<item><title>Feed {f} item {n}</title><link>http://127.0.0.1:8090/{f}/{n}</link>"
            f"<guid>feed-{f}-item-{n}</guid><pubDate>{formatdate(1_700_000_000 + n * 60)}</pubDate>"
            f"<description>Round {round_no} text for item {n}</description>"
            f"<enclosure url=\"http://127.0.0.1:8090/{f}/{n}.mp3\" length=\"1\" type=\"audio/mpeg\"/></item>"
            for n in items[f][-50:])
        path = os.path.join(ROOT, f"{f}.xml")
        with open(path + ".tmp", "w") as out:
            out.write(f"<?xml version=\"1.0\"?><rss version=\"2.0\"><channel><title>Load feed {f}</title>"
                      f"<link>http://127.0.0.1:8090/</link><description>x</description>{body}</channel></rss>")
        os.replace(path + ".tmp", path)


def api(method, path, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(MINIFLUX + path, data=data, method=method,
                                 headers={"Authorization": AUTH, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            code, text = resp.status, resp.read().decode()
    except urllib.error.HTTPError as e:
        code, text = e.code, e.read().decode()
    with lock:
        status[f"{method} {re.sub(r'/[0-9]+', '/N', path.split('?')[0])} {code}"] += 1
        if code >= 500:
            errors[text[:200]] += 1
    return code, text


def restarts():
    with urllib.request.urlopen(CRDB_VARS) as resp:
        text = resp.read().decode()
    out = {}
    for line in text.splitlines():
        m = re.match(r"^(txn_restarts\w*|txn_aborts|sql_txn_abort_count|txn_commits)\{[^}]*\} ([0-9.e+]+)$", line)
        if m:
            out[m.group(1)] = out.get(m.group(1), 0) + float(m.group(2))
    return out


def main():
    write_feeds(0)
    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 8090), partial(Quiet, directory=ROOT))
    threading.Thread(target=server.serve_forever, daemon=True).start()

    _, cats = api("GET", "/v1/categories")
    category = json.loads(cats)[0]["id"]
    feed_ids = []
    for f in range(FEEDS):
        code, text = api("POST", "/v1/feeds", {"feed_url": f"http://127.0.0.1:8090/{f}.xml", "category_id": category})
        if code == 201:
            feed_ids.append(json.loads(text)["feed_id"])
    print(f"created {len(feed_ids)} feeds", flush=True)

    before = restarts()
    stop = time.time() + SECONDS

    def refresher():
        while time.time() < stop:
            force = "?force=true" if random.random() < 0.3 else ""
            api("PUT", f"/v1/feeds/{random.choice(feed_ids)}/refresh{force}")

    def reader():
        while time.time() < stop:
            r = random.random()
            if r < 0.5:
                _, text = api("GET", "/v1/entries?status=unread&limit=50&order=id&direction=desc")
                ids = [e["id"] for e in json.loads(text).get("entries", [])] if text.startswith("{") else []
                if ids:
                    api("PUT", "/v1/entries", {"entry_ids": random.sample(ids, min(10, len(ids))), "status": "read"})
            elif r < 0.9:
                api("PUT", f"/v1/feeds/{random.choice(feed_ids)}/mark-all-as-read")
            else:
                api("PUT", "/v1/flush-history")

    threads = [threading.Thread(target=refresher) for _ in range(16)] + [threading.Thread(target=reader) for _ in range(4)]
    for t in threads:
        t.start()
    round_no = 0
    while time.time() < stop:
        time.sleep(2)
        round_no += 1
        write_feeds(round_no)
    for t in threads:
        t.join()
    after = restarts()
    server.shutdown()

    print(f"rounds {round_no}, seconds {SECONDS}")
    for k, v in sorted(status.items()):
        print(f"  {v:6d}  {k}")
    print("server errors:" if errors else "server errors: none")
    for k, v in errors.most_common(10):
        print(f"  {v:6d}  {k}")
    print("CockroachDB metric changes:")
    for k in sorted(after):
        print(f"  {after[k] - before.get(k, 0):8.0f}  {k}")


if __name__ == "__main__":
    main()
