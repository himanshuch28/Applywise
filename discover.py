#!/usr/bin/env python3
"""Daily role finder.

1. Reads the search profile (titles, locations, notes) and the company watchlist.
2. Pulls every open job from each company's public job board (Greenhouse, Lever, Ashby, SmartRecruiters).
   No login and no LinkedIn: public job-board APIs only.
3. Keeps jobs whose title and location match, drops ones already seen or already applied to.
4. Writes the new candidates (with job description text) to discover/candidates.json. The worker then asks
   Claude to score them against profile/master_profile.md and to look for matching roles at companies not yet
   on the watchlist (it adds their job boards to the watchlist, so coverage grows every day).
5. merge_scores() folds the scores into discover/matches.json, which the web app shows.

Run alone to test fetching:  python3 discover.py
"""
import concurrent.futures as cf
import html
import json
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
D = ROOT / "discover"
WATCH = D / "watchlist.json"
SEEN = D / "seen.json"
MATCHES = D / "matches.json"
CANDIDATES = D / "candidates.json"
SCORES = D / "scores.json"
STATE = D / "state.json"
SEARCH = ROOT / "profile" / "search_profile.json"
APPS = ROOT / "applications"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"}
# Big companies with their own careers sites (Google, Microsoft, Amazon, Workday-hosted) have no "list all jobs" API,
# so they are searched with phrases in one country. Both come from the search profile:
#   "country": "India", "country_iso3": "IND", "big_company_queries": ["account executive", ...]
BIG = {"country": "", "iso3": "", "queries": ["account executive", "sales manager"]}
MAX_SCORE_PER_RUN = 100
KEEP_DAYS = 45


def rj(p, d):
    try:
        return json.loads(Path(p).read_text())
    except Exception:
        return d


def wj(p, v):
    Path(p).parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(p) + ".tmp")
    tmp.write_text(json.dumps(v, indent=1))
    tmp.replace(p)


def get(url, timeout=25):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return json.loads(r.read())


