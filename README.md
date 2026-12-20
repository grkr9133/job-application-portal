# JobPilot: a personal job application portal

JobPilot helps you apply for jobs faster. It runs on your own computer and does the repetitive parts of a job search:

- **Finds new jobs** at the companies you choose, as soon as they're posted.
- **Ranks them**, so the jobs that fit you best are at the top.
- **Fills in application forms** for you: your name, contact details, resume upload and the usual screening questions.
- **Keeps track** of every application, from "found" to "offer".

You stay in control. By default JobPilot fills in the form and **you** check it and click Submit. It is free to use;
AI features are optional (see [Free or paid AI](#free-or-paid-ai)).

> JobPilot is a personal tool. It's meant for one person applying to jobs for themselves, on their own computer.

---

## How it works

```
 Companies you pick         JobPilot                              You
 ──────────────────         ────────                              ───
 Their job boards  ──▶  1. Finds new openings
                        2. Keeps the ones matching your search
                        3. Scores how well each one fits you
                        4. Prepares your resume (and cover letter)
                        5. Opens the application and fills it in ──▶  Check it, click Submit
                        6. Records it as Applied              ◀──   (or let it submit for you)
```

1. **Finding jobs.** Tell JobPilot which companies you'd like to work for. It checks their job boards every few hours.
   It works with the four systems most tech companies use for their careers pages: Greenhouse, Lever, Ashby and
   Workday. You can also add any job by pasting its link.
2. **Matching.** You list the job titles and locations you want, e.g. "Software Engineer" in "New York" or remote.
   Only matching jobs are shown.
3. **Fit score.** Each match gets a score from 0 to 100, showing which skills from the posting are on your resume and
   which are missing.
4. **Getting ready.** The job is prepared with your resume and, if you like, a cover letter. With AI turned on, both are
   rewritten for that specific job.
5. **Applying.** A browser window opens on the company's application page with everything filled in. Filled fields are
   outlined green. Anything JobPilot couldn't answer is outlined orange and listed for you.
6. **Tracking.** When the company's "thank you for applying" page appears, the job moves to **Applied**. You can move
   it on to Interviewing, Offer or Rejected yourself.

---

## What you need

- A Mac, Linux or Windows computer.
- **Python 3.11 or newer.** Check with `python3 --version`; if needed, download it from
  [python.org](https://www.python.org/downloads/).
- About 1 GB of disk space, for the app and the browser it uses to fill in forms.

No account, sign-up or payment is needed.

---

## Install (one time)

Open a terminal (on a Mac: the **Terminal** app) and run:

```bash
# 1. Download the project
git clone https://github.com/grkr9133/job-application-portal.git
cd job-application-portal

# 2. Create a private Python environment for it
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

# 3. Install JobPilot and the browser it uses
pip install -e .
playwright install chromium
```

## Start it

Each time you want to use JobPilot:

```bash
cd job-application-portal
source .venv/bin/activate          # Windows: .venv\Scripts\activate
jobpilot serve
```

Your web browser opens **http://127.0.0.1:8765**. That address is only reachable from your own computer. Keep the
terminal window open while you use the app, and press **Ctrl+C** in it to stop.

---

## First-time setup (about 10 minutes)

The dashboard shows a checklist. Work through it in this order:

| Step | Where | What to do |
|---|---|---|
| 1 | **Profile** | Fill in your name, email, phone, location, links, work authorization and salary expectations. These go into every application. |
| 2 | **Profile → Master resume** | Upload your resume as a PDF. Its text appears below; tidy it up if anything came out jumbled. |
| 3 | **Settings → AI** | Leave it on **Off** (free), or pick another option. See [Free or paid AI](#free-or-paid-ai). |
| 4 | **Settings → Jobs you want** | List the job titles you want (one per line), titles to skip (e.g. "Intern", "Manager") and locations. |
| 5 | **Companies** | Type a company name, e.g. "Stripe", and click **Find job board**. Repeat for every company you're interested in. |

New matching jobs then appear on the **Dashboard** and the **Jobs** page.

---

## Everyday use

**Apply for a job**

1. Open a job from the Dashboard or the Jobs page.
2. Read the fit score and the description.
3. Click **Get ready to apply**, or **Tailor resume & cover letter** if AI is on.
4. Click **Fill in the application**. A browser window opens with the form filled in.
5. Check the form, fix anything outlined orange, and click the site's **Submit** button.
6. JobPilot sees the confirmation page and marks the job **Applied**.

**Let it run on its own (Autopilot).** In **Settings → Autopilot**, turn on *Run autopilot on a schedule*. While the
app is open, it then:
- checks your companies every few hours;
- scores the new jobs;
- gets the best matches ready, so they wait for you under **Ready to apply**.

**Let it submit for you (optional).** Also under Settings → Autopilot, *Submit for me* makes Autopilot fill in and
submit applications by itself, up to a daily limit you choose. It stops and asks for you (**Needs you**) whenever:
- a question can't be answered confidently;
- a CAPTCHA or sign-in page appears;
- the form asks you to accept an agreement (unless you allow that in Settings).

Try a few applications in the normal way before turning this on.

**Teach it your answers.** Many forms ask the same questions, such as "How did you hear about us?" or "Are you willing
to relocate?". Save your answers on the **Answers** page, and JobPilot uses them on every form from then on.

---

## Free or paid AI

JobPilot works without any AI. Choose under **Settings → AI**; you can switch at any time.

| Option | Cost | What you get |
|---|---|---|
| **Off** (default) | Free | Fit scores from matching keywords. Applications use your own resume, plus a cover letter template you can write in Settings. Questions are answered only from your profile and saved answers; anything else waits for you. |
| **Local AI** | Free | A small AI model running on your own computer writes tailored resumes, cover letters and answers. Slower and less polished than Claude. Nothing leaves your computer. |
| **Claude** | Paid per use | The best results: accurate fit scores, well-tailored resumes and cover letters, and thoughtful answers to open questions. |

**Setting up Local AI**
1. Install [Ollama](https://ollama.com) and open it.
2. In a terminal, run `ollama pull qwen2.5:3b` to download the model (about 2 GB).
3. Choose **Local AI** in Settings. The Settings page shows whether the model is ready.

On a computer with 8 GB of memory, stay with small models like this one.

**Setting up Claude**
1. You need a [Claude Console](https://console.anthropic.com) account. Usage is billed to it; a claude.ai
   subscription doesn't cover it.
2. Run `ant auth login` to sign in, or create a file named `.env` in the project folder containing
   `ANTHROPIC_API_KEY=your-key`.
3. Restart JobPilot and choose **Claude** in Settings.

To limit spending, set a monthly limit in the Console and lower *Score at most* and *Tailor at most* in Settings.

**AI is told not to make things up about you.** When AI is on, it may use only facts from your resume and profile: no
invented skills, jobs or numbers. Still, read tailored resumes before you send them.

---

## Your data and privacy

- **Everything stays on your computer**, in the `data/` folder: profile, resumes, job list and saved answers. Nothing is
  uploaded to any JobPilot server; there isn't one.
- **Job boards** only receive ordinary requests to read their public job listings.
- **Your profile and resume are sent to an AI only when you choose Claude.** With Off or Local AI, nothing goes to an
  AI service.
- **The app only accepts connections from your own computer**, and blocks requests from other websites.
- **JobPilot never types passwords.** When a site needs you to sign in (common with Workday), sign in yourself once in
  JobPilot's browser window, and it's remembered.
- The `data/` folder and `.env` file are never included in git, so your personal information can't be pushed by
  accident.

---

## Good to know (limitations)

- **CAPTCHAs.** JobPilot doesn't solve CAPTCHAs or hide that it's automated. When one appears, the job waits for you.
- **LinkedIn and Indeed** aren't searched, because their terms forbid automated access. Paste the link of any job you
  find there and JobPilot can still track it, and fill it in if the application form is on the company's own site.
- **Workday** applications usually need an account with each company, so sign in once per company. Workday also limits
  how quickly its listings can be read, so large Workday boards update slowly.
- **Other application systems** (iCIMS, SmartRecruiters, BambooHR and more) aren't watched automatically. Paste a job
  link and JobPilot fills in what it can.
- **JobPilot only runs while it's open.** Autopilot works while `jobpilot serve` is running and your computer is
  awake.

---

## Frequently asked questions

**Is it free?** Yes. Only the optional Claude AI setting costs money, and you choose it yourself.

**Will it apply to jobs without asking me?** Not unless you turn on *Submit for me*. By default you click Submit
yourself every time.

**What if a form asks something it doesn't know?** The field is outlined orange and listed on the page. Answer it
there, and save the answer on the Answers page so it's filled in next time.

**Where are my tailored resumes?** On each job's page under *Resume and cover letter for this job*. The PDFs are also
in `data/files/job-<number>/`.

**How do I back up or move my data?** Copy the `data/` folder.

---

## Command-line use (optional)

Everything is in the web app, but you can also use these commands:

```text
jobpilot serve                         start the app (add --no-autopilot to keep autopilot off)
jobpilot add-company "Stripe"          watch a company (a name or its job board link)
jobpilot add-job URL                   add a single job
jobpilot sync                          check all companies now
jobpilot jobs [--status ready]         list jobs, best fit first
jobpilot prepare JOB_ID                score a job and get it ready
jobpilot apply JOB_ID [--mode auto]    fill in (or submit) an application
jobpilot autopilot                     run one autopilot pass now
jobpilot inspect URL                   show how a form is read, without filling it in
```

---

## For developers

**Project layout**

```text
jobpilot/
  sources/      readers for Greenhouse, Lever, Ashby, Workday and any web page
  sync.py       checks company job boards for new and closed jobs
  matching.py   which jobs match your search
  ai.py         AI tasks (scoring, tailoring, cover letters, answers); picks Off, Local or Claude
  rules.py      the free no-AI mode: keyword scores, answers from your profile
  local_ai.py   the free local mode (Ollama)
  documents.py  turns resumes and cover letters into PDFs
  pipeline.py   per-job steps: score, then prepare
  apply/        browser form filling: scanner.js reads a form, fields.py decides each value, engine.py drives it
  autopilot.py  the scheduled pipeline
  web/          the local web app (FastAPI, Jinja templates)
  cli.py        the jobpilot command
tests/          automated tests
data/           your personal data (created on first run, never committed)
```

**Running the tests**

```bash
pip install -e '.[dev]'
python -m pytest
```

The tests use local copies of job board data and a real headless browser on test forms. They need no internet
connection and no AI account.

**Settings in `.env`** (optional; see `.env.example`)

| Variable | What it does |
|---|---|
| `ANTHROPIC_API_KEY` | Claude API key, if you use Claude and don't sign in with `ant auth login` |
| `JOBPILOT_MODEL` | Claude model to use (default `claude-opus-5-5`) |
| `JOBPILOT_DATA_DIR` | where your data is stored (default `./data`) |

---

## License

MIT: free to use, change and share. See [LICENSE](LICENSE).
