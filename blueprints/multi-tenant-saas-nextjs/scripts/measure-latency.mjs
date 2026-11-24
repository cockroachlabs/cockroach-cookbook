// Time the API's requests against one or more running copies of the app, and print the
// median of each as a Markdown table. Pass each server as label=url:
//
//   node scripts/measure-latency.mjs us-east1=http://localhost:3001 us-west1=http://localhost:3002
//
// Each copy should talk to the database through a node in the region it is labelled with.
const servers = process.argv.slice(2).map((arg) => {
  const [label, url] = arg.split("=");
  if (!label || !url) throw new Error(`expected label=url, got ${arg}`);
  return { label, url: url.replace(/\/$/, "") };
});
if (servers.length === 0) throw new Error("usage: node scripts/measure-latency.mjs label=url [label=url ...]");
const RUNS = Number(process.env.RUNS ?? 9);

async function call(base, method, path, body, key) {
  const res = await fetch(base + path, {
    method,
    headers: { "content-type": "application/json", ...(key ? { authorization: `Bearer ${key}` } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) throw new Error(`${method} ${path}: ${res.status} ${await res.text()}`);
  return res.json();
}

async function median(fn) {
  const times = [];
  for (let i = 0; i < RUNS; i++) {
    const start = performance.now();
    await fn(i);
    times.push(performance.now() - start);
  }
  times.sort((a, b) => a - b);
  return Math.round(times[Math.floor(times.length / 2)]);
}

const id = () => Math.random().toString(36).slice(2, 10);
const rows = [];
for (const { label, url } of servers) {
  const { apiKey } = await call(url, "POST", "/api/signup", { orgName: `Latency ${id()}`, email: `owner-${id()}@example.com` });
  const project = await call(url, "POST", "/api/projects", { name: `Warm-up ${id()}` }, apiKey);
  const task = await call(url, "POST", `/api/projects/${project.id}/tasks`, { title: "Warm-up" }, apiKey);
  const statuses = ["doing", "done", "todo"];
  rows.push([
    label,
    await median(() => call(url, "POST", "/api/signup", { orgName: `Latency ${id()}`, email: `owner-${id()}@example.com` })),
    await median(() => call(url, "POST", "/api/projects", { name: `Project ${id()}` }, apiKey)),
    await median(() => call(url, "GET", "/api/projects", null, apiKey)),
    await median(() => call(url, "POST", `/api/projects/${project.id}/tasks`, { title: `Task ${id()}` }, apiKey)),
    await median((i) => call(url, "PATCH", `/api/tasks/${task.id}`, { status: statuses[i % 3] }, apiKey)),
    await median(() => call(url, "GET", `/api/projects/${project.id}/tasks`, null, apiKey)),
  ]);
}

console.log(`Median of ${RUNS} requests, in ms:\n`);
console.log("| App server in | Sign up | Create project | List projects | Create task | Update task | List tasks |");
console.log("|---|---|---|---|---|---|---|");
for (const row of rows) console.log(`| ${row.join(" | ")} |`);
