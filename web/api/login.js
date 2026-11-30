import { checkPassword, makeSession, readBody, send } from "./_lib.js";

export default async function handler(req, res) {
  if (req.method === "DELETE") {
    res.setHeader("Set-Cookie", "s=; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=0");
    return send(res, 200, { ok: true });
  }
  if (req.method !== "POST") return send(res, 405, { error: "method" });
  const { password } = await readBody(req);
  if (!checkPassword(password)) {
    await new Promise((r) => setTimeout(r, 800));
    return send(res, 401, { error: "Wrong password" });
  }
  res.setHeader("Set-Cookie", `s=${encodeURIComponent(makeSession())}; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=${30 * 24 * 3600}`);
  return send(res, 200, { ok: true });
}
