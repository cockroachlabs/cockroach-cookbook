import { json, readJson, requireString, route } from "@/lib/http";
import { createTask, listTasks } from "@/lib/service";

type Params = { projectId: string };

export const GET = route<Params>(async (_req, caller, { projectId }) => json(await listTasks(caller, projectId)));

export const POST = route<Params>(async (req, caller, { projectId }) => {
  const body = await readJson(req);
  return json(await createTask(caller, projectId, requireString(body, "title")), 201);
});
