# NextRoundHQ

A personal job-search assistant built on [Claude Code](https://claude.com/claude-code). Paste a job link and it
writes a tailored resume and cover letter from your own facts. It also finds the hiring manager, recruiter and warm
paths, drafts the messages, and fills the application form in your browser. Every morning it searches company job
boards for roles that match you and scores each one against your profile.

It never submits an application or sends a message without your click.

## What it does

- **Tailored applications.** For each job you get `jd.md`, a fit note scored 1-10 with gaps, a two-page resume PDF,
  a cover letter PDF, `people.json` with ranked contacts and draft messages, and a tracker row.
- **Facts only from your profile.** Everything comes from `profile/master_profile.md`. The tool may reword and reorder,
  but never invents numbers, titles, dates or logos. When a job asks for something missing, it asks you.
- **Form filling.** Opens the application in your Chrome and fills what it can, including uploads and employment
  history. It lists every question it could not answer. Bot checks, CAPTCHAs and consent boxes are always left to you.
- **Daily role finder.** Reads open jobs from about 120 companies' public job boards (Greenhouse, Lever, Ashby,
  SmartRecruiters), plus Google, Microsoft, Amazon and Workday-hosted sites. It keeps roles matching your titles
  and locations, and has Claude score each against your profile. It also searches the web for matching roles
  elsewhere and adds those companies to the watch list. You can mark a role "Not for me" with a reason, and the
  next run learns from it.
- **Web app.** A password-protected page (on Vercel, free tier) to paste jobs, review everything, answer form
  questions, chat with the assistant about one application ("make the cover letter shorter"), and browse
  suggested roles. Heavy work runs on your Mac, using your Claude Code login and your Chrome.

## How it fits together

```
 Web app (Vercel + Postgres)  <--- polls --->  Mac worker (worker.py)
   queue, results, your edits                    runs `claude -p "/apply-job ..."`
                                                 uses your Chrome for forms and LinkedIn
                                                 runs discover.py every morning
```

- `skill/apply-job/SKILL.md`: the instructions Claude follows (installed to `~/.claude/skills/apply-job`).
- `render.py`: turns `resume.json` and `cover.json` into PDFs.
- `discover.py`: the daily role finder. `discover/watchlist.json` is the company list.
- `worker.py`: the Mac worker. `server.py` and `ui/` are an optional local-only interface.
- `web/`: the hosted app (static page and serverless functions).

## Requirements

- macOS (the worker uses AppleScript to bring Chrome tabs forward, and launchd for autostart)
- [Claude Code](https://docs.claude.com/en/docs/claude-code) signed in, with the
  [Claude in Chrome](https://docs.claude.com/en/docs/claude-code/chrome) extension connected
- Python 3.9+ with `reportlab` (setup installs it), and poppler for `pdftotext` (`brew install poppler`)
- For the web app: a free [Vercel](https://vercel.com) account and a Postgres database (Neon via the Vercel
  marketplace works). Node 20+ for the Vercel CLI.

## Setup

1. **Clone and run setup**
   ```bash
   git clone https://github.com/himanshuch28/NextRoundHQ.git && cd NextRoundHQ && ./setup.sh
   ```
   This creates `config.json` and `profile/` from the examples, and installs the skill. Nothing personal is ever
   committed: `.gitignore` excludes `config.json`, `profile/`, `applications/` and tokens.

2. **Add your facts**
   - `config.json`: your name, and the PDF file prefix.
   - `profile/master_profile.md`: everything true about you (roles, dates, numbers, logos, standard answers) and
     your **Writing rules**. The richer this is, the better every application gets.
   - `profile/base_resume.pdf` (optional): your current resume, used as the starting structure.
   - `profile/search_profile.json`: titles, locations, preferred cities, country, and a short note in your words.
   - `profile/logos/` (optional): company logos for the resume, named like `acmecorp.png`.

3. **Try it in Claude Code** (no web app needed)
   ```
   /apply-job https://job-boards.greenhouse.io/<company>/jobs/<id>
   ```

4. **Deploy the web app** (optional)
   ```bash
   cd web && npx vercel@latest deploy --prod
   ```
   In the Vercel project, add a Postgres database (it sets `DATABASE_URL`), then set these environment variables
   and redeploy:
   - `APP_PASSWORD`: the password for the page
   - `SESSION_SECRET`: any long random string
   - `WORKER_TOKEN`: another long random string

5. **Connect the Mac worker**
   ```bash
   cp .worker.env.example .worker.env   # set APP_URL and WORKER_TOKEN
   ./scripts/start_worker.sh            # or ./setup.sh --autostart to start it at every login
   ```
   The page shows "Mac online" when the worker is connected. Jobs you queue while the Mac is off run when it is back.

## Using it

- **New application:** paste a job link in the web app (or run `/apply-job <url>` in Claude Code).
- **Roles for you:** runs each morning after `discover_hour`, or click **Find roles now**. **Build application**
  turns a suggested role into a full application.
- **Apply tab:** **Fill form** fills the application in Chrome on your Mac. Answer the "Needs you" questions in
  the page, then click **Update form with my answers**. **Show filled form on my Mac** brings the filled tab to the
  front so you can do the bot check and consent yourself. You submit, or you click **Submit application** in the
  app to have it submit after one more fill.
- **Chat:** ask for edits to one application. Corrections about you are saved to your profile.

## Safety rules built in

- Never submits without your explicit action for that application.
- Never sends email or LinkedIn messages; every message is a draft for you to send.
- Never creates accounts, types passwords, solves CAPTCHAs or bot checks, or accepts terms or consent for you.
- LinkedIn is read-only: no Connect, Message, Follow or InMail clicks, and a small page cap per run.
- Never invents contacts or guesses email addresses; every person needs a source.

## Limits and caveats

- Automated browsing of LinkedIn may conflict with LinkedIn's User Agreement. The people step is light and
  read-only, but you use it at your own risk. You can skip it with `--no-apply` and no Chrome connection.
- Job-board APIs and careers sites change; a board that fails is skipped and listed in the run stats.
- Quality depends on your profile. The tool will not make up what is not there, by design.
- Claude usage counts against your own Claude plan.

## Privacy

Your profile, applications and the role finder's results stay on your Mac and in your own database. The worker
talks only to your own Vercel app, public job boards, and sites you or the job links point to.

## License

MIT. See [LICENSE](LICENSE).
