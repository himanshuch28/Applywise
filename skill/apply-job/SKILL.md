---
name: apply-job
description: Personal job-application tool. Given a job posting URL (or pasted job description), produces a tailored resume PDF, cover letter PDF, a fit/gap note, people to contact with draft messages, logs it in the tracker, and can fill the application form in Chrome (stopping before submit). Use when the user pastes a job link, says "apply to this", "tailor my resume for", "cover letter for", or "email the hiring manager for" a role.
argument-hint: <job url or pasted JD> [--no-apply] [--resume-only] [--people-only <folder>] [--apply <folder>] [--fill <folder>] [--submit <folder>]
---

# apply-job

Project folder: `{{JOBHUNT_HOME}}` (setup.sh fills this in). All paths below are relative to it.
- `config.json`: candidate name and PDF file names (`<prefix>_CV.pdf`, `<prefix>_Cover_Letter.pdf`).
- `profile/master_profile.md`: the only source of facts about the candidate. Its **Writing rules** section holds
  candidate-specific rules (titles to never use, employers to keep private, tone). Read it first, every run.
- `profile/base_resume.pdf` (optional): the candidate's own resume, used as the structure and wording to start from.

## Hard rules

1. **Facts come only from `profile/master_profile.md`.** Select, reorder, shorten, reword. Never add a number, logo,
   title, date, tool or claim that is not in that file. If the job wants something missing, list it under "Gaps" and
   ask the user; if they confirm, add it to the master profile first, then use it.
2. Framing variants listed in the profile (alternative titles, which metric leads) are allowed; pick the one that fits
   the job. Dates and raw numbers have one value. Lines marked `[CONFIRM]` or `[CONFLICT]`: use the conservative
   variant and mention it in the final summary. Customer logos go only under the employer the profile assigns them to.
3. Follow every rule in the profile's **Writing rules** section, including any accounts or tools that must never be
   used for the job search. Use web search, web fetch and the user's Chrome only.
4. Never invent hiring-manager names or emails. A name needs a source (job post, LinkedIn, company page). Never guess
   an email pattern; if none is published, the message is for a LinkedIn note or a referral ask.
5. **Applying:** filling the form is fine once the user invoked this skill with a link, but STOP before any
   submit/apply button, show a screenshot plus every field value, and wait for an explicit "submit". Never create
   accounts, type passwords, solve CAPTCHAs or bot checks, or accept terms or consent for the user: hand those back.
   Never send an email or LinkedIn message; drafts only.

## Modes
- default: steps 1-9.
- `--no-apply`: steps 1-6, 8, 9 (used by the web app; runs headless).
- `--resume-only`: steps 1-5, 8.
- `--people-only <folder>`: re-run step 6 for an existing application folder, update people.json and outreach.md.
- `--apply <folder>`: only step 7 for an existing folder (interactive, needs Chrome and the user's "submit").
- `--fill <folder>`: web-app apply, headless. Step 7 without submitting, then write `form_state.json` (see 7b).
- `--submit <folder>`: web-app apply, headless. The user clicked "Submit application" in the app after reviewing
  `form_state.json`; that click is their explicit "submit" for THIS application only. Fill again exactly as in
  `--fill`, verify every required field, and only if nothing is `needs_input` or `human_only`, click Submit once.
  Screenshot the result to `confirmation.png`, set meta.json status "applied" and tracker `applied_on`.
  If anything blocks (CAPTCHA, bot-check question, validation error, login), do NOT work around it: record it in
  form_state.json as `human_only` or `needs_input`, leave the tab open, and stop.
- Headless runs (no one to ask): never stop to ask; record questions in meta.json `needs_input` and continue.

## Steps

### 1. Get the job description
- Fetch the URL. If it is LinkedIn, Workday, behind a login or comes back thin, open it in Chrome
  (`mcp__claude-in-chrome__*`, load the tools in one ToolSearch) and read the page text.
- For Greenhouse, Lever and Ashby boards, the public JSON APIs return the full text reliably.
- If the user pasted the text, use that.
- Extract: company, role title, location / remote, seniority, team, reporting line, must-haves, nice-to-haves,
  products, segment, region, ATS keywords (exact phrases), application questions, hiring manager or recruiter if
  named, apply URL and ATS type (Greenhouse, Lever, Ashby, Workday, LinkedIn Easy Apply, other).

### 2. Set up the folder
`applications/YYYY-MM-DD_<company-slug>_<role-slug>/` with `jd.md` (source URL, extracted fields, full text).
Check `applications/tracker.csv` first: if this company and role already exist, say so and ask before redoing it.

### 3. Fit note (`fit.md`, short)
- Match score 1-10 with a one-line reason.
- Top 5 requirements, each mapped to the strongest profile evidence, or "GAP".
- Gaps and how the resume handles them (reframe, omit, or address in the cover letter). Do not paper over hard gaps.
- 15-25 ATS keywords from the job that will appear verbatim in the resume, only where truthful.
If the score is 5 or lower, show the user 5-8 lines before writing; otherwise continue.

### 4. Tailored resume (`resume.json`, then PDF)
- Start from the candidate's base resume (`profile/base_resume.pdf` via `pdftotext -layout`, and any "Base resume"
  section in the profile): keep its section order and wording, then tailor by rewriting the summary, swapping
  skills-grid cells, reordering and rewording bullets, and adding job-relevant facts from the profile.
