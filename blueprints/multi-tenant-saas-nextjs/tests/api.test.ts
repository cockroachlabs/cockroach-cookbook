import { afterAll, describe, expect, it } from "vitest";
import { prisma } from "@/lib/db";
import { POST as signupRoute } from "@/app/api/signup/route";
import { GET as listProjects, POST as createProject } from "@/app/api/projects/route";
import { GET as listTasks, POST as createTask } from "@/app/api/projects/[projectId]/tasks/route";
import { PATCH as patchTask } from "@/app/api/tasks/[taskId]/route";

afterAll(() => prisma.$disconnect());

const unique = () => Math.random().toString(36).slice(2, 10);

function request(method: string, body?: unknown, key?: string): Request {
  return new Request("http://localhost/api", {
    method,
    headers: { "content-type": "application/json", ...(key ? { authorization: `Bearer ${key}` } : {}) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

const params = <P>(p: P) => ({ params: Promise.resolve(p) });

async function signupKey(): Promise<string> {
  const res = await signupRoute(request("POST", { orgName: `Org ${unique()}`, email: `${unique()}@example.com` }));
  expect(res.status).toBe(201);
  return (await res.json()).apiKey;
}

describe("HTTP API", () => {
  it("rejects a request without a valid API key", async () => {
    expect((await listProjects(request("GET"), params({}))).status).toBe(401);
    expect((await listProjects(request("GET", undefined, "sk_" + "x".repeat(32)), params({}))).status).toBe(401);
  });

  it("runs the whole flow for one tenant and hides it from another", async () => {
    const keyA = await signupKey();
    const keyB = await signupKey();

    const created = await createProject(request("POST", { name: "Roadmap" }, keyA), params({}));
    expect(created.status).toBe(201);
    const project = await created.json();

    const task = await (await createTask(request("POST", { title: "Write the spec" }, keyA), params({ projectId: project.id }))).json();
    const patched = await patchTask(request("PATCH", { status: "doing" }, keyA), params({ taskId: task.id }));
    expect(await patched.json()).toMatchObject({ status: "doing", version: 1 });

    expect(await (await listProjects(request("GET", undefined, keyB), params({}))).json()).toEqual([]);
    expect(await (await listTasks(request("GET", undefined, keyB), params({ projectId: project.id }))).json()).toEqual([]);
    expect((await patchTask(request("PATCH", { status: "done" }, keyB), params({ taskId: task.id }))).status).toBe(404);
    expect((await createTask(request("POST", { title: "Planted" }, keyB), params({ projectId: project.id }))).status).toBe(404);
  });

  it("maps validation and constraint errors to 4xx", async () => {
    const key = await signupKey();
    expect((await createProject(request("POST", {}, key), params({}))).status).toBe(400);
    await createProject(request("POST", { name: "Roadmap" }, key), params({}));
    expect((await createProject(request("POST", { name: "Roadmap" }, key), params({}))).status).toBe(409);
    expect((await createProject(request("POST", { name: "x".repeat(201) }, key), params({}))).status).toBe(400);
  });
});
