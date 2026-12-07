# Changelog

All notable changes are listed here. Versions follow [semantic versioning](https://semver.org/): 0.x.y while the project is young.

## [Unreleased]

### Added
- **Veterans' preference now explains itself.** Under **Profile → Military background → Federal hiring → Veterans' preference** a short hint says what it is (extra points or priority for federal jobs), who generally gets 5 or 10 points, that retirees at O-4 and above generally don't qualify unless disabled, which documents show it (DD-214; SF-15 and proof such as a VA letter for 10-point), to leave it at None if unsure, and that it is never sent to the AI and only adds the USAJOBS veterans hiring path. The wording rests on OPM's FedsHireVets and Vet Guide pages and is the same in the Apple app. Spec section 24 (0.30.0); `military.VET_PREFERENCE_HELP`.

### Changed
- **USAJOBS no longer searches the hiring path for people with disabilities unless you turn it on.** Before, setting "Service-connected disability rating 30% or more" to Yes made every USAJOBS search also ask for jobs open under that hiring path, which tells USAJOBS (along with the email you registered your USAJOBS key with) that you use it. That is now your choice: **Profile → Military background → Federal hiring → Search USAJOBS jobs open to people with disabilities**, a switch that is off until you turn it on and can only be turned on when the 30% rating is set to Yes. **If you had the 30% rating set, the disability path stops being searched after you update; turn the new switch on if you want it back.** The veterans and National Guard & Reserves paths are unchanged. Like the other federal hiring fields, the new setting is never sent to the AI. The "Worked out from your service" list shows the paths that will actually be searched. Spec section 24 (0.29.0); `military.FEDERAL_FIELDS`, `military.is_on`, profile field `disability_path`.
- **The jobs spreadsheet (Export CSV) no longer lets a cell run as a spreadsheet formula.** Job details come from job boards and employer sites, so a posting titled like `=HYPERLINK(...)` could run when you opened the file in Excel, Numbers or Google Sheets. A value that starts with `=`, `@`, a tab or a carriage return now gets a single quote (`'`) in front, and so does one that starts with `+` or `-` and isn't a plain number (so `-5` and `+3.2` stay as they are, `-Senior` gets the quote). Your own notes keep a leading `-` or `+` as typed ("- called the recruiter", "+1 321 555 0100"); a note starting with `=` or `@` still gets the quote. Normal job data never starts this way, so most files are unchanged. This is the same rule the Noble Search Apple app uses, so both apps export the same file. Spec section 27 (0.29.0); `listview.guard_formula`.
- More of the app's rules are now pure functions in the shared spec, with no change in behavior: the CSV export (`listview.export_csv`, `EXPORT_FIELDS`, `EXPORT_FILENAME`; `app.export_csv` calls it), what pressing a status button does (`listview.status_after_tap`), the setup bar (`listview.setup_bar`, a twin of `refreshSetupBar` in `static/index.html`), the closed-postings summary on the Search page (`closures.summary_from`, which `closures.summary` now calls with the same rows its SQL read), the resume a draft follows (`drafts.template_choice`), the title-rule preview (`insight.preview_from`) and the USAJOBS nationwide note (`sources.NOTE_NATIONWIDE`). New `tests/test_spec_backlog.py` checks each against what the app did before.
- **The morning email's sections are in a new order: closing soon now comes right after top picks.** Both the plain-text and the HTML email now go: top picks, closing within 7 days, also new (with the Low-fit line), closed since the last search, then sources ("New jobs by source" and "Couldn't read"), as spec section 6 states. Before, closing soon came last (after closed), and in the plain text "New jobs by source" came first, right under the opening line; it now sits with the other source lines at the end, as in the HTML email. Nothing else changed: same jobs, wording and caps. The summary is now worked out by a pure function, `notify.summary_sections` (with `order_new`, `pick_rank`, `closing_soon`, `closed_line` and the constants `SECTION_ORDER`, `CLOSING_SOON_DAYS`, `CLOSING_SOON_MAX`, `CLOSING_SOON_FITS`, `LOW_COMPANIES_MAX`, `ERROR_MAX_TEXT`, `ERROR_MAX_HTML`, `CLOSED_FILLED_STATUSES`), which `build` renders, so the shared spec can test it. The ntfy push text is unchanged (it has no sections).
- The jobs list rules (search box fields, fit / where / new-only filters, tabs and counts, the four sorts, every card pill and line and its wording) are now written down in the shared spec (section 27) so the Apple app matches them. They still run in the browser (`static/index.html`); the new `listview.py` is a pure Python twin of that code, kept in step by `tests/test_listview.py`, and `app.list_jobs` now calls `listview.decorate` for the fields the server adds (days up, apply fast, near home, watch, keep window). `profile_store.SELF_HOSTED_ONLY_SETTINGS` / `SELF_HOSTED_ONLY_ENV` list the settings and environment that exist only in the self-hosted app (provider and Ollama, the morning email and SMTP, ntfy, the job-board plan and budget, `MAX_AGE_DAYS`, port, password, Docker), so other clients don't copy them. No change in behavior.
- **Resume and application drafts now get your military background.** Both prompts carry the same `# MILITARY BACKGROUND` block as the fit rating (built once, by `military.military_block`, which the fit prompt now uses too), after your profile lines and before your notes and inventory; it is left out when no military field is set. Veterans' preference and the 30% disability rating stay out, as in the fit prompt. Each prompt's translate rule now also tells the model to use that block to put rank, occupation codes, schools and scope of command into civilian terms and level, and never to copy a military code, school name or acronym without its civilian meaning. Military-earned certifications appear both in `Certifications held:` and in the block, as in the fit prompt. Spec sections 7.1 and 7.2.
- **Resume and application drafts no longer miss certifications you hold.** Both prompts now carry the same `Certifications held:` line as the fit rating, right after your clearance (built once, in the new `career_inventory` module, from your inventory's Certifications section and your military-earned certifications). Their truth rule now says that certifications, degrees and clearances you list are held and may be used, must never be reported as missing or as a gap, and must never be added when not listed; and that your inventory's "Gaps / to fill in" section is open questions, not things you lack. The drafts still get the whole inventory, gaps section included. Spec section 7.
- Rules the Apple app needs are now pure functions in the shared spec, with no change in behavior: the screening-question cap (`apply.screening_questions`: one per line, at most 25, the rest dropped), the fit backlog order (`fit.backlog`), the drafts library (`closures.library_view`), the draft error messages (`drafts.*_ERROR`) and the search budget's weeks-per-month (`sources.WEEKS_PER_MONTH`).
- **Fit rating no longer misses certifications you hold.** The fit prompt now has a `Certifications held:` line near the top, built from your career inventory's Certifications section and your military-earned certifications (bullets and bold removed, notes skipped, duplicates dropped). The rater is told to check that line, your military background and your inventory before calling a certification, degree or clearance a gap, and that holding one of several alternatives ("CISSP/CISM/CCSP") meets the requirement. The inventory's "Gaps / to fill in" section (open questions for you, not facts) is left out of the fit prompt; resume and application drafts still get it. Spec section 5.
- **Rate / Re-rate on one job uses the stronger model.** A rating you ask for on one job (Rate or Re-rate Fit on a job, or after pasting a description) now runs on the Claude model set for drafts; ratings of the whole list and automatic ratings still use the cheaper fit model.
- How a job found again is merged with the stored one (`search.merge_job`) and the LinkedIn rules for stored jobs (`sources.linkedin_cleanup_action`, `sources.linkedin_view`, `search.LINKEDIN_PASTE`) are now pure functions and part of the shared spec (section 26), so the Apple app follows the same rules. No change in behavior.
- The 30-day cleanup rule (how long a job stays in your list, with its drafts, unless you marked it Interested, Applied, Interviewing or Offer) now lives in `closures.keep_rule` and is part of the shared spec (section 25), so the Apple app follows the same rule. No change in behavior, except that a job whose date can't be read is now always kept.

### Added
- **iCIMS career sites are read directly.** An employer whose careers address looks like `careers.company.com/careers-home/jobs` (iCIMS, common among government contractors) is now read from its own job list on every search, newest first, with pay, clearance and remote tags. Before, these sites fell back to the sitemap, which is often missing or broken (GovCIO's answered 404). Find job board recognizes them too.

### Changed
- **Seniority words are now a switch, a level and a list per level** (Search → What counts as a match), matching the Noble Search Apple app. **Require a seniority word** (on by default) keeps only titles with one of the words; off keeps any title, so you get many more results. **Level** picks *Executive & senior leadership* (default) or *Manager & senior professional*. Each level has its own word list, shown one plain word or phrase per line; your edits to one level are kept when you switch to another, and **Reset to default** appears once a level has been edited. The old "Start from a preset" menu and its "Replace the title list?" question are gone. Existing settings carry over unchanged: a custom list becomes your edited *Executive* list (or the level it matches), and "*" turns the switch off. Skip words work as before.

## [0.4.1] — 2026-11-10
Your personal details hidden from the AI, LinkedIn handled the way LinkedIn requires, an About page with support links and policies, and an update check.

### Added
- **About.** **Settings → About**, also linked from the footer, shows your version and update status, the website, the support email, links to report a bug or ask for an employer, release notes, the privacy and security policies, the license, where the job data comes from, and ways to support the project. The version also appears at the bottom of every page and in `/health`.
- **Update check.** Once a day the app asks GitHub for the latest release, with one anonymous request and nothing about you sent. When a newer version is out, a banner links to what's new and how to update, and **Dismiss** hides it until the next version. It never installs anything. **Check now** and an on/off switch are in Settings → About. The privacy policy now describes this request.
- **Your personal details are hidden from the AI.** Before a fit rating, draft or suggestion is sent to Claude (or a local model), your name, street address, phone, email and LinkedIn link are swapped for placeholders like `{{NAME}}`, and the real values are put back in on your computer when the reply comes in. Other people's contact details in a posting get their own placeholders. Your clearance is sent as level and status only (e.g. "Active TS/SCI"). Polygraph and investigation details are removed from your profile, resumes and career inventory, while a posting's own clearance requirements are sent unchanged so fit ratings can still flag them. The one troubleshooting copy of a failed reply is saved with placeholders too. On by default; **Settings → Claude API → Hide my personal details from the AI** turns it off. New **PRIVACY.md** explains what is stored where, what leaves your machine and to whom, what is hidden from the AI, what Anthropic keeps, logs, and how to delete your data (linked from the README and the setting). The README's *Privacy and security* section also explains what Anthropic keeps under your own account's terms (30 days by default, no training, longer if flagged, zero retention only with your own agreement).

### Changed
- **LinkedIn postings are off by default, and title-and-link only when on.** LinkedIn doesn't permit showing its job details in apps like this. Job-board results published by LinkedIn are now dropped inside the search, before anything is saved or shown. **Include LinkedIn postings** (Search page → Schedule) turns them on after a confirmation explaining the limits; your confirmation and its time are recorded. When on, a LinkedIn job shows only its title, its company and an **Also listed on LinkedIn ↗** link. Paste the description yourself into Resume & apply to draft a resume, because Noble Search never opens LinkedIn pages. Jobs that are also on an employer's site keep the employer's details and gain the LinkedIn link. LinkedIn jobs are still rated from their title and company, flagged **⚠ Title-only rating — paste the description for a full rating**; **Rate with this description** in Resume & apply saves your pasted description and re-rates the job in full. On upgrade, jobs known only from LinkedIn are removed once (watchlist ones are reduced to title, company and link). See the README's *LinkedIn postings* section.

### Fixed
- **Re-posting sites skipped:** jobleads.com, jobmesh.io and trabajos.univision.com are now on the default JSearch skip list. They pass JSearch only a ~500-character teaser and hide the full posting behind a JavaScript sign-up page, so fit ratings ran on almost nothing and "Fetch posting" failed with "loads its text with JavaScript". Existing installs keep their saved list: add these under **Search → Job-board searches (JSearch) → Skip these re-posting sites**.

## [0.4.0] — 2026-11-09
Know when postings come down — and which employers you need to apply to fast. Plus per-job resume choice and sturdier drafts.

### Added
- **Closed postings and the ⚡ apply-fast signal.** Every search notices postings that were taken down. A job gone from the employer's own hiring system (Workday, Greenhouse, Lever, Ashby, SmartRecruiters, BambooHR, Eightfold, sitemaps) or from USAJOBS is marked closed right away. Watchlist jobs also get a posting-link check. **Posting closed?** on any card covers LinkedIn, Indeed and anything else the app can't check, and **↺ Reopen** undoes it. Closed jobs stay in their tab, dimmed, at the bottom, labeled with how long they were up and how early they closed. A starred or applied job that closes says *likely filled — follow up or move on* and is listed in the morning email under **Closed since the last search**. After 5 closures, employers whose postings usually come down within 10 days get **⚡ Usually closes in ~N days** on new jobs, on the card and on morning-email top picks. Safety rules keep failed or partial reads, first reads, settings changes, title-rule changes and older jobs from closing anything by mistake, and a closed job that reappears on its employer's site reopens as a repost. A small closure record outlives the 30-day cleanup. New **Closed postings** box on the Search page. See [docs/closed-postings.md](docs/closed-postings.md).
- **Why a watchlist job is "Not for me".** Moving a starred or applied job to *Not for me* asks why: certifications, specific skills, salary, location, other, plus an optional note. It's optional and skippable, and Inbox triage never asks. Totals show in the Search page's *Closed postings* box.
- **Pick the resume to follow, per job.** The Resume & apply pane now has a **Follow** menu next to the model choice: keep your default template (Profile → Resumes) or pick another uploaded resume for this one job — say, a program-manager resume for a non-executive role. The pick sets the draft's layout, section names and wording, and which resume the application text leads with. Each draft shows which resume it followed.

### Upgrading
- Closures start the day after the first search on this version: that first search only learns each source's listings. ⚡ chips appear once an employer has 5 closed postings. No settings to change.

### Fixed
- **Drafts failing with "invalid JSON" when the reply was cut off.** A long resume could run past the reply limit (some models also use part of it to think first), and the half-finished reply looked like broken JSON. Drafts now get twice the room (16,000 tokens), a cut-off reply is detected and asked for again with 32,000, and the error says plainly when a reply was too long. Fit rating gets more room the same way.

## [0.3.1] — 2026-10-09
Drafts that look like your own resume, a problems log, and no more drafts failing on a stray comma.

### Added
- **Problems log** (Settings → Problems log): errors and notable events in one place — sources that failed, jobs that couldn't be rated, drafts that failed, email problems, and each search's result. Saved in your data folder as `logs/noble-search.log` (rotates at 1 MB), also shown by `docker compose logs`. Keys and passwords are never written to it.
- **Drafts look like your template resume.** The resume marked **Layout template** now sets the whole look of every draft, not just fonts and margins: section headings (lines, shading, color, caps), the name and contact line, employer and job-title lines, the scope line, bullets (including a labeled bullet like *Key Accomplishment:*), and the section names and their order. It also follows the template's shape: one line per job when the template does that (written in the template's own order and separators), a headline above the first heading, an unnamed bullets section such as *Selected Key Results*, bullets-only *Additional* sections, and as many Education lines as the template uses. No section is added that the template doesn't have (technology skills join the skills list). Symbol-font bullets (Wingdings arrows and squares) become a plain • so hiring software reads them. Templates with tables, text boxes or two columns can't be copied cleanly and use the built-in design; the draft's check list says which was used and why.

### Fixed
- **Drafts failing with "Model returned invalid JSON".** Long resume and application drafts sometimes came back with one missing or extra comma, which failed the whole draft. Small slips like that are now repaired automatically, and if the reply still can't be read the draft is asked for once more. The unreadable reply is kept in `logs/` for troubleshooting.
- **Drafts followed an older resume's layout and wording.** The tagged template resume is now given to the writer first as the current resume; other resumes are used for facts only.

## [0.3.0] — 2026-10-08
Smarter, self-explaining search: plain-word matching, job-board searches built from your Profile, a settings check, and "Why didn't I see a job?".

### Added
- **"Why didn't I see a job?"** (Search page, and **Find out why** under the Jobs list): paste a job's link and/or title and it walks the job through every step — already in your list or dismissed, link (re-posting site?), title rules, location, and whether a recent search came across it — and says where it drops out, with one-click fixes. Each run now keeps a record of every title it checked and why it was kept or dropped (last 5 runs).
- **Settings check** on Save (or **Check my settings**): warnings about settings that work against each other (a skip word that blocks your own word, a field word already covered by another, no remote or near-home searches, a home town that can't be read), a test of the titles you want (examples from ✨ Suggest titles, your starred and High-fit jobs) against your rules, and how many titles from the last run would pass. One-click fixes.
- **How each search is doing:** for each job you look for on job boards, what the boards returned, what you kept and what was new over the last runs; searches that find nothing are flagged.
- **Federal jobs posted nationwide** (USAJOBS): optionally keep senior postings filled "anywhere" (Multiple locations, Location negotiable…), marked **relocation required** — for any agency, or only agencies with offices near you (✨ Suggest agencies).

### Changed
- **Job-board searches are now "jobs to look for".** List just the job (*director of IT*); the app searches it near home and/or remotely from your Profile work modes. No more `{home}` or "remote" in the lines. Existing search lines are converted automatically; lines naming another place move to **Advanced: exact searches**.
- **Monthly request limit:** set what your plan allows (200 on the free plan). If there are more searches than fit, they take turns from run to run instead of running out the month early. The page shows exactly what runs.
- **Plain-word matching** for seniority, field and skip words: any case, whole words only, singular and plural (*program* = *programs*), common endings (*engineer* = *engineering*, *intern* = *internship*) and *cyber…* compounds. Short words like *IT* and *AI* match only as whole words. Lines containing `\ | ( )` are still used as patterns, so existing lists keep working.
- ✨ Suggest titles now gives plain words, and ✨ Suggest jobs gives job titles only.

### Fixed
- The Jobs page **Near home** filter only recognized Florida. It now uses your home town and towns list, for any state.
- **Fit rating: "Model did not return JSON".** A long reason could run past the reply limit and cut the answer off. Rating now allows more room and retries twice, asking for JSON only.


## [0.2.1] — 2026-10-04
Security fixes from GitHub code scanning (10 high alerts). No change to how the search works.

### Security
- **Resume files stay in their folder.** Every resume upload, delete and lookup now checks that the file path is inside the resumes folder and refuses anything else. File names were already cleaned, so this is a second safeguard.
- **Exact website matching.** Checks for Greenhouse, ADP and Indeed links now accept only those sites and their subdomains, not look-alike names that merely contain them (e.g. `evilgreenhouse.io`).

### Upgrading
Run `./scripts/update.sh` (your data and settings are kept).

## [0.2.0] — 2026-10-04
Military background and AI title suggestions, plus the fixes and progress feedback from the first fresh-install test (these were prepared as 0.1.2, which was never published).

### Added
- **Military background on the Profile:** branch and rank / pay grade picked from lists (ranks change with the branch — Army, Marine Corps, Navy, Air Force, Space Force, Coast Guard, Guard/Reserve, federal civilian GS/SES — with "Other — type it"), occupation codes (MOS, AFSC, NEC, rating, designator) and skill identifiers (ASI, SQI, SI). Used by title suggestions, search suggestions and the fit rating.
- **✨ Suggest titles:** the AI translates your service and your whole career inventory (or, if you have none yet, your uploaded resumes) into civilian titles and proposes seniority words, field words and skip words to tick; add them to your lists or replace them, and edit freely.
- ✨ Suggest searches also reads the whole career inventory (it was cut at 3,000 characters) and falls back to your resumes.
- **Field words:** a new optional list — a job's title must contain a seniority word *and* a field word (e.g. "Director" + "Cyber"). Keeps out right-level, wrong-field jobs such as "Director of Nursing". Applies to senior federal jobs too.
- **Progress box** on the Jobs and Search pages while a search or rating runs: the current step (search sources → rate fit & gaps → ready), the source or job being worked on, a progress bar, an estimated time left, and a reminder that it keeps running if you close the page. First searches are flagged as the slow one (15–30+ minutes).
- **Stop search** button (progress box, Search page and Jobs header). Jobs found so far are kept and rated; no summary email is sent for a stopped run.
- **Warnings with one-click fixes:** fit rating turned off while jobs wait to be rated ("Turn rating on & rate them"), and job boards with a key but no searches ("Add searches").
- **Run your first search** button on an empty Jobs page (or **Choose where to search** if nothing is set up yet).
- **Back to Getting started** bar on every page until setup is finished, naming the next step.
- Profile page shows how the search reads your home town ("Search reads this as Melbourne, FL").
- The towns box says you can type or paste your own list; a ✨ Suggest error links straight to the Profile page.

### Fixed
- **USAJOBS searched the whole country.** If the Profile's home town couldn't be read (for example "Melbourne, Florida" or an address without commas), the "near home" federal search ran nationwide and kept hundreds of jobs. Home towns are now read in many more formats, and the near-home search is skipped — with a note in the run summary — until a home town is set.
- **Off-target senior federal jobs.** GS-14+ and SES jobs bypassed the "skip titles" list, so physician and similar jobs got through. The skip list now applies to them, and physician, medical officer, nurse, dentist, pharmacist, veterinarian, psychologist, chaplain, attorney and law clerk are on the default skip list.
- **Typing wiped during a search.** While a search ran, the Search page refreshed every 5 seconds and erased anything typed or pasted (towns, searches) and the ✨ Suggest result. Now only the "Daily search" box refreshes.
- **"Fill in your Profile" stayed unchecked** with no explanation. It now says exactly what is missing (your name, or a home town the search can read), and accepts the home town from either Home location or City, State.

### Upgrading
Run `./scripts/update.sh` (your data and settings are kept). If you saved your own "skip titles" list before, it keeps your version — add the new medical/legal entries yourself if you want them.

## [0.1.1] — 2026-10-03
- Morning email redesigned as a short briefing: top 5 picks with fit, pay and closing-date labels, a "closing within 7 days" box, and a source summary. Reads well on a phone.
- Job boards: links to copycat re-posting sites are never shown (the list is editable on the Search page). Internal-only postings are skipped.
- Sharper fit reasons: what the job is, why you fit it, then the gap.
- License: personal job searching, including contract and consulting work, is stated as a permitted noncommercial use.
- Repository housekeeping: contributing guide, security policy, issue forms, automatic tests, Dependabot, social preview, README badges.
- Docker image now runs Python 3.14. Updated tzdata and the GitHub Actions used by the tests.

## [0.1.0] — 2026-10-01
First public release.
- Daily search of employer hiring systems (Workday, Greenhouse, Lever, Ashby, SmartRecruiters, BambooHR, Eightfold, career-site sitemaps), USAJOBS and job boards via JSearch.
- "Add an employer by name" finder.
- AI fit rating (High / Med / Low) with a civilian-terms reason and gaps.
- Tailored resume drafts (.docx in your own layout, ATS-safe, fact-checked against your Profile).
- Application text for Workday-style forms, plus a keyword gap check.
- Morning email and ntfy push; Draft Library; 30-day retention with a permanent watchlist.
- Getting-started checklist; ✨ Suggest towns and searches; Claude API by default with optional local Ollama.

[Unreleased]: https://github.com/kghaynes/noble-search/compare/v0.4.1...HEAD
[0.4.1]: https://github.com/kghaynes/noble-search/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/kghaynes/noble-search/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/kghaynes/noble-search/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/kghaynes/noble-search/compare/v0.2.1...v0.3.0
[0.2.1]: https://github.com/kghaynes/noble-search/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/kghaynes/noble-search/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/kghaynes/noble-search/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/kghaynes/noble-search/releases/tag/v0.1.0
