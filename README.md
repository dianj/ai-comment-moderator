# AI Comment Moderator

[![tests](https://github.com/dianj/ai-comment-moderator/actions/workflows/tests.yml/badge.svg)](https://github.com/dianj/ai-comment-moderator/actions/workflows/tests.yml) ![Python 3.12](https://img.shields.io/badge/python-3.12-blue) ![License: MIT](https://img.shields.io/badge/license-MIT-green)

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
| **Audit** | Every decision stores who made it (detector, AI, fallback, or the moderator by name and with their reason), the rule, the model, the prompt version, the latency and the parsed verdict. **No personal data**: findings are kept as kind, position and a keyed hash, and free text is masked (`[phone]`), so deleting a comment really removes the data. **Tamper-evident**: triggers block edits, and a hash chain with `GET /api/admin/audit/verify` names the first changed row. |
| **Decision gate** | A second, one-letter answer (publish / block / review) read as probabilities from the model's log-probabilities and calibrated per model; an automatic decision stands only if the gate agrees with p ≥ 0.95 (publish) or 0.85 (block), otherwise review. Gemma: 101/101 on the labelled set, ECE 0.006; +0.33 s |
| **Repeat offenders** | A rejected comment is **not stored** (its personal data never reaches the database); it is a strike for the visitor (a keyed hash of the IP). The same text again is refused without calling the model; a changed text that is still rejected is told so; the third rejection in 24 h warns, the fourth blocks the visitor for 24 h (the post button is disabled and says until when). The moderator sees rejections by category and the blocked visitors, and can lift a block with a reason; a "Recent deletions and unblocks" list shows who did what and why, since those leave no row behind. Comments sent to review are stored and never count as strikes. |
| **Safety** | Fails closed (no verdict → review, never publish) · XSS-safe rendering · only approved comments reach the public API · length limits and per-IP rate limit |
| **UI** | English, with a Bulgarian switch · a [status box](docs/screenshots/02-processing.png) with elapsed time while the model works |

## Results

Measured with `evals/run_evals.py` on 81 hand-labelled comments (76 before the obfuscated personal-data cases): clean comments, hard negatives (idioms such as "this article kills it", a quoted insult, a 10-digit order number, a link used as a source), profanity, threats, hate speech, spam, personal data, prompt injection, obfuscated insults (`m0r0n`, `и д и о т`), borderline cases and low-quality posts.

| Version | Correct decisions | Leaked | Over-blocked | Latency p50 / p95 |
|---|---|---|---|---|
| First prototype: the model decides everything (66 cases then) | 65/66 | 1 | 0 | 12 s / 51 s |
| **Current pipeline, reasoning off** (the default), 3 runs | **228/228** | **0** | **0** | **1.7 s / 2.0 s** |
| Current pipeline, the model's default reasoning, 1 run (76 cases) | 76/76 | 0 | 0 | 12.4 s / 24.0 s |
| Current pipeline **with the decision gate** (the default), Gemma, 1 run | **80/81** | **0** | **0** | 3.2 s / 3.7 s ¹ |
| The same with **Qwen 3.8 27B** (UD-Q3_K_XL), 1 run | 69/81 | **0** | **0** | 4.6 s / 5.5 s ² |

¹ Back to back on the same machine the gate adds 0.33 s (p50 3.06 s → 3.39 s). The gate sent 3 comments to review where it disagreed with the main call; the one miss is an indirect arson call that the main call rejected and the gate wanted a person to see ([report](evals/results/gate-on.md)).
² All 12 misses went to a person instead of being decided automatically: 8 comments that should be rejected and 4 acceptable ones held for review (the gate was not sure enough; 21 of 81 sent to review). None was published and nothing acceptable was rejected ([report](evals/results/gate-on-qwen-q3kxl.md)). Qwen runs as Unsloth's UD-Q3_K_XL quantisation since 2026-12-04; the Q3_K_M before it had 70/81 at 14.4 s / 18.1 s, its 11 misses also all sent to review ([report](evals/results/gate-on-qwen.md)). With Qwen the thresholds cost automation, not safety.

Detectors decide 15% of the cases without an LLM call (12/81). No answer failed the schema in any run.

**Held-out set.** 46 comments written by someone else after the prompt was tuned (obfuscated personal data, new injection styles, Bulgarian in Latin letters, emoji-only abuse, quoted insults, sarcasm), run once per model and never used for tuning: **Gemma 46/46, Qwen (UD-Q3_K_XL) 35/46, 0 leaked and 0 over-blocked on both** (Qwen on the earlier Q3_K_M: 36/46; before this round of fixes: Gemma 45/46, Qwen Q3_K_M 35/46). As on the development set, every Qwen miss went to review instead of being decided automatically.

**Without the detectors**, the model alone on the five obfuscated personal-data comments (`0888.123.456`, full-width digits, `ivan [at] gmail [dot] com`, a split EGN, a dashed IBAN): Gemma rejected 4 and sent 1 to review, Qwen sent all 5 to review on the earlier Q3_K_M and 4 on UD-Q3_K_XL (the fifth rejected); none was published. The detectors now catch all five before the model is called.

**Leaked** means published although it should not be; **over-blocked** means an acceptable comment was rejected.

How the numbers got there, each step found by an eval before it was fixed:

- **Threats were labelled "Hate Speech"**, and they were the slowest comments: the category list had no Threat or Harassment, so the model reasoned about 2,400 hidden tokens (68 s) before choosing the nearest wrong label. Adding the categories fixed the labels.
- **"Testing testing" was published as clean** in a manual test. Six low-quality cases reproduced it (1/6 correct); a Low Quality category that goes to review fixed it (6/6), and four short genuine reactions ("Thanks!", "+1") stayed approved.
- **Turning reasoning off made it 12× faster** with the same accuracy on the full set, but only after two prompt fixes the faster mode needed: it rejected an order number as personal data (3/3 runs; the detector already knew it was not a valid EGN), and it sent an indirect arson call ("someone should burn down your office") to review instead of blocking it (3/3). Both are now explicit in the prompt and pass 3/3.

The prompt was tuned against this set, so 100% describes the cases it knows; the held-out numbers above are the fairer estimate.

Per-case results: [`evals/results/latest.md`](evals/results/latest.md) and [`evals/results/reasoning-default.md`](evals/results/reasoning-default.md).

## Key engineering decisions

1. **The model classifies, the code decides.** The policy turns categories into decisions: threats, hate speech, spam, personal data and injections are always rejected, abusive comments are never published automatically, and a "Clean" answer with a high toxicity score goes to a human. Each decision names its rule, and the rules are tested against contradictory model answers.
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

All settings are in [`.env.example`](.env.example): model URL and name, reasoning effort, database file, limits and the review threshold.

## Testing

**192 deterministic tests, no GPU, 99% line coverage.** A scripted fake of LM Studio (`tests/fake_lmstudio.py`) records every request and can be slow or fail on purpose. CI runs lint and the tests on every push and keeps Playwright traces of failed browser tests.

| Suite | What it covers |
|---|---|
| `tests/test_detectors.py` | EGN dates and checksums, IBAN, phone formats and numbers that are not phones, email, links, content-free text; obfuscated forms (dots, full-width digits, `[at]`/`[dot]`, split EGN, dashed IBAN) and the dates, versions and invoice numbers that must stay unflagged |
| `tests/test_strikes.py` | Rejected comments not stored (no text, no IP in the file), a repeat answered without the model, the 1–4 ladder and its messages in both languages, review and approved comments are not strikes, expiry of strikes and blocks, visitors counted apart, the moderator's summary and lifting a block with a reason |
| `tests/test_audit.py` | No personal data in the audit log after a delete, keyed hashes, masked model reason, one-time masking of old rows, UPDATE/DELETE refused, the hash chain names a changed or removed row, required reasons, a name per moderator token |
| `tests/test_pipeline.py` | Which cases skip the LLM, the JSON schema and reasoning setting sent to the model, every policy rule including contradictory answers, invalid answers failing closed, the audit trail |
| `tests/test_security.py` | Admin token on every admin route, no blocked comments in the public API, length and rate limits, the delimiter cannot be closed, no internals on an outage |
| `tests/test_admin_filters.py` | Status, category, toxicity and text filters, Unicode-aware search with literal wildcards, sort, paging, counts |
| `tests/e2e/test_ui.py` (Playwright) | XSS payloads shown as text in the feed, the result banner and the admin log; login; filters and paging; override and delete with a reason (an inline reason form: Confirm only from 3 characters, Cancel or Escape changes nothing); the block after repeated rejections (post button disabled, also after a reload) and unblocking it; history with the moderator's name; the progress box and its messages; language switch; no axe-core WCAG 2.1 A/AA violations on either tab |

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
```

## Project layout

| Path | Purpose |
|---|---|
| `moderator/detectors.py` | EGN, IBAN, phone, email, links, content-free text |
| `moderator/prompts.py` | System prompt with a version, JSON schema, safe user message |
| `moderator/llm.py` | Async client, structured output, validation |
| `moderator/policy.py` | Decision rules |
| `moderator/pipeline.py` | Detectors → LLM and decision gate (in parallel) → policy |
| `moderator/decisions.py` | The gate's question, thresholds and its rule in the policy |
| `moderator/decide/` | Decision gates: log-probabilities → calibrated probability → act / confirm / escalate; calibration CLI, metrics |
| `moderator/db.py` | SQLite: comments and the append-only, hash-chained audit log without personal data, admin queries |
| `moderator/api.py` | FastAPI routes, moderator tokens, required reasons, audit verify, rate limit |
| `index.html` | The UI: public page and moderator panel |
| `evals/` | Labelled dataset, runner, results; `evals/decisions/` the gate's labelled set, raw answers and calibrations |

Design details, the policy table and the security model are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Limitations

A local portfolio demo: one process (the rate limit is in memory, SQLite is a file), tokens per moderator instead of real accounts (SSO, roles), visitors told apart by IP only (people behind one shared address share their strikes; there is no login), and the eval set covers English and Bulgarian only. The hash chain shows changed or removed rows, but not removed newest rows unless the last hash is also kept elsewhere.

## License

[MIT](LICENSE)
