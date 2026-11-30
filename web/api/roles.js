// GET: suggested roles from the daily finder, your decisions on them, and the search profile.
import { getJSON, isAuthed, send } from "./_lib.js";

export default async function handler(req, res) {
  if (!isAuthed(req)) return send(res, 401, { error: "login" });
  const [roles, meta, state, search] = await Promise.all([
    getJSON("roles", []), getJSON("roles:meta", {}), getJSON("roles:state", {}), getJSON("search", null),
  ]);
  return send(res, 200, { roles, meta, state, search });
}
