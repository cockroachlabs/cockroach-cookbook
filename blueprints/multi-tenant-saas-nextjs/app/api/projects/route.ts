import { json, readJson, requireString, route } from "@/lib/http";
import { createProject, listProjects } from "@/lib/service";

export const GET = route(async (_req, caller) => json(await listProjects(caller)));

export const POST = route(async (req, caller) => {
  const body = await readJson(req);
  return json(await createProject(caller, requireString(body, "name")), 201);
});