def post(url, body, timeout=25):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={**UA, "Content-Type": "application/json", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def get_text(url, timeout=25):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def retry(fn, *a, tries=4):
    for i in range(tries):
        try:
            return fn(*a)
        except Exception as e:
            if i == tries - 1:
                raise
            time.sleep((8 if "429" in str(e) else 1.5) * (i + 1))


def wd_posted(txt):
    """Workday says 'Posted Today', 'Posted Yesterday', 'Posted 3 Days Ago', 'Posted 30+ Days Ago'."""
    t = (txt or "").lower()
    n = 0 if "today" in t else 1 if "yesterday" in t else int((re.findall(r"\d+", t) or [0])[0])
    return time.strftime("%Y-%m-%d", time.localtime(time.time() - n * 86400)) if txt else ""


def fetch_big(c):
    """Companies on their own careers sites: Google, Microsoft, Amazon, Workday-hosted."""
    ats, name, out = c["ats"], c["name"], {}
    if ats == "google":
        for q in BIG["queries"]:
            for page in range(1, 6):
                h = retry(get_text, "https://www.google.com/about/careers/applications/jobs/results?location="
                          + urllib.parse.quote(BIG["country"]) + "&q="
                          + urllib.parse.quote(q) + f"&page={page}")
                m = re.search(r"AF_initDataCallback\(\{key: 'ds:1', hash: '\d+', data:(.*?), sideChannel: \{\}\}\);", h, re.S)
                rows = (json.loads(m.group(1)) or [[]])[0] if m else []
                if not rows:
                    break
                for r in rows:
                    locs = "; ".join(l[0] for l in (r[9] or []) if l)
                    slug = re.sub(r"[^a-z0-9]+", "-", r[1].lower()).strip("-")
                    desc = "\n".join(text_of((x or [None, ""])[1]) for x in (r[10], r[3], r[4]) if isinstance(x, list))
                    out[r[0]] = {"id": f"go:google:{r[0]}", "title": r[1], "location": locs,
                                 "url": f"https://www.google.com/about/careers/applications/jobs/results/{r[0]}-{slug}",
                                 "posted": "", "desc": desc}
                if len(rows) < 20:
                    break
    elif ats == "microsoft":
        for q in BIG["queries"][:3]:  # fewer calls: Microsoft rate-limits
            for start in range(0, 100, 10):
                d = retry(get, "https://apply.careers.microsoft.com/api/pcsx/search?domain=microsoft.com&location="
                          + urllib.parse.quote(BIG["country"]) + "&query="
                          + urllib.parse.quote(q) + f"&start={start}")
                rows = (d.get("data") or {}).get("positions") or []
                for r in rows:
                    out[r["id"]] = {"id": f"ms:microsoft:{r['id']}", "title": r["name"], "location": "; ".join(r.get("locations") or []),
                                    "url": f"https://apply.careers.microsoft.com/careers/job/{r['id']}",
                                    "posted": time.strftime("%Y-%m-%d", time.localtime(r.get("postedTs") or 0)) if r.get("postedTs") else "",
                                    "desc": "", "_detail": f"https://apply.careers.microsoft.com/api/pcsx/position_details?position_id={r['id']}&domain=microsoft.com"}
                time.sleep(1.2)  # Microsoft rate-limits fast callers
                if len(rows) < 10:
                    break
    elif ats == "amazon":
        for q in BIG["queries"]:
            cc = f"&country={BIG['iso3']}" if BIG["iso3"] else ""
            d = retry(get, "https://www.amazon.jobs/en/search.json?result_limit=100&loc_query="
                      + urllib.parse.quote(BIG["country"]) + cc + "&base_query="
                      + urllib.parse.quote(q))
            for r in d.get("jobs", []):
                try:
                    posted = time.strftime("%Y-%m-%d", time.strptime(r.get("posted_date", ""), "%B %d, %Y"))
                except Exception:
                    posted = ""
                out[r["id_icims"]] = {"id": f"az:amazon:{r['id_icims']}", "title": r["title"],
                                      "location": r.get("normalized_location") or r.get("location", ""),
                                      "url": "https://www.amazon.jobs" + r["job_path"], "posted": posted,
                                      "desc": "\n".join(r.get(k) or "" for k in ("description", "basic_qualifications", "preferred_qualifications"))}
    elif ats == "workday":
        host, tenant, site = c["host"], c["slug"], c["site"]
        base = f"https://{host}/wday/cxs/{tenant}/{site}"
        for q in BIG["queries"]:
            for off in range(0, 100, 20):
                d = retry(post, base + "/jobs", {"appliedFacets": {}, "limit": 20, "offset": off,
                                                 "searchText": f"{q} {BIG['country']}".strip()})
                rows = d.get("jobPostings") or []
                for r in rows:
                    path = r.get("externalPath", "")
                    seg = path.split("/")[2] if path.count("/") >= 3 else ""
                    loc = seg.replace("---", " - ").replace("-", " ")
                    if r.get("locationsText") and "Locations" not in r["locationsText"]:
                        loc = r["locationsText"]
                    out[path] = {"id": f"wd:{tenant}:{path.rsplit('_', 1)[-1]}", "title": r.get("title", ""), "location": loc,
                                 "url": f"https://{host}/en-US/{site}{path}", "posted": wd_posted(r.get("postedOn")),
                                 "desc": "", "_detail": base + path}
                if len(rows) < 20:
                    break
    jobs = list(out.values())
    for j in jobs:
        j["company"] = name
        j["ats"] = ats
    return jobs


def fill_desc(job):
    """Fetch the full description for sources whose list API leaves it out."""
    try:
        if job.get("_ref"):
            j = get(job["_ref"])
            secs = (j.get("jobAd") or {}).get("sections") or {}
            job["desc"] = "\n".join(text_of((secs.get(k) or {}).get("text", "")) for k in
                                    ("companyDescription", "jobDescription", "qualifications"))
        elif job.get("_detail") and job["ats"] == "workday":
            j = get(job["_detail"]).get("jobPostingInfo") or {}
            job["desc"] = j.get("jobDescription", "")
            locs = [j.get("location", "")] + list(j.get("additionalLocations") or [])
            job["location"] = "; ".join(x for x in locs if x) or job["location"]
            job["posted"] = j.get("startDate") or job["posted"]
        elif job.get("_detail") and job["ats"] == "microsoft":
            j = get(job["_detail"]).get("data") or {}
            job["desc"] = j.get("jobDescription", "")
    except Exception:
        pass
    job.pop("_ref", None)
    job.pop("_detail", None)


def text_of(h):
    h = re.sub(r"<(br|/p|/li|/h\d)[^>]*>", "\n", html.unescape(h or ""), flags=re.I)
    h = re.sub(r"<[^>]+>", " ", h)
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", h)).strip()


# ---------- job boards ----------
def fetch_board(c):
    ats, slug, name = c["ats"], c["slug"], c["name"]
    if ats in ("google", "microsoft", "amazon", "workday"):
        return fetch_big(c)
    out = []
    if ats == "greenhouse":
        for j in get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true").get("jobs", []):
            out.append({"id": f"gh:{slug}:{j['id']}", "title": j["title"], "location": (j.get("location") or {}).get("name", ""),
                        "url": j["absolute_url"], "posted": j.get("first_published") or j.get("updated_at"),
                        "desc": j.get("content", "")})
    elif ats == "lever":
        for j in get(f"https://api.lever.co/v0/postings/{slug}?mode=json"):
            cat = j.get("categories") or {}
            loc = ", ".join(cat.get("allLocations") or [cat.get("location", "")])
            if j.get("workplaceType") == "remote":
                loc += " (Remote)"
            out.append({"id": f"lv:{slug}:{j['id']}", "title": j["text"], "location": loc, "url": j["hostedUrl"],
                        "posted": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(j.get("createdAt", 0) / 1000)),
                        "desc": j.get("descriptionPlain") or j.get("description", "")})
    elif ats == "ashby":
        for j in get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}").get("jobs", []):
            if j.get("isListed") is False:
                continue
            locs = [j.get("location", "")] + [s.get("location", "") for s in j.get("secondaryLocations") or []]
            country = ((j.get("address") or {}).get("postalAddress") or {}).get("addressCountry", "")
            loc = "; ".join(x for x in locs if x)
            if country and country.lower() not in loc.lower():
                loc += f" ({country})"
            out.append({"id": f"ab:{slug}:{j['id']}", "title": j["title"], "location": loc, "url": j["jobUrl"],
                        "posted": j.get("publishedAt"), "desc": j.get("descriptionPlain", "")})
    elif ats == "smartrecruiters":
        off = 0
        while off < 1000:
            cq = f"&country={c['country']}" if c.get("country") else ""
            page = get(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100&offset={off}{cq}")
            for j in page.get("content", []):
                l = j.get("location") or {}
                loc = l.get("fullLocation") or ", ".join(x for x in [l.get("city"), l.get("country")] if x)
                if l.get("remote"):
                    loc += " (Remote)"
                out.append({"id": f"sr:{slug}:{j['id']}", "title": j["name"].strip(), "location": loc,
                            "url": f"https://jobs.smartrecruiters.com/{slug}/{j['id']}", "posted": j.get("releasedDate"),
                            "desc": "", "_ref": j.get("ref")})
            off += 100
            if off >= page.get("totalFound", 0):
                break
    for j in out:
        j["company"] = name
        j["ats"] = ats
    return out


BOARD_PATTERNS = [
    ("greenhouse", r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([A-Za-z0-9_-]+)"),
    ("lever", r"jobs\.lever\.co/([A-Za-z0-9_.-]+)"),
    ("ashby", r"jobs\.ashbyhq\.com/([A-Za-z0-9_.%-]+)"),
    ("smartrecruiters", r"(?:jobs|careers)\.smartrecruiters\.com/([A-Za-z0-9_-]+)"),
]


def board_from_url(url):
    for ats, pat in BOARD_PATTERNS:
        m = re.search(pat, url or "")
        if m:
            return ats, urllib.parse.unquote(m.group(1))
    return None


def probe_company(name):
    """Find a company's public job board from its name. Returns (ats, slug) or None."""
    base = re.sub(r"[^a-z0-9]", "", name.lower())
    for slug in dict.fromkeys([base, name.lower().replace(" ", "-"), base + "inc", base + "hq", base + "ai"]):
        for ats, url, key in (("greenhouse", f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", "jobs"),
                              ("ashby", f"https://api.ashbyhq.com/posting-api/job-board/{slug}", "jobs"),
                              ("lever", f"https://api.lever.co/v0/postings/{slug}?mode=json", None)):
            try:
                j = get(url, 15)
                if (j.get(key) if key else j):
                    return ats, slug
            except Exception:
                pass
    return None


def add_companies(entries):
    """entries: list of {name, url?} or strings (careers URL or company name). Returns names added."""
    watch = rj(WATCH, [])
    have = {(c["ats"], c["slug"].lower()) for c in watch}
    added = []
    for e in entries:
        if isinstance(e, str):
            e = {"url": e} if "://" in e or "." in e.split()[0] else {"name": e}
        hit = board_from_url(e.get("url", "")) or (probe_company(e["name"]) if e.get("name") else None)
        if not hit or (hit[0], hit[1].lower()) in have:
            continue
        name = e.get("name") or hit[1].replace("-", " ").title()
        watch.append({"name": name, "ats": hit[0], "slug": hit[1], "added": time.strftime("%Y-%m-%d")})
        have.add((hit[0], hit[1].lower()))
        added.append(name)
    if added:
        wj(WATCH, watch)
    return added


# ---------- filtering ----------
def has(text, words):
    t = f" {text.lower()} "
    return any(re.search(r"(?<![a-z])" + re.escape(w.lower()) + r"(?![a-z])", t) for w in words)


def matches_search(job, sp):
    if not has(job["title"], sp.get("titles_include", [])) or has(job["title"], sp.get("titles_exclude", [])):
        return False
    loc = job["location"] or ""
    if has(loc, sp.get("locations", [])):
        return True
    if sp.get("include_unspecified_remote") and re.search(r"remote|anywhere|global|worldwide", loc, re.I):
        rest = re.sub(r"remote|anywhere|global|worldwide|distributed|hybrid|international|[^a-z]", "", loc.lower())
        if not rest:
            return True
    return False


def applied_urls():
    urls = set()
    for d in APPS.iterdir() if APPS.exists() else []:
        m = rj(d / "meta.json", {}) if d.is_dir() else {}
        for k in ("url", "apply_url"):
            if m.get(k):
                urls.add(m[k].split("?")[0].rstrip("/"))
    return urls


def norm(x):
    return re.sub(r"[^a-z0-9]", "", (x or "").lower())


def applied_keys():
    keys = set()
    for d in APPS.iterdir() if APPS.exists() else []:
        m = rj(d / "meta.json", {}) if d.is_dir() else {}
        if m.get("company") and m.get("role"):
            keys.add((norm(m["company"]), norm(m["role"])))
    return keys


def already_applied(job, urls, keys):
    return job["url"].split("?")[0].rstrip("/") in urls or (norm(job["company"]), norm(job["title"])) in keys


def collect(search, progress=print):
    """Fetch all boards, filter, write candidates.json. Returns a stats dict."""
    BIG.update(country=search.get("country", ""), iso3=search.get("country_iso3", ""),
               queries=search.get("big_company_queries") or BIG["queries"])
    watch = [c for c in rj(WATCH, []) if c["ats"] not in ("google", "microsoft", "amazon", "workday") or BIG["country"]]
    seen = rj(SEEN, {})
    done, keys = applied_urls(), applied_keys()
    jobs, errors = [], []
    with cf.ThreadPoolExecutor(16) as ex:
        futs = {ex.submit(fetch_board, c): c for c in watch}
        for f in cf.as_completed(futs):
            try:
                jobs += f.result()
            except Exception as e:
                errors.append(f"{futs[f]['name']}: {str(e)[:80]}")
    progress(f"Read {len(jobs)} open jobs from {len(watch) - len(errors)} company job boards.")
    hits = [j for j in jobs if matches_search(j, search)]
    live_ids = {j["id"] for j in jobs}
    new = [j for j in hits if j["id"] not in seen and not already_applied(j, done, keys)]
    new.sort(key=lambda j: j.get("posted") or "", reverse=True)
    batch = new[:MAX_SCORE_PER_RUN]
    with cf.ThreadPoolExecutor(8) as ex:
        list(ex.map(fill_desc, [j for j in batch if j.get("_ref") or j.get("_detail")]))
    for j in batch:
        j["desc"] = text_of(j["desc"])[:3500]
    wj(CANDIDATES, batch)
    progress(f"{len(hits)} match your titles and locations; {len(new)} are new; scoring {len(batch)}.")
    # mark roles that closed
    m = rj(MATCHES, [])
    closed = 0
    for r in m:
        if r["id"].split(":")[0] in ("gh", "lv", "ab", "sr") and r["id"] not in live_ids and not r.get("closed"):
            board = r["id"].split(":")[1]
            if any(x["slug"] == board for x in watch) and not any(e.startswith(r["company"] + ":") for e in errors):
                r["closed"] = time.strftime("%Y-%m-%d")
                closed += 1
    m = [r for r in m if not already_applied(r, done, keys)]
    wj(MATCHES, m)
    return {"jobs": len(jobs), "boards": len(watch), "board_errors": errors[:20], "title_location_hits": len(hits),
            "new": len(new), "scored": len(batch), "closed": closed}


SCORE_PROMPT = """You are scoring open job postings for {name}'s personal job search. Read these files first:
- {profile}  (the only source of facts about the candidate)
- {search}   (what they are looking for; the "notes" field is their own words)
- {candidates}  (new postings: id, company, title, location, url, posted, desc)
{feedback}
Task A. Score every posting in candidates.json from 1 to 10 for how well it fits the candidate:
  10 = near perfect (seniority, segment, region, product domain all match), 7 = strong, 5 = possible stretch, 1-3 = wrong.
  Roles in their "preferred_locations" (search profile) get +1; other matching locations are fine but not boosted.
  Hard lowers: role not open where the candidate lives or can work (see notes); far below or far above their level;
  not the kind of role described in the search notes.
  For each: "reason" (one line, concrete, cite the JD), "gap" (one line, the biggest gap or "none"),
  "level" (IC / Manager / Leader).
Task B. Find more matching roles at companies NOT already in {watch}. Use WebSearch (at most 8 searches), e.g.
  site:job-boards.greenhouse.io OR site:jobs.ashbyhq.com OR site:jobs.lever.co "<a target title>" <a target location>,
  plus hiring news in the candidate's field and region. Only keep postings you opened with WebFetch that are still open,
  posted in the last 30 days, and that you would score 6 or higher. Score them the same way.
  Also list the job-board URLs of companies worth watching (Greenhouse, Lever, Ashby or SmartRecruiters links).
Write ONLY this JSON to {out}:
{{"scores": [{{"id": "...", "score": 7, "reason": "...", "gap": "...", "level": "IC"}}],
  "extra": [{{"company": "...", "title": "...", "location": "...", "url": "...", "posted": "YYYY-MM-DD",
             "score": 7, "reason": "...", "gap": "...", "level": "IC"}}],
  "watch": [{{"name": "Company", "url": "https://jobs.ashbyhq.com/company"}}]}}
Never use email, LinkedIn messaging, or any account. Follow the writing rules in the profile. Then reply with one line:
how many you scored, how many scored 7+, and how many extra roles you found."""


def score_prompt(feedback_lines):
    fb = ""
    if feedback_lines:
        fb = "\nHe passed on these earlier suggestions (learn from the reasons, score similar roles lower):\n" + \
             "\n".join(f"- {x}" for x in feedback_lines[-25:]) + "\n"
    from jobhunt_config import CONFIG
    return SCORE_PROMPT.format(name=CONFIG["name"], profile=ROOT / "profile" / "master_profile.md", search=SEARCH, candidates=CANDIDATES,
                               watch=WATCH, out=SCORES, feedback=fb)


def merge_scores():
    """Fold scores.json into matches.json and seen.json. Returns (matches, new_count, added_companies)."""
    cands = {c["id"]: c for c in rj(CANDIDATES, [])}
    res = rj(SCORES, {})
    seen = rj(SEEN, {})
    m = {r["id"]: r for r in rj(MATCHES, [])}
    today = time.strftime("%Y-%m-%d")
    new = 0
    for s in res.get("scores", []):
        c = cands.get(s.get("id"))
        if not c:
            continue
        c = {k: v for k, v in c.items() if k != "desc"}
        c.update(score=int(s.get("score") or 0), reason=s.get("reason", ""), gap=s.get("gap", ""),
                 level=s.get("level", ""), found=today, source="job board")
        m[c["id"]] = c
        new += 1
    for c in cands:
        seen.setdefault(c, today)
    applied, keys = applied_urls(), applied_keys()
    for e in res.get("extra", []):
        url = (e.get("url") or "").strip()
        if not url.startswith("http") or already_applied({"url": url, "company": e.get("company"), "title": e.get("title")}, applied, keys):
            continue
        rid = "web:" + re.sub(r"[^a-z0-9]+", "-", url.lower())[-80:]
        if rid in m or rid in seen:
            continue
        m[rid] = {"id": rid, "company": e.get("company", ""), "title": e.get("title", ""), "location": e.get("location", ""),
                  "url": url, "posted": e.get("posted", ""), "ats": "web", "score": int(e.get("score") or 0),
                  "reason": e.get("reason", ""), "gap": e.get("gap", ""), "level": e.get("level", ""),
                  "found": today, "source": "web search"}
        seen[rid] = today
        new += 1
    added = add_companies(res.get("watch", []))
    cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - KEEP_DAYS * 86400))
    out = sorted((r for r in m.values() if r.get("found", today) >= cutoff),
                 key=lambda r: (-r.get("score", 0), r.get("posted") or ""))
    wj(MATCHES, out)
    wj(SEEN, {k: v for k, v in seen.items() if v >= time.strftime("%Y-%m-%d", time.localtime(time.time() - 120 * 86400))})
    return out, new, added


if __name__ == "__main__":
    st = collect(rj(SEARCH, {}))
    print(json.dumps(st, indent=1))
    for c in rj(CANDIDATES, [])[:15]:
        print(f"- {c['company']}: {c['title']} | {c['location']} | {c['posted'][:10] if c.get('posted') else ''}")
