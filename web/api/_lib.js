// Shared helpers: a small Redis-style key/value layer, auth, JSON responses.
// Storage: Neon Postgres (DATABASE_URL) when present, else Upstash Redis REST (KV_REST_API_URL/TOKEN).
import crypto from "node:crypto";
import { neon } from "@neondatabase/serverless";

const PG = process.env.DATABASE_URL || process.env.POSTGRES_URL;
const RURL = process.env.KV_REST_API_URL || process.env.UPSTASH_REDIS_REST_URL;
const RTOK = process.env.KV_REST_API_TOKEN || process.env.UPSTASH_REDIS_REST_TOKEN;

let sql, ready;
async function db() {
  if (!sql) sql = neon(PG);
  if (!ready) {
    ready = sql.query(
      "CREATE TABLE IF NOT EXISTS kv (k text PRIMARY KEY, v jsonb NOT NULL, exp timestamptz)");
    await ready;
  }
  return sql;
}
const LIVE = "(exp IS NULL OR exp > now())";

async function pgExec([cmd, ...a]) {
  const s = await db();
  const q = (text, params) => s.query(text, params);
  const one = async (text, params) => (await q(text, params))[0];
  const getV = async (k) => (await one(`SELECT v FROM kv WHERE k=$1 AND ${LIVE}`, [k]))?.v;
  switch (cmd.toUpperCase()) {
    case "GET": { const v = await getV(a[0]); return v === undefined ? null : v; }
    case "SET": {
      const ex = String(a[2] || "").toUpperCase() === "EX" ? Number(a[3]) : null;
      await q(`INSERT INTO kv (k, v, exp) VALUES ($1, to_jsonb($2::text), CASE WHEN $3::int IS NULL THEN NULL ELSE now() + make_interval(secs => $3::int) END)
               ON CONFLICT (k) DO UPDATE SET v = EXCLUDED.v, exp = EXCLUDED.exp`, [a[0], String(a[1]), ex]);
      return "OK";
    }
    case "DEL": return (await q("DELETE FROM kv WHERE k=$1 RETURNING k", [a[0]])).length;
    case "SADD":
      await q(`INSERT INTO kv (k, v) VALUES ($1, jsonb_build_array($2::text))
               ON CONFLICT (k) DO UPDATE SET v = CASE WHEN kv.v ? $2::text THEN kv.v ELSE kv.v || jsonb_build_array($2::text) END`, [a[0], a[1]]);
      return 1;
    case "SREM": case "LREM": {
      const val = cmd.toUpperCase() === "LREM" ? a[2] : a[1];
      await q("UPDATE kv SET v = v - $2::text WHERE k=$1", [a[0], val]);
      return 1;
    }
    case "SMEMBERS": return (await getV(a[0])) || [];
    case "SISMEMBER": return ((await getV(a[0])) || []).includes(a[1]) ? 1 : 0;
    case "RPUSH":
      await q(`INSERT INTO kv (k, v) VALUES ($1, jsonb_build_array($2::text))
               ON CONFLICT (k) DO UPDATE SET v = kv.v || jsonb_build_array($2::text)`, [a[0], a[1]]);
      return 1;
    case "LPUSH":
      await q(`INSERT INTO kv (k, v) VALUES ($1, jsonb_build_array($2::text))
               ON CONFLICT (k) DO UPDATE SET v = jsonb_build_array($2::text) || kv.v`, [a[0], a[1]]);
      return 1;
    case "LPOP": {
      const r = await one(`WITH old AS (SELECT v->>0 AS first FROM kv WHERE k=$1 AND jsonb_array_length(v) > 0 FOR UPDATE)
                           UPDATE kv SET v = v - 0 FROM old WHERE kv.k=$1 RETURNING old.first`, [a[0]]);
      return r ? r.first : null;
    }
    case "LRANGE": return ((await getV(a[0])) || []).slice(Number(a[1]), Number(a[2]) + 1);
    case "LTRIM": {
      const l = (await getV(a[0])) || [];
      await q("UPDATE kv SET v = $2::jsonb WHERE k=$1", [a[0], JSON.stringify(l.slice(Number(a[1]), Number(a[2]) + 1))]);
      return "OK";
    }
    default: throw new Error(`unsupported command ${cmd}`);
  }
}