- Schema: the docstring of `render.py`. Two pages, US Letter, is normal.
- No headline line under the name. Put the exact job title in the cover letter for ATS matching.
- Summary: 4-5 lines, leading with the 2 facts most relevant to this job.
- Skills: a 12-cell grid; replace cells with job terms only where truthful.
- Experience: every role gets its own entry; reorder bullets so the most relevant come first; mirror job keywords
  naturally. Keep Education and Certifications.
- Render: `python3 render.py resume <dir>/resume.json <dir>/<resume_file from config.json>`.
- Check the page count (2 pages, never 3), then `pdftotext` it and check every number against the profile.

### 5. Cover letter (`cover.json`, then PDF)
- 200-300 words, 4 paragraphs: why this role and company (something specific and sourced), the strongest matching
  proof (2-3 metrics), domain or product fit, a short close. Greet the hiring manager by name only if sourced,
  else "Hi <Company> team,".
- Avoid AI tells: no "I am thrilled", "excited to", "I believe I would be a great fit", triads, or a closing aphorism.
- Render: `python3 render.py cover <dir>/cover.json <dir>/<cover_file from config.json>`.

### 6. People to reach out to (`people.json`, `outreach.md`)
Goal: 3-8 real people, ranked, each with a reason and a source. Quality over count.
1. **Hiring manager**: who the role reports to (from the job post, or inferred from the team structure).
2. **Recruiter / talent partner** for that function and region, or the job poster ("Meet the hiring team").
3. **Warm paths**: people there who overlap with the candidate's past employers or school (from the profile), or are
   1st / 2nd-degree connections.
4. **Team peers**: 1-2 people in the same team, for a referral or an inside view.

How to search:
- The job post and the LinkedIn job page first, then web search
  (`site:linkedin.com/in "<Company>" "<title guess>" <region>`).
- LinkedIn in the user's Chrome (they are signed in there; this is the only way to see connection degree). Read-only:
  never click Connect, Message, Follow or InMail. Cap about 15 LinkedIn page loads and 4 profile opens per run.
  People searches: `<company> recruiter`, `<company> talent acquisition`, `<company>` with
  `network=%5B%22F%22%2C%22S%22%5D` for 1st and 2nd degree, and `<company> <past employer>` for warm paths.
  Note: automated browsing of LinkedIn may conflict with LinkedIn's terms; keep it light and read-only.
- Verify each person currently works there (current position on their profile or a dated source). Drop anyone whose
  current title you could not see. Always try for at least one recruiter; if none, say so in needs_input.
