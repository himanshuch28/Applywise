// GET ?folder=&name= : serve a stored PDF or PNG to the logged-in user only.
import { isAuthed, redis, send, validFolder } from "./_lib.js";

export default async function handler(req, res) {
  if (!isAuthed(req)) return send(res, 401, { error: "login" });
  const u = new URL(req.url, "http://x");
  const folder = u.searchParams.get("folder"), name = u.searchParams.get("name");
  if (!validFolder(folder) || !name || name.includes("/") || !/\.(pdf|png)$/i.test(name))
    return send(res, 400, { error: "bad request" });
  const b64 = await redis("GET", `pdf:${folder}:${name}`);
  if (!b64) return send(res, 404, { error: "not found" });
  const buf = Buffer.from(b64, "base64");
  res.statusCode = 200;
  res.setHeader("Content-Type", /\.png$/i.test(name) ? "image/png" : "application/pdf");
  res.setHeader("Content-Disposition", `inline; filename="${name.replace(/"/g, "")}"`);
  res.setHeader("Cache-Control", "private, no-store");
  res.end(buf);
}
