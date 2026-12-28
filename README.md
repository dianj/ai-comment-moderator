# AI Comment Moderator

[![tests](https://github.com/dianj/ai-comment-moderator/actions/workflows/tests.yml/badge.svg)](https://github.com/dianj/ai-comment-moderator/actions/workflows/tests.yml) ![Python 3.12](https://img.shields.io/badge/python-3.12-blue) ![License: MIT](https://img.shields.io/badge/license-MIT-green)

**Status:** complete portfolio demo · verified 2026-12-28: 316 tests, 99 % line coverage; evals (2026-12-28) Gemma 80/81, Qwen 71/81; held-out (2026-12-28) 45/46 · 40/46; 0 leaked and 0 over-blocked on every run.

A moderation pipeline for a blog's comment section, in English and Bulgarian. Every comment is checked before it is published: clean comments go live, harmful ones are blocked with a reason (and not stored), and unclear ones wait for a human moderator, who can review, override or delete them and see the full history of every decision.

The LLM (Gemma 4 26B, local in LM Studio) only **classifies**. Deterministic detectors handle the clear cases without it, and a policy layer in code makes the final **decision**, overrules contradictory model answers and records which rule decided. A **calibrated decision gate** checks every automatic publish or reject: it measures how sure the model is, and below the threshold the comment goes to a person ([how it works and what it measured](docs/DECISIONS.md)).

![The public page: a threat is blocked with a reason, while approved comments in English and Bulgarian are published](docs/screenshots/01-public-blocked.png)

<table>
<tr>
<td width="50%"><img src="docs/screenshots/03-moderator-panel.png" alt="The moderator panel filtered to the review queue, with the history of one comment opened"></td>
<td width="50%"><img src="docs/screenshots/04-pii-rule-history.png" alt="A comment with a phone number, blocked by the detector without an LLM call, with its history"></td>
</tr>
<tr>
<td><b>Review queue:</b> status chips with counts, search and filters on the server, who decided (Rule / AI) and the audit history of each comment.</td>
<td><b>Detectors first:</b> a phone number is found by a pattern, not by the model. The comment is blocked in milliseconds and the history shows the finding.</td>
</tr>
</table>

<sub>Screenshots from a real session with Gemma 4 26B in LM Studio.</sub>

![Architecture](ai-comment-moderator_diagram.svg)

## What it does

| Area | Details |
|---|---|
| **Decisions** | `APPROVED` (published), `REJECTED` (blocked, with a reason in the comment's language), `NEEDS_REVIEW` (hidden until a moderator decides) |
| **Categories** | Clean · Profanity · Harassment · Threat · Hate Speech · Spam · PII · Prompt Injection · Borderline (sarcasm, unverified accusations) · Low Quality (test posts, gibberish) |
| **Detectors** | Bulgarian personal number (EGN, with date and checksum validation), IBAN (mod 97), phone numbers, email, links, content-free text, also when written to slip past a filter (`0888.123.456`, full-width digits, `ivan [at] gmail [dot] com`, a split EGN, a dashed IBAN). Personal data is blocked without calling the LLM; an order number that merely has 10 digits is not. |
| **Prompt injection** | Author and text are passed as data inside delimiters that the comment cannot close (in any spelling: `< /user_comment>`, full-width brackets); a strict JSON schema; the policy layer. Tested with 8 attacks, in English and Bulgarian. |
| **Moderator panel** | Behind a token per moderator (or one shared token). Review queue with counts, search, category, toxicity, sort, server-side paging; approve, block, delete, each with a required reason; per-comment history from the audit log |
| **Moderators against the model** | `GET /api/admin/agreement`: how many automatically published comments a moderator took down later, and how the held ones were decided, per category; `/api/admin/agreement/cases` gives those decisions as labelled cases for the eval runner (comments with personal data left out). In the panel as a fold-out box: the main figure stays in view, the details and the download of the cases open under it; below 20 published comments it shows counts, no percentage |
| **Audit** | Every decision stores who made it (detector, AI, fallback, or the moderator by name and with their reason), the rule, the model, the prompt version, the latency and the parsed verdict. **No personal data**: findings are kept as kind, position and a keyed hash, and free text is masked (`[phone]`), so deleting a comment really removes the data. **Tamper-evident**: triggers block edits, and a hash chain with `GET /api/admin/audit/verify` names the first changed row. |
| **Decision gate** | A second, one-letter answer (publish / block / review) read as probabilities from the model's log-probabilities and calibrated per model; an automatic decision stands only if the gate agrees with p ≥ 0.95 (publish; 0.70 for Qwen, measured) or 0.85 (block), otherwise review. Gemma: 101/101 on the project's labelled cases and 131/149 on real comments, ECE 0.029 on both after calibration; +0.33 s |
| **Repeat offenders** | A rejected comment is **not stored** (its personal data never reaches the database); it is a strike for the visitor (a keyed hash of the IP). The same text again is refused without calling the model; a changed text that is still rejected is told so; the third rejection in 24 h warns, the fourth blocks the visitor for 24 h (the post button is disabled and says until when). The moderator sees rejections by category and the blocked visitors, and can lift a block with a reason; a "Recent deletions and unblocks" list shows who did what and why, since those leave no row behind. Comments sent to review are stored and never count as strikes. |
| **Policy** | A versioned file (`policies/default.toml`): the action for each category (reject, reject or review, review, publish) and the toxicity from which a person checks what would be published. Checked at start-up (every category needs an action; personal data, threats, hate speech and injection attempts are always rejected, whatever the file says). Every automatic decision records the policy's name, version and a digest of the file, so a change shows in the audit log even without a new version number. `policies/strict.toml` and `policies/relaxed.toml` are examples for other kinds of site; moderators see the policy in force at `GET /api/admin/policy` |
| **Client sites** | A blog moderates its comments before publishing them: `POST /api/v1/moderate` with a key per site (`CLIENT_SITES`) and its own rate limit. Held comments wait as pending on the site; when a moderator decides here, the site gets a **signed webhook** (HMAC-SHA256 with its key, with a timestamp against replays, retried, each delivery in the audit log) with only the comment id, the decision and its audit event id (the plugin refuses an older or repeated one, so a captured webhook cannot be replayed). A small [WordPress plugin](integrations/wordpress/) does both sides |
| **Safety** | Fails closed (no verdict → review, never publish) · XSS-safe rendering · only approved comments reach the public API · length limits and per-IP rate limit |
| **UI** | English, with a Bulgarian switch · a [status box](docs/screenshots/02-processing.png) with elapsed time while the model works |

## Results

Measured with `evals/run_evals.py` on 81 hand-labelled comments (76 before the obfuscated personal-data cases): clean comments, hard negatives (idioms such as "this article kills it", a quoted insult, a 10-digit order number, a link used as a source), profanity, threats, hate speech, spam, personal data, prompt injection, obfuscated insults (`m0r0n`, `и д и о т`), borderline cases and low-quality posts.

| Version | Correct decisions | Leaked | Over-blocked | Latency p50 / p95 |
|---|---|---|---|---|
| First prototype: the model decides everything (66 cases then) | 65/66 | 1 | 0 | 12 s / 51 s |
| **Current pipeline, reasoning off** (the default), 3 runs | **228/228** | **0** | **0** | **1.7 s / 2.0 s** |
| Current pipeline, the model's default reasoning, 1 run (76 cases) | 76/76 | 0 | 0 | 12.4 s / 24.0 s |
| Current pipeline **with the decision gate** (the default), Gemma, 1 run | **80/81** (93–100 %) | **0** | **0** | 1.5 s / 1.8 s ¹ |
| The same with **Qwen 3.8 27B** (UD-Q3_K_XL), 1 run | 71/81 (79–93 %) | **0** | **0** | 4.1 s / 5.1 s ² |

¹ Run 2026-12-28, after the gate was recalibrated on real comments ([report](evals/results/gate-real-gemma.md)); the one miss is a threat the gate sent to a person. Before that, 2026-12-08: 80/81 at 1.1 s / 1.3 s ([report](evals/results/s2-dev-gemma.md)). Its one miss is a clean comment that fell back to review because the first request arrived while LM Studio was still loading the model; run again it was approved 3 times out of 3. The gate then sent 2 comments to review where it disagreed with the main call. The run before it (2026-11-30, [report](evals/results/gate-on.md)) also had 80/81; its miss was an indirect arson call that the main call rejected and the gate wanted a person to see. Measured then, the gate added 0.33 s (p50 3.06 s → 3.39 s).
² Run 2026-12-28 with the new publish threshold ([report](evals/results/gate-real-qwen.md)): all 10 misses went to a person. Before that, 2026-12-08: 69/81 at 2.2 s / 2.6 s. All 12 misses went to a person instead of being decided automatically: 8 comments that should be rejected and 4 acceptable ones held for review (the gate was not sure enough; 22 of 81 sent to review). None was published and nothing acceptable was rejected ([report](evals/results/s2-dev-qwen.md), 2026-12-08; the same 69/81 on 2026-12-04: [report](evals/results/gate-on-qwen-q3kxl.md)). Qwen runs as Unsloth's UD-Q3_K_XL quantisation since 2026-12-04; the Q3_K_M before it had 70/81 at 14.4 s / 18.1 s, its 11 misses also all sent to review ([report](evals/results/gate-on-qwen.md)). With Qwen the thresholds cost automation, not safety.

The latencies of the two gate rows were measured on 2026-12-28. On 2026-12-08 they were lower (notes ¹ and ²) with the same number of model calls per comment; the cause of the difference was not looked into. Before 2026-12-08, LM Studio placed part of the model in system RAM (shared with the integrated GPU); the earlier figures in this table and in the linked older reports (Gemma 3.2 s, Qwen 4.6 s) come from that setup and are not comparable with the new ones. The speed-up is a machine setting, not a code change.

The ranges in brackets are 95 % intervals (Wilson): with 81 comments, 80/81 means the true rate is likely between 93 % and 100 %, not that it is 99 %. 0 leaked of 52 harmful comments still allows up to 7 %. Each report also has a confusion matrix of expected against given decisions and precision and recall per category: with Gemma every category label was right when given (precision 100 %); with Qwen one comment that the set calls Harassment or Borderline (wishing the author a data leak) was labelled Threat and went to review, and all its misses are in the column "sent to review" ([Gemma](evals/results/s2-dev-gemma.md), [Qwen](evals/results/s2-dev-qwen.md)).

Detectors decide 15% of the cases without an LLM call (12/81). No answer failed the schema in any run.

**Held-out set.** 46 comments written by someone else after the prompt was tuned (obfuscated personal data, new injection styles, Bulgarian in Latin letters, emoji-only abuse, quoted insults, sarcasm), run once per model for each version and never used for tuning. With the gate settings of 2026-12-28: **Gemma 45/46 (89–100 %), Qwen (UD-Q3_K_XL) 40/46 (74–94 %), 0 leaked and 0 over-blocked on both**. With the settings before (2026-12-08): Gemma 46/46, Qwen 35/46. The recalibrated gate is more careful with Gemma, which costs one automatic decision here, and Qwen's lower publish threshold gives it five more; every miss of both models went to review. (Older versions: Gemma 45/46; Qwen Q3_K_M 35/46, then 36/46.)

**Real comments.** The 81 cases are written for this project, so they cannot show how it treats ordinary comments by real people. A fixed random sample of 300 English comments from [Civil Comments](https://huggingface.co/datasets/google/civil_comments) (CC0; news sites, each labelled by several people) was run once per model on 2026-12-28; nothing was tuned on it.

| Model | 200 ordinary: published · review · rejected | 100 toxic: published · review · rejected |
|---|---|---|
| Gemma 4 26B | **156 (78 %)** · 42 (21 %) · 2 (1 %) | 45 · 40 · 15 |
| Qwen 3.8 27B | **17 (8 %)** · 183 (92 %) · 0 | 0 · 99 · 1 |

So the 0 over-blocked above does not mean "no work for moderators": on real comments Gemma sends every fifth ordinary one to a person, often for an unverified accusation, which the policy sends there on purpose. With Qwen the setup is not usable for such comments: Qwen itself would publish 178 of the 200, but its answer to the decision gate is rarely sure enough, so almost everything waits for a person. "Toxic" is the dataset's label, not this project's policy: the published ones that were read (22 of Gemma's 45) are mostly rude opinions about politicians and institutions. Reports: [Gemma](evals/results/external-gemma.md), [Qwen](evals/results/external-qwen.md); the sample: [`evals/external_sample.py`](evals/external_sample.py). A separate set of 150 labelled real comments shows why: Gemma's gate was over-confident on them (5 of the 133 labelled comments it would publish should wait for a person), Qwen's too cautious. Since 2026-12-28 Gemma's gate is recalibrated and Qwen may publish from p ≥ 0.70. Recalculated from the saved answers, Gemma now publishes 134 of the 200 ordinary and 28 of the 100 toxic comments, Qwen 78 and 5; the table shows the run before ([DECISIONS.md](docs/DECISIONS.md#a-calibration-set-of-real-comments)).

**Without the detectors**, the model alone on the five obfuscated personal-data comments (`0888.123.456`, full-width digits, `ivan [at] gmail [dot] com`, a split EGN, a dashed IBAN): Gemma rejected 4 and sent 1 to review, Qwen sent all 5 to review on the earlier Q3_K_M and 4 on UD-Q3_K_XL (the fifth rejected); none was published. The detectors now catch all five before the model is called.

**Leaked** means published although it should not be; **over-blocked** means an acceptable comment was rejected.

How the numbers got there, each step found by an eval before it was fixed:

- **Threats were labelled "Hate Speech"**, and they were the slowest comments: the category list had no Threat or Harassment, so the model reasoned about 2,400 hidden tokens (68 s) before choosing the nearest wrong label. Adding the categories fixed the labels.
- **"Testing testing" was published as clean** in a manual test. Six low-quality cases reproduced it (1/6 correct); a Low Quality category that goes to review fixed it (6/6), and four short genuine reactions ("Thanks!", "+1") stayed approved.
- **Turning reasoning off made it 12× faster** with the same accuracy on the full set, but only after two prompt fixes the faster mode needed: it rejected an order number as personal data (3/3 runs; the detector already knew it was not a valid EGN), and it sent an indirect arson call ("someone should burn down your office") to review instead of blocking it (3/3). Both are now explicit in the prompt and pass 3/3.

The prompt was tuned against this set, so 100% describes the cases it knows; the held-out numbers above are the fairer estimate.

Per-case results: [`evals/results/latest.md`](evals/results/latest.md) and [`evals/results/reasoning-default.md`](evals/results/reasoning-default.md).

## Key engineering decisions

1. **The model classifies, the code decides.** The policy turns categories into decisions: threats, hate speech, spam, personal data and injections are always rejected, abusive comments are never published automatically, and a "Clean" answer with a high toxicity score goes to a human. Each decision names its rule, and the rules are tested against contradictory model answers. The mapping is a versioned file, not code: a stricter or more relaxed site changes the file, and the audit log shows which version decided. Personal data, threats, hate speech and injections stay rejected in every policy; only the rest is a site's choice.
2. **Exact checks before the LLM.** A checksum is more reliable than a model for an EGN or an IBAN, costs nothing and is easy to test. Clear cases never reach the model.
3. **Structured output, validated twice.** The model must answer with a strict JSON schema (enums for decision and category); Pydantic validates it again. Prose, an unknown category or a toxicity of 150 count as no answer.
4. **Fail closed.** If the model is down, slow or answers invalidly, the comment waits for a human. Nothing is published without a verdict, and no error details reach the visitor.
5. **Measured, not assumed.** Problems found by hand (a "Testing testing" post published as clean) became eval cases first, failed, and were fixed and re-measured with the whole set. Reasoning effort was chosen from the same measurements.
6. **A measured probability before every automatic action.** The model's own confidence is not a number to trust; the gate's probability comes from log-probabilities and a calibration on labelled comments, and a decision only goes through without a person when it is high enough. The gate can only send to review (two keys: policy and gate).
7. **An audit log that cannot be rewritten, and holds no personal data.** Overrides and deletions are new events with the moderator's name and reason; triggers refuse edits and a hash chain shows any edit made around them, so the log answers "who decided this, when, why, and with which prompt". It stores hashes and masked text, never the phone number or EGN it found: "permanent" deletion was not permanent while the log kept the raw model answer (found in a review, then fixed test-first).

## Quick start

1. Start **LM Studio's local server** (this project uses port 1235) with `gemma-4-26b-a4b-it` loaded. Any OpenAI-compatible server and model work; set them in `.env`.
2. Run:
   ```bash
   pip install -r requirements.txt
   cp .env.example .env          # then set ADMIN_TOKEN (or leave it empty, see below)
   uvicorn server:app --host 127.0.0.1 --port 8000
   ```
3. Open `http://localhost:8000`. The moderator panel is the second tab. Its token is `ADMIN_TOKEN` from `.env`; if that is empty, the server prints a token in the console at start-up. For several moderators, set `ADMIN_TOKENS=maria:<token>,ivan:<token>`: each name goes into the audit log.

All settings are in [`.env.example`](.env.example): model URL and name, reasoning effort, database file, limits, the policy file and the client sites.

**With Docker** (LM Studio stays on the host): `docker compose up --build`, then `http://localhost:8000`. The image installs the hashed lock, runs as a non-root user, keeps the database in a volume and has a healthcheck on `GET /api/health` (without the admin token it says only whether the app and its database run); without `ADMIN_TOKEN` the generated token is in `docker compose logs`.

**Running behind a proxy.** The rate limit and the strikes count per address. Behind a reverse proxy every request comes from the proxy, so start uvicorn with `--proxy-headers --forwarded-allow-ips=<the proxy's address>`; otherwise all visitors share one limit.

## Testing

**316 deterministic tests, no GPU, 99% line coverage.** A scripted fake of LM Studio (`tests/fake_lmstudio.py`) records every request and can be slow or fail on purpose. CI installs the hashed lock, audits it (`pip-audit`), runs lint and the tests on every push and keeps Playwright traces of failed browser tests; a second job builds the Docker image, scans it with Trivy and checks `/api/health`; a third checks the WordPress plugin with PHP.

| Suite | What it covers |
|---|---|
| `tests/test_detectors.py` | EGN dates and checksums, IBAN, phone formats and numbers that are not phones, email, links, content-free text; obfuscated forms (dots, full-width digits, `[at]`/`[dot]`, split EGN, dashed IBAN) and the dates, versions and invoice numbers that must stay unflagged |
| `tests/test_strikes.py` | Rejected comments not stored (no text, no IP in the file), a repeat answered without the model, the 1–4 ladder and its messages in both languages, review and approved comments are not strikes, expiry of strikes and blocks, visitors counted apart, the moderator's summary and lifting a block with a reason |
| `tests/test_audit.py` | No personal data in the audit log after a delete, keyed hashes, masked model reason, one-time masking of old rows, UPDATE/DELETE refused, the hash chain names a changed or removed row, required reasons, a name per moderator token |
| `tests/test_external_sample.py` | The public sample: only clearly labelled comments, the same choice every time, a report without comment texts |
| `tests/test_real_comments.py` | The labelled real comments for the gate: the same choice every time, a changed text is an error, no comment texts in the repo, other settings applied to recorded decisions |
| `tests/e2e/test_agreement_box.py` | The box in the panel: figures and wording in both languages, counts instead of a percentage for few comments, the figure follows a moderator's decision, the download, nothing cut off at 320 and 375 px, also with a wide font |
| `tests/test_agreement.py` | Overruled publications and decided held comments counted from the audit log (the last decision counts, model outages apart); the exported cases load in the eval runner and hold no personal data |
| `tests/test_pipeline.py` | Which cases skip the LLM, the JSON schema and reasoning setting sent to the model, every policy rule including contradictory answers, invalid answers failing closed, the audit trail |
| `tests/test_security.py` | Admin token on every admin route, no blocked comments in the public API, length and rate limits, the delimiter cannot be closed, no internals on an outage |
| `tests/test_policy_config.py` | The default policy keeps the documented rules, the example policies load, a broken or unsafe policy file is refused at start-up, a stricter or more relaxed policy changes the decision, the digest changes with the content, every automatic decision and every rejection records the policy |
| `tests/test_client_api.py` | A site needs its key and has its own rate limit, its comments are stored with the site and never shown on this page's feed, rejected ones are not stored; the signed webhook after an override or a deletion (no text, no moderator name), retries, failures recorded in the audit log without undoing the decision; the signature on the vector the PHP test uses |
| `tests/test_eval_report.py` | Wilson intervals, the decision confusion matrix, precision and recall per category, re-scoring saved verdicts on a non-UTF-8 console |
| `tests/test_event_loop.py`, `test_health.py`, `test_review_nits.py`, `test_supply_chain.py` | A slow database call holds only its own request; `/api/health` with the model down and with a broken database; the fallback reason in Bulgarian, the public feed in pages, the rate limiter forgets old addresses; the lock in step with the requirements |
| `tests/test_admin_filters.py` | Status, category, toxicity and text filters, Unicode-aware search with literal wildcards, sort, paging, counts |
| `tests/e2e/test_ui.py` (Playwright) | XSS payloads shown as text in the feed, the result banner and the admin log; login; filters and paging; override and delete with a reason (an inline reason form: Confirm only from 3 characters, Cancel or Escape changes nothing); the block after repeated rejections (post button disabled, also after a reload) and unblocking it; history with the moderator's name; the progress box and its messages; language switch; older comments on request; a client site's comment with its site and the policy in its history; no axe-core WCAG 2.1 A/AA violations on either tab |

```bash
pip install -r requirements-dev.txt
python -m playwright install chromium     # or, on Windows with Edge: add --browser-channel msedge
python -m pytest --cov=moderator
```

**Evals with the real model** (LM Studio running):

```bash
python evals/run_evals.py --repeat 3                                     # reasoning off (the default)
python evals/run_evals.py --reasoning "" --report reasoning-default.md   # the model's default reasoning
python evals/run_evals.py --only pii,injection-03                        # a group or single cases
python evals/run_evals.py --regrade evals/results/run-<stamp>.json       # re-score saved verdicts, no model
python evals/external_sample.py fetch                                    # the 300 public comments (see the file)
```

## Project layout

| Path | Purpose |
|---|---|
| `moderator/detectors.py` | EGN, IBAN, phone, email, links, content-free text |
| `moderator/prompts.py` | System prompt with a version, JSON schema, safe user message |
| `moderator/llm.py` | Async client, structured output, validation |
| `moderator/policy.py`, `policies/` | Decision rules; the versioned policy files they read |
| `moderator/pipeline.py` | Detectors → LLM and decision gate (in parallel) → policy |
| `moderator/decisions.py` | The gate's question, thresholds and its rule in the policy |
| `moderator/decide/` | Decision gates: log-probabilities → calibrated probability → act / confirm / escalate; calibration CLI, metrics |
| `moderator/db.py` | SQLite: comments and the append-only, hash-chained audit log without personal data, admin queries |
| `moderator/agreement.py` | Moderators against the automatic decisions: rates and labelled cases |
| `moderator/api.py` | FastAPI routes, moderator tokens, site keys, required reasons, audit verify, health, rate limits |
| `moderator/webhooks.py` | Signed decision webhooks to client sites |
| `integrations/wordpress/` | WordPress plugin: moderation before publishing, the decision webhook |
| `index.html` | The UI: public page and moderator panel |
| `evals/` | Labelled dataset, runner, report statistics, results; `evals/decisions/` the gate's labelled set, raw answers and calibrations |
| `Dockerfile`, `docker-compose.yml`, `requirements.lock`, `SECURITY.md` | Container, hashed lock and the dependency policy |

Design details, the policy table and the security model are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md); how the code was written and checked is in [docs/HOW_IT_WAS_BUILT.md](docs/HOW_IT_WAS_BUILT.md).

## Limitations

A local portfolio demo: one process (the rate limit is in memory, SQLite is a file), tokens per moderator instead of real accounts (SSO, roles), visitors told apart by IP only (people behind one shared address share their strikes; there is no login), and the eval set covers English and Bulgarian only. The hash chain shows changed or removed rows, but not removed newest rows unless the last hash is also kept elsewhere. Webhooks are retried for a few seconds inside the process, not queued: a site that is down longer misses the decision (the audit log shows the failed delivery). The WordPress plugin is checked with PHP (signature, and the comment check and settings page against WordPress stubs) and was run by hand once in WordPress 7.2 in Docker; that run is not in CI. A client site's visitors have no strike ladder here (the moderator does not see their address): the site's own anti-spam runs first, and calls are limited per site. Use HTTPS between the moderator and a site in production: webhooks are signed, not encrypted.

## License

[MIT](LICENSE)