export async function redis(...cmd) {
  if (PG) return pgExec(cmd);
  if (!RURL || !RTOK) throw new Error("No database configured (DATABASE_URL or KV_REST_API_URL)");
  const r = await fetch(RURL, {
    method: "POST",
    headers: { Authorization: `Bearer ${RTOK}`, "Content-Type": "application/json" },
    body: JSON.stringify(cmd),
  });
  const j = await r.json();
  if (j.error) throw new Error(j.error);
  return j.result;
}

export async function pipeline(cmds) {
  if (!cmds.length) return [];
  if (PG) {
    if (cmds.every((c) => String(c[0]).toUpperCase() === "GET")) {
      const s = await db();
      const keys = cmds.map((c) => c[1]);
      const rows = await s.query(`SELECT k, v FROM kv WHERE k = ANY($1::text[]) AND ${LIVE}`, [keys]);
      const m = new Map(rows.map((r) => [r.k, r.v]));
      return keys.map((k) => (m.has(k) ? m.get(k) : null));
    }
    const out = [];
    for (const c of cmds) out.push(await pgExec(c));
    return out;
  }
  const r = await fetch(`${RURL}/pipeline`, {
    method: "POST",
    headers: { Authorization: `Bearer ${RTOK}`, "Content-Type": "application/json" },
    body: JSON.stringify(cmds),
  });
  const j = await r.json();
  return j.map((x) => x.result);
}

export const getJSON = async (k, d = null) => {
  const v = await redis("GET", k);
  return v ? JSON.parse(v) : d;
};
export const setJSON = (k, v) => redis("SET", k, JSON.stringify(v));

function safeEq(a, b) {
  const x = Buffer.from(String(a)), y = Buffer.from(String(b));
  return x.length === y.length && crypto.timingSafeEqual(x, y);
}

const SECRET = () => process.env.SESSION_SECRET || "";
export function makeSession() {
  const exp = Date.now() + 30 * 24 * 3600 * 1000;
  const sig = crypto.createHmac("sha256", SECRET()).update(`ok:${exp}`).digest("hex");
  return `${exp}.${sig}`;
}
export function checkPassword(pw) {
  const want = process.env.APP_PASSWORD;
  return !!want && !!SECRET() && safeEq(pw || "", want);
}
export function isAuthed(req) {
  const m = (req.headers.cookie || "").match(/(?:^|;\s*)s=([^;]+)/);
  if (!m || !SECRET()) return false;
  const [exp, sig] = decodeURIComponent(m[1]).split(".");
  if (!exp || !sig || Number(exp) < Date.now()) return false;
  const want = crypto.createHmac("sha256", SECRET()).update(`ok:${exp}`).digest("hex");
  return safeEq(sig, want);
}
export function isWorker(req) {
  const t = (req.headers.authorization || "").replace(/^Bearer\s+/i, "");
  return !!process.env.WORKER_TOKEN && safeEq(t, process.env.WORKER_TOKEN);
}

export function send(res, code, body) {
  res.statusCode = code;
  res.setHeader("Content-Type", "application/json");
  res.setHeader("Cache-Control", "no-store");
  res.end(JSON.stringify(body));
}

export async function readBody(req) {
  if (req.body && typeof req.body === "object") return req.body;
  const chunks = [];
  for await (const c of req) chunks.push(c);
  const raw = Buffer.concat(chunks).toString();
  return raw ? JSON.parse(raw) : {};
}

export async function enqueue(kind, fields) {
  const id = crypto.randomBytes(5).toString("hex");
  const job = { id, kind, status: "queued", progress: [], created: Date.now(), ...fields };
  await pipeline([
    ["SET", `job:${id}`, JSON.stringify(job), "EX", 60 * 60 * 24 * 14],
    ["RPUSH", "queue", id],
    ["LPUSH", "jobs", id],
    ["LTRIM", "jobs", 0, 49],
  ]);
  return job;
}

export async function activeDiscover() {
  const ids = (await redis("LRANGE", "jobs", 0, 20)) || [];
  for (const id of ids) {
    const j = await getJSON(`job:${id}`);
    if (j && j.kind === "discover" && ["queued", "running"].includes(j.status)) return j;
  }
  return null;
}

export const validFolder = (f) => typeof f === "string" && /^[A-Za-z0-9._-]+$/.test(f) && !f.startsWith(".");
