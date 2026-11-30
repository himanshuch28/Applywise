// GET: everything the UI needs. Applications merged with cloud-side edits, recent jobs, worker status.
import { isAuthed, pipeline, redis, send } from "./_lib.js";

export default async function handler(req, res) {
  if (!isAuthed(req)) return send(res, 401, { error: "login" });
  const folders = (await redis("SMEMBERS", "apps")) || [];
  const jobIds = (await redis("LRANGE", "jobs", 0, 30)) || [];
  const [appsRaw, overlaysRaw, jobsRaw, hb, chatsRaw, answersRaw, rolesMeta] = await Promise.all([
    pipeline(folders.map((f) => ["GET", `app:${f}`])),
    pipeline(folders.map((f) => ["GET", `overlay:${f}`])),
    pipeline(jobIds.map((id) => ["GET", `job:${id}`])),
    redis("GET", "worker:heartbeat"),
    pipeline(folders.map((f) => ["GET", `chat:${f}`])),
    pipeline(folders.map((f) => ["GET", `answers:${f}`])),
    redis("GET", "roles:meta"),
  ]);
  const apps = appsRaw
    .map((raw, i) => {
      if (!raw) return null;
      const a = JSON.parse(raw);
      const o = overlaysRaw[i] ? JSON.parse(overlaysRaw[i]) : {};
      if (o.status) a.meta.status = o.status;
      for (const [idx, val] of Object.entries(o.contacted || {})) {
        if (a.people[idx]) a.people[idx].contacted = val;
      }
      a.chat = chatsRaw[i] ? JSON.parse(chatsRaw[i]) : [];
      a.answers = answersRaw[i] ? JSON.parse(answersRaw[i]) : {};
      return a;
    })
    .filter(Boolean)
    .sort((x, y) => (y.folder > x.folder ? 1 : -1));
  const jobs = jobsRaw.filter(Boolean).map((j) => JSON.parse(j));
  const workerOnline = hb ? Date.now() - Number(hb) < 90 * 1000 : false;
  return send(res, 200, { apps, jobs, workerOnline, workerLastSeen: hb ? Number(hb) : null, rolesMeta: rolesMeta ? JSON.parse(rolesMeta) : null });
}
