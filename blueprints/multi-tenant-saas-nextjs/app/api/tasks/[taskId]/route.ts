import { json, readJson, requireString, route } from "@/lib/http";
import { updateTaskStatus } from "@/lib/service";

type Params = { taskId: string };

// PATCH /api/tasks/:taskId  { "status": "doing" }
export const PATCH = route<Params>(async (req, caller, { taskId }) => {
  const body = await readJson(req);
  return json(await updateTaskStatus(caller, taskId, requireString(body, "status")));
});