- If Chrome is unreachable, write "LinkedIn search skipped: Chrome not connected" in meta.json `needs_input`.

`people.json`:
```json
[{"name": "...", "title": "...", "category": "hiring_manager|recruiter|warm_path|peer",
  "why": "one line", "confidence": "high|medium|low", "linkedin_url": "...", "source_url": "where it was found",
  "connection": "1st|2nd|3rd|unknown", "shared": "e.g. same past employer, or empty",
  "channel": "linkedin_note|linkedin_inmail|email|referral_ask", "email": "only if published; else empty",
  "message": "the tailored draft"}]
```
Messages: hiring manager, a LinkedIn note under 300 characters (role, why them, one proof metric, one ask, end on the
ask). Recruiter, under 80 words (role, link, 2 strongest matches, availability). Warm path or peer, lead with the
shared thing and ask for a 10-minute inside view or a referral, never for the job outright. No "hope this finds you
well". Write the same drafts to `outreach.md`. Never send anything.

### 7. Apply (skip for `--no-apply` and `--resume-only`)
- Open the apply URL in a NEW Chrome tab. If a login or account is needed, stop and ask the user to sign in.
- Fill fields from the profile's contact block and "Standard application answers". Upload the tailored resume and
  cover letter with `mcp__claude-in-chrome__file_upload`.
- Free-text questions: draft answers from profile facts only, save them in `answers.md`, then paste them in.
- Employment-history sections: one entry per role, newest first (at least the two most recent roles), titles and
  dates exactly as in the profile; only the current job is marked current. List each entry as its own fields in
  form_state.json (e.g. "Employment 2: Company name").
- Required fields the profile cannot answer (pay, visa, notice period): leave blank and ask.
- STOP before submit (hard rule 5).

### 7b. Web-app form state (`--fill` / `--submit`)
Answers come from, in order: `<folder>/form_answers.json` (typed in the app for this job), then
`profile/standard_answers.json` (saved defaults), then the profile. Bot checks ("are you a human or an automated
program"), CAPTCHAs, consent checkboxes, attestations and signatures are `human_only`. Personal questions (visa,
location, pay, notice period, demographics) are `needs_input` unless an answer file covers them; never guess them.
Take a final screenshot of the most useful part of the form (the worker saves the latest Chrome screenshot as
`<folder>/form.png`). Then write `<folder>/form_state.json`:
```json
{"url": "...", "updated": "ISO time", "submitted": false,
 "fields": [{"label": "exact question text", "key": "short_snake_key", "type": "text|select|file|checkbox|textarea",
             "required": true, "value": "what is in the form now", "options": ["for selects: every option"],
             "status": "filled|needs_input|human_only", "note": "why, if not filled"}],
 "blockers": ["plain sentences, e.g. 'reCAPTCHA challenge shown'"]}
```
List EVERY field, including filled ones and file uploads. On `--submit` success set `"submitted": true`.

### 8. Log
`meta.json` in the folder (the web app reads it):
```json
{"company": "...", "role": "...", "url": "...", "location": "...", "ats": "greenhouse|lever|ashby|workday|linkedin|other",
 "apply_url": "...", "fit_score": 7, "fit_reason": "one line", "top_gap": "one line",
 "status": "drafted", "created": "YYYY-MM-DD", "resume_pdf": "file name", "cover_pdf": "file name",
 "needs_input": ["fields or facts the user must supply"]}
```
Append or update a row in `applications/tracker.csv`:
`date,company,role,url,folder,fit_score,status,applied_on,hm_name,hm_source,outreach_status,notes`
Status values: drafted, filled, applied, outreach_sent, interviewing, rejected, offer.

### 9. Report back (short)
- Paths to the resume PDF, cover letter PDF and outreach.md.
- Fit score and top gap.
- Hiring manager found or not, with the source.
- Any `[CONFIRM]` lines used, and any field needing the user's input.
- Application state: filled and waiting for "submit", or not started.
