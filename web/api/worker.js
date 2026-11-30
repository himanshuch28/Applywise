// Endpoints for the Mac worker (Bearer WORKER_TOKEN). POST {op: claim|update|sync|overlays|delete}
import { activeDiscover, enqueue, getJSON, isWorker, pipeline, readBody, redis, send, setJSON, validFolder } from "./_lib.js";


export default async function handler(req, res) {
  if (!isWorker(req)) return send(res, 401, { error: "worker token" });
  if (req.method !== "POST") return send(res, 405, { error: "method" });
  const b = await readBody(req);
  await redis("SET", "worker:heartbeat", String(Date.now()));

  if (b.op === "claim") {
    const id = await redis("LPOP", "queue");
    if (!id) return send(res, 200, { job: null });
    const job = await getJSON(`job:${id}`);
    if (!job || job.status === "cancelled") return send(res, 200, { job: null });
    job.status = "running";
    job.started = Date.now();
    await setJSON(`job:${id}`, job);
    return send(res, 200, { job });
  }

  if (b.op === "update") {
    const job = await getJSON(`job:${b.id}`);
    if (!job) return send(res, 404, { error: "no job" });
    if (Array.isArray(b.progress) && b.progress.length) job.progress = [...job.progress, ...b.progress].slice(-60);
    if (b.status) job.status = b.status;
    if (b.folder && validFolder(b.folder)) job.folder = b.folder;
    if (b.status && b.status !== "running") job.ended = Date.now();
    await setJSON(`job:${b.id}`, job);
    return send(res, 200, { stop: !!job.stopRequested });
  }

  if (b.op === "sync") {
    const a = b.app;
    if (!a || !validFolder(a.folder)) return send(res, 400, { error: "bad app" });
    const cmds = [["SET", `app:${a.folder}`, JSON.stringify(a)], ["SADD", "apps", a.folder]];
    for (const [name, data] of Object.entries(b.pdfs || {})) {
      if (!name.includes("/") && /\.(pdf|png)$/i.test(name)) cmds.push(["SET", `pdf:${a.folder}:${name}`, data]);
    }
    await pipeline(cmds);
    return send(res, 200, { ok: true });
  }

  if (b.op === "chat") {
    if (!validFolder(b.folder)) return send(res, 400, { error: "bad folder" });
    const chat = await getJSON(`chat:${b.folder}`, []);
    chat.push({ role: "assistant", text: String(b.text || "").slice(0, 8000), ts: Date.now() });
    await setJSON(`chat:${b.folder}`, chat.slice(-100));
    return send(res, 200, { ok: true });
  }

  if (b.op === "enqueue") {
    if (b.kind !== "discover") return send(res, 400, { error: "bad kind" });
    return send(res, 200, (await activeDiscover()) || (await enqueue("discover", { by: "schedule" })));
  }

  if (b.op === "search") {
    if (b.set && typeof b.set === "object") {
      const cur = await getJSON("search");
      if (!cur || Number(b.set.updated || 0) > Number(cur.updated || 0)) await setJSON("search", b.set);
    }
    if (b.clearAdd) {
      const s = await getJSON("search");
      if (s && s.add_companies && s.add_companies.length) { s.add_companies = []; await setJSON("search", s); }
    }
    return send(res, 200, { search: await getJSON("search"), state: await getJSON("roles:state", {}) });
  }

  if (b.op === "roles") {
    if (!Array.isArray(b.roles)) return send(res, 400, { error: "bad roles" });
    await pipeline([["SET", "roles", JSON.stringify(b.roles.slice(0, 400))], ["SET", "roles:meta", JSON.stringify(b.meta || {})]]);
    return send(res, 200, { ok: true });
  }

  if (b.op === "delete") {
    if (!validFolder(b.folder)) return send(res, 400, { error: "bad folder" });
    await pipeline([["SREM", "apps", b.folder], ["DEL", `app:${b.folder}`], ["DEL", `overlay:${b.folder}`]]);
    return send(res, 200, { ok: true });
  }

  if (b.op === "overlays") {
    const folders = (await redis("SMEMBERS", "apps")) || [];
    const vals = await pipeline(folders.map((f) => ["GET", `overlay:${f}`]));
    const out = {};
    folders.forEach((f, i) => { if (vals[i]) out[f] = JSON.parse(vals[i]); });
    return send(res, 200, { overlays: out });
  }

  return send(res, 400, { error: "unknown op" });
}
