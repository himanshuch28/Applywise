// POST {action, ...}: queue work for the Mac worker, or record edits made in the web UI.
import { activeDiscover, enqueue, getJSON, isAuthed, readBody, redis, send, setJSON, validFolder } from "./_lib.js";

const STATUSES = ["drafted", "filled", "applied", "outreach_sent", "interviewing", "rejected", "offer"];

export default async function handler(req, res) {
  if (!isAuthed(req)) return send(res, 401, { error: "login" });
  if (req.method !== "POST") return send(res, 405, { error: "method" });
  const b = await readBody(req);
  const { action } = b;

  if (action === "run") {
    const input = String(b.input || "").trim();
    if (!input) return send(res, 400, { error: "Paste a job link or description" });
    if (input.length > 60000) return send(res, 400, { error: "Too long" });
    return send(res, 200, await enqueue("new", { input }));
  }

  if (action === "discover") {
    const running = await activeDiscover();
    if (running) return send(res, 200, running);
    return send(res, 200, await enqueue("discover", { by: "you" }));
  }

  if (action === "role") {
    const id = String(b.id || "");
    if (!id || id.length > 300) return send(res, 400, { error: "Bad role" });
    const st = await getJSON("roles:state", {});
    if (b.state === "build") {
      const roles = await getJSON("roles", []);
      const r = roles.find((x) => x.id === id);
      if (!r) return send(res, 404, { error: "Role not found" });
      const job = await enqueue("new", { input: r.url, role: id });
      st[id] = { state: "building", job: job.id, ts: Date.now() };
      await setJSON("roles:state", st);
      return send(res, 200, job);
    }
    if (b.state === "dismissed") st[id] = { state: "dismissed", reason: String(b.reason || "").slice(0, 300), ts: Date.now() };
    else if (b.state === "saved") st[id] = { state: "saved", ts: Date.now() };
    else delete st[id];
    await setJSON("roles:state", st);
    return send(res, 200, st[id] || {});
  }

  if (action === "search") {
    const s = b.search;
    if (!s || typeof s !== "object") return send(res, 400, { error: "Bad search profile" });
    const list = (v) => (Array.isArray(v) ? v : String(v || "").split("\n")).map((x) => String(x).trim()).filter(Boolean).slice(0, 200);
    const prev = await getJSON("search");
    const clean = {
      titles_include: list(s.titles_include), titles_exclude: list(s.titles_exclude), locations: list(s.locations),
      preferred_locations: list(s.preferred_locations),
      include_unspecified_remote: !!s.include_unspecified_remote,
      min_score: Math.max(1, Math.min(10, Number(s.min_score) || 6)),
      notes: String(s.notes || "").slice(0, 4000),
      add_companies: list(s.add_companies), updated: Date.now(),
      // kept as-is from the saved profile (edited in profile/search_profile.json, not in the app)
      ...Object.fromEntries(["country", "country_iso3", "big_company_queries", "city_groups"]
        .filter((k) => prev && prev[k] !== undefined).map((k) => [k, prev[k]])),
    };
    await setJSON("search", clean);
    return send(res, 200, clean);
  }

  if (!validFolder(b.folder) || !(await redis("SISMEMBER", "apps", b.folder))) {
    if (action !== "stop") return send(res, 400, { error: "Unknown application" });
  }

  if (action === "people") return send(res, 200, await enqueue("people", { folder: b.folder }));
  if (action === "show") {
    const answers = await getJSON(`answers:${b.folder}`, {});
    return send(res, 200, await enqueue("show", { folder: b.folder, answers }));
  }
  if (action === "fill" || action === "submit") {
    const answers = {};
    for (const [k, v] of Object.entries(b.answers || {})) {
      if (typeof k === "string" && k.length < 300 && v != null && String(v).length < 4000) answers[k] = String(v);
    }
    await setJSON(`answers:${b.folder}`, answers);
    if (action === "submit" && b.confirm !== "submit") return send(res, 400, { error: "Submit needs confirmation" });
    return send(res, 200, await enqueue(action, { folder: b.folder, answers, remember: !!b.remember }));
  }

  if (action === "chat") {
    const text = String(b.text || "").trim();
    if (!text || text.length > 4000) return send(res, 400, { error: "Message is empty or too long" });
    const chat = await getJSON(`chat:${b.folder}`, []);
    chat.push({ role: "user", text, ts: Date.now() });
    await setJSON(`chat:${b.folder}`, chat.slice(-100));
    return send(res, 200, await enqueue("chat", { folder: b.folder, text, history: chat.slice(-12, -1) }));
  }

  if (action === "status") {
    if (!STATUSES.includes(b.status)) return send(res, 400, { error: "Bad status" });
    const o = await getJSON(`overlay:${b.folder}`, {});
    o.status = b.status;
    o.updated = Date.now();
    await setJSON(`overlay:${b.folder}`, o);
    return send(res, 200, o);
  }

  if (action === "person") {
    const o = await getJSON(`overlay:${b.folder}`, {});
    o.contacted = o.contacted || {};
    o.contacted[String(Number(b.index))] = b.contacted || null;
    o.updated = Date.now();
    await setJSON(`overlay:${b.folder}`, o);
    return send(res, 200, o);
  }

  if (action === "stop") {
    const job = await getJSON(`job:${b.id}`);
    if (!job) return send(res, 404, { error: "No such job" });
    if (job.status === "queued") {
      job.status = "cancelled";
      await redis("LREM", "queue", 0, job.id);
    } else job.stopRequested = true;
    await setJSON(`job:${job.id}`, job);
    return send(res, 200, job);
  }

  return send(res, 400, { error: "Unknown action" });
}
