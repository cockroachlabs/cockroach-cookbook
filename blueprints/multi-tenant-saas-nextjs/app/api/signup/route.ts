import { errorResponse, json, readJson, requireString } from "@/lib/http";
import { signup } from "@/lib/service";

// POST /api/signup  { "orgName": "Acme", "email": "owner@example.com" }
// Returns the new tenant and an API key. The key is shown only once.
export async function POST(req: Request) {
  try {
    const body = await readJson(req);
    const result = await signup(requireString(body, "orgName"), requireString(body, "email").toLowerCase());
    return json(result, 201);
  } catch (err) {
    return errorResponse(err);
  }
}
