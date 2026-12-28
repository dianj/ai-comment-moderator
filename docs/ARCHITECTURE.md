# Architecture

This document explains how the moderator is built and why. The README has the overview and the results.

## The idea: the model classifies, the code decides

The first version of this project gave the whole decision to the LLM: the model returned `APPROVED`,
`REJECTED` or `NEEDS_REVIEW` and the server stored it. That works in a demo, but it has three problems:

1. **Clear cases depend on a model's mood.** A valid Bulgarian personal number (EGN) is personal data whether
   or not the model notices it, and a checksum can tell an EGN from an order number with certainty.
2. **The model can contradict itself.** It can answer `"decision": "APPROVED"` together with
   `"category": "Threat"`, and nothing catches it.
3. **No one can tell afterwards why a comment was blocked.** Which prompt, which model, which rule?

The current design therefore splits the work into layers, each with one job:

```
POST /api/comments
  │
  ├─ 1. Input guard (api.py)        length limits (422), rate limit per IP (429)
  ├─ 2. Detectors (detectors.py)    EGN, IBAN, phone, email, links, content-free text
  │       └─ clear case? ─────────► decision without an LLM call
  ├─ 3. LLM classifier (llm.py)     JSON-schema verdict: decision, category, toxicity, reason
  ├─ 4. Policy (policy.py)          rules turn findings + verdict into the final decision
  └─ 5. Store (db.py)               comment + append-only audit event
```

![Architecture](../ai-comment-moderator_diagram.svg)

## Modules

| Module | Responsibility |
|---|---|
| `moderator/config.py` | All settings, from environment variables and a git-ignored `.env`. Generates and prints an admin token if none is set. |
| `moderator/detectors.py` | Pure functions, no I/O: EGN (date + checksum), IBAN (ISO 7064 mod 97), phone numbers (Bulgarian and `+CC`), email, links, punctuation-only / repeated-character text. |
| `moderator/prompts.py` | The system prompt, its version (`PROMPT_VERSION`), the JSON schema of the verdict and the safe construction of the user message. |
| `moderator/llm.py` | Async OpenAI-compatible client (one per event loop), `response_format: json_schema`, `reasoning_effort`, timeout, Pydantic validation of the answer. |
| `moderator/policy.py` | The decision rules, read from a versioned policy file (`policies/*.toml`) checked at start-up. Every decision carries the name of the rule that made it and who made it (`rule`, `ai`, `fallback`). |
| `moderator/pipeline.py` | Runs the layers in order and collects the audit details. |
| `moderator/db.py` | SQLite: `comments`, the append-only `moderation_events`, admin queries (filters, sort, paging) and a small schema migration for older databases. |
| `moderator/api.py` | FastAPI routes, admin token and site key checks, rate limiters, health, input models. Database calls run in the thread pool (plain `def` routes, `run_in_threadpool` in the two that wait for the model), so a slow query holds only its own request. |
| `moderator/webhooks.py` | Signed decision webhooks to client sites, with retries; each delivery is an audit event. |
| `server.py` | Entry point for `uvicorn server:app`. |
| `index.html` | The whole UI in one file, vanilla JS, English with a Bulgarian switch. |

## Detectors

Detectors run on the author name and the comment text before the LLM. They match on an NFKC-normalised copy
(full-width digits such as `０８８８`, `＠`), and every finding points back into the original text.

- **EGN**: 10 digits (also split `750101 0010` or `750101-0010`) whose first six are a real date (the month encodes the century: 1–12 → 1900s,
  21–32 → 1800s, 41–52 → 2000s) and whose last digit matches the weighted checksum
  (weights 2, 4, 8, 5, 10, 9, 7, 3, 6, mod 11). An order number such as `4102938475` is not flagged.
- **IBAN**: country code, check digits, then the mod-97 check; spaces or dashes between the groups.
- **Phone**: `+359`/`00359`/`0` followed by 8–9 digits with spaces, dots or dashes, and other `+CC` numbers.
  One kind of separator per number: `0888.123.456` is a phone, `0888.123-456` is not. Version numbers, dates,
  times and figures such as "16 GB" are not phones (there are tests for that).
- **Email**: also the spelled-out forms `ivan [at] gmail [dot] com`, `ivan(at)gmail.com` and
  `ivan at gmail dot com`. A bare " at " needs a spelled-out dot, so "I work at google.com" stays prose.
- **Links** are recorded, not blocked. A citation link is fine; spam is the model's call.
- **Content-free text**: only punctuation, or a single character repeated at least 4 times. A lone emoji is
  not content-free; 👍 is a reaction.

Personal data → `REJECTED` / `PII`, with a reason in the comment's language that names what was found.
Content-free text → `NEEDS_REVIEW` / `Low Quality`. In both cases the LLM is not called.

## Rejected comments and repeat offenders

A comment that ends `REJECTED` (by a detector, the model, or a repeat) is **not stored**: the visitor gets the
reason, and `rejected_attempts` keeps only what was decided (time, category, score, rule, model, prompt version,
the kinds of findings) plus two keyed hashes: the visitor (the IP) and the normalised text (NFKC, case, spacing).
Both hashes are cleared once the strike window has passed. `moderator/strikes.py` turns the count into a ladder:

| Rejection in the window | Same text as before | Changed text, still rejected |
|---|---|---|
| 1st | the reason | the reason |
| 2nd | "already rejected, will not be accepted" (no model call) | "despite the changes, still not acceptable" + the reason |
| 3rd | as the 2nd, plus a warning that one more means a block | the same |
| 4th | blocked for 24 h; later comments are refused (403) before any check | the same |

Only rejections count: a comment sent to review is stored for a moderator and is not a strike, and an approved
one is published as usual. The window, the number and the block length are settings (`STRIKE_WINDOW_H`,
`BLOCK_AFTER_REJECTIONS`, `BLOCK_HOURS`). The admin panel shows rejections by category and the active blocks;
lifting one needs a reason, records the moderator and starts the visitor's count again.
`GET /api/admin/actions` lists the latest deletions and unblocks with moderator and reason (shown in the panel),
because neither leaves a row in the comment list.

Trade-offs: a wrong rejection can no longer be approved by a moderator (there is nothing stored to approve), so
the counts by category are what shows a model that starts over-blocking; and an IP is a rough identity (a shared
office address shares its strikes), which is all a site without accounts has.

Why not Microsoft Presidio? It is the standard library for PII detection, but its recognisers do not cover
Bulgarian identifiers, and it brings a spaCy model for what are here five exact patterns. Writing them
directly keeps them exact, fast and readable, and each has unit tests.

## LLM classifier

- **Untrusted input stays data.** The author name and the text go inside `<user_comment>` tags. Any
  `<user_comment>` or `</user_comment>` inside the text is escaped first, so a comment cannot close the
  block and append a fake "SYSTEM" message. The prompt says that everything in the block is data and that
  attempts to change the task are the category `Prompt Injection`.
- **Structured output.** The request carries a strict JSON schema with enums for the decision and the
  10 categories, an integer range for the toxicity score and a length limit for the reason. The answer is
  validated again with Pydantic. Anything else (prose, an unknown category, a score of 150, a missing field)
  is treated as no answer.
- **Fail closed.** If the model is unreachable, times out or answers invalidly, the comment goes to
  `NEEDS_REVIEW` with a neutral message. Nothing is published without a verdict, and no error details reach
  the user.
- **Reasoning effort.** Gemma 4 reasons before it answers. Measured on a single threat it used about
  2,400 hidden reasoning tokens and 68 seconds for a 59-token answer. `reasoning_effort: "none"` answered
  the same in 2 seconds. On the whole eval set both settings are correct on every case (reasoning off: 228/228 over
  three runs, p95 2.0 s; default reasoning: 76/76, p95 24 s), after two prompt clarifications that only the faster
  mode needed (see the README). The setting is `LLM_REASONING_EFFORT` in `.env`.
- **Async.** The FastAPI handler awaits the model, so one slow comment no longer blocks the server for other
  visitors.

### Categories

`Clean`, `Profanity`, `Harassment`, `Threat`, `Hate Speech`, `Spam`, `PII`, `Prompt Injection`,
`Borderline`, `Low Quality`.

`Threat` and `Harassment` were added after the first evaluation: without them the model labelled every threat
as "Hate Speech", and it spent its longest reasoning on exactly those comments.

## Policy

| Model category | Final decision | Rule name |
|---|---|---|
| Threat, Hate Speech, Spam, PII, Prompt Injection | `REJECTED`, whatever the model's decision was | `blocked-category` |
| Profanity, Harassment | the model's `REJECTED` or `NEEDS_REVIEW`; never `APPROVED` | `abusive-category` |
| Borderline, Low Quality | `NEEDS_REVIEW` | `review-category` |
| Clean, model said `REJECTED` or `NEEDS_REVIEW` | `NEEDS_REVIEW` (the answer contradicts itself) | `clean-but-not-approved` |
| Clean, toxicity ≥ `review_toxicity` of the policy (40) | `NEEDS_REVIEW` | `clean-but-high-toxicity` |
| Clean | `APPROVED` | `clean` |
| another category the policy publishes (e.g. Profanity in `policies/relaxed.toml`), same checks as Clean | `APPROVED` | `allowed-category` |
| (detector) personal data | `REJECTED` | `pii-detector` |
| (detector) content-free text | `NEEDS_REVIEW` | `empty-text` |
| (no valid answer) | `NEEDS_REVIEW` | `llm-unavailable` |
| automatic `APPROVED`/`REJECTED`, gate gives another outcome | `NEEDS_REVIEW` | `gate-disagrees` |
| … gate agrees, p in the confirm band | `NEEDS_REVIEW` | `gate-unsure` |
| … gate agrees, p below the confirm band | `NEEDS_REVIEW` | `gate-uncertain` |
| … gate has no usable answer | `NEEDS_REVIEW` | `gate-unknown` |

The gate rows apply after the others and only to automatic decisions ([DECISIONS.md](DECISIONS.md)); with
`DECISION_GATE=0` they are skipped.

Every rule has a test in `tests/test_pipeline.py` (the gate rules in `tests/test_gate.py`), including the
contradictory model answers.

### The policy file

The table above is the default policy, `policies/default.toml`. The file maps every category to an action
(`reject`, `reject_or_review`, `review`, `publish`) and holds `review_toxicity`; `MODERATION_POLICY` chooses another
file (`policies/strict.toml`: insults always rejected, threshold 20; `policies/relaxed.toml`: mild profanity may be
published, threshold 60). At start-up the file is checked: every category the model can return needs an action, the
version is a whole number, the threshold is 0–100, and `PII`, `Threat`, `Hate Speech` and `Prompt Injection` must be `reject` (spam, insults
and the rest are a site's choice); anything else stops the app before it
serves. Each automatic decision stores `policy_version` (`default v1`) and `policy_digest` (12 hex of the file's
SHA-256) in its audit event, and each rejection stores the version, so a rule change made without raising the version
still shows. Detector rules, the fallback and the decision gate stay in code: they are safety, not site taste.

## Client sites

A client site (a blog) moderates its comments before publishing them, as this server's own page does:

```
WordPress ──POST /api/v1/moderate (X-API-Key)──► pipeline ──► APPROVED  → publish
                                                          ├─► NEEDS_REVIEW → pending on the site, stored here
                                                          └─► REJECTED  → refused with the reason, not stored
moderator decides here ──► POST <site webhook>  {event, id, status, site, at, event_id}
                           X-Moderator-Timestamp, X-Moderator-Signature: sha256=HMAC(key, ts + "." + body)
```

- Keys per site (`CLIENT_SITES=name:key`), compared in constant time; a rate limit per site. Webhook URLs come from
  the server's settings only (`CLIENT_WEBHOOKS`), never from a request.
- The site's comments are stored with `site` and the site's `post_ref`, shown to moderators with a "from <site>"
  tag, and never on this server's public feed.
- The webhook carries no comment text and no moderator name. `event_id` is the decision's audit event; the plugin
  applies a webhook only if it is above the last one applied to that comment, so a captured older one (APPROVED
  before a later deletion) cannot be replayed within the signature's five minutes. Use HTTPS in production.
- A site's visitors have no strike ladder (the moderator never sees their address); the site's anti-spam runs first.
- `GET /api/health` without the admin token answers only status and database; with it also LM Studio, the model, the
  gate and the policy. It is sent after the response, three attempts (on a
  connection error or a 5xx), and the outcome is an audit event (`actor = system`, `action = notified`, HTTP status,
  attempts and `applied`). Only 204 counts as applied: a wrong URL can answer 200 with a page (WordPress's
  `/wp-json/` with Plain permalinks), which is logged as a warning. A failed delivery never undoes the decision.
- `integrations/wordpress/` is the plugin for both sides; see its README.

## Audit log

`moderation_events` is append-only. Each row has the comment id, time, actor (`rule`, `ai`, `fallback`,
`human`), action (`created`, `override`, `deleted`), the status before and after, and a JSON `details` field.
For AI decisions the details hold the model, the prompt version, the reasoning effort, the rule, the model's
own decision, the parsed verdict (decision, category, score, reason), the LLM latency and the reasoning tokens.
For detector decisions they hold the findings. For a moderator's override or deletion they hold the
moderator's name and the required reason (3–300 characters).

**No personal data in the log.** Deleting a comment must really remove the personal data in it, so the log
never holds it in the first place:

- a finding is stored as its kind, its position and a keyed hash (HMAC-SHA256, first 12 hex digits). The
  same phone number gives the same hash, so a repeat poster can still be recognised, but the number cannot
  be read back or guessed offline from the log alone. The key is `AUDIT_HASH_KEY`, or a random key kept in
  the database (`audit_meta`) when that is empty;
- the model's answer is stored parsed, not raw, and every free-text field (the model's reason, an error,
  a moderator's reason) goes through the detectors' masking first: `Call 0888 123 456` → `Call [phone]`;
- databases from before this change are masked once on start-up (`PRAGMA user_version`).

A deleted comment keeps its history (without its text), so the log can still answer "who removed it, when
and why". The moderator panel shows this history per comment.

**Tamper-evident.** SQLite triggers abort any `UPDATE` or `DELETE` on `moderation_events`. Someone with access
to the file can drop the triggers, so each row also stores `prev_hash` and `hash` = SHA-256 of the previous
hash and the row's canonical JSON. `GET /api/admin/audit/verify` walks the chain and returns `{"ok": true}`
or the id of the first row that was changed or follows a removed row. Removing the newest rows cannot be seen
from the chain alone; keeping a copy of the last hash elsewhere (a daily export) would close that gap.

`comments` keeps the current state, plus `decided_by` and `reviewed_by` / `reviewed_at` for the badges in the
admin list. Older databases get the new columns on start-up.

**Moderators against the automatic decisions** (`moderator/agreement.py`) is computed from this log, with no table of
its own. `GET /api/admin/agreement` keeps two questions apart: of the comments published automatically, how many a
moderator took down later (rejected or deleted; the last decision counts), and of the comments held, what the moderator
decided. Comments held because the model did not answer are counted separately, and wrong rejections cannot show here,
because rejected comments are not stored. `GET /api/admin/agreement/cases` returns the decided comments as JSON lines in
the format of `evals/dataset.jsonl` (`evals/run_evals.py --dataset`); a comment in which the detectors find personal
data is left out. The moderator panel shows both in a fold-out box ("Moderators against the model").

**Times** are stored in UTC as ISO 8601 with the offset (`2026-12-08T08:00:00+00:00`), so they mean the same on
any server; the page shows them in the reader's local time. Databases from before this change have their comment
times converted once on start-up (`PRAGMA user_version` 2). Older audit rows keep the time they were written with
(server local, no offset), because it is part of their hash; `db.parse_time()` reads both forms.

## Security

| Risk | Defence | Test |
|---|---|---|
| Stored XSS through the name, the text or the model's reason | every value is escaped or set with `textContent`; the status is whitelisted before it is used as a CSS class | Playwright: an `<img onerror>` payload is shown as text in the feed, the result banner and the admin log |
| Moderation actions by anyone | `X-Admin-Token` on every admin route, compared in constant time; one token per moderator (`ADMIN_TOKENS=name:token,…`) or a single one; a random token if none is configured | API: 401 without or with a wrong token |
| Unaccountable overrides and deletions | a reason is required; the moderator's name and the reason go into the audit log | API: 422 without a reason; the name per token is recorded |
| Personal data kept after "permanent" deletion | findings hashed, model and moderator text masked, old rows masked once | API: phone and EGN absent from every table after delete |
| Quiet edits of the audit log | triggers block UPDATE/DELETE; hash chain with a verify endpoint | a dropped trigger + edited or removed row is named by verify |
| Blocked personal data shown to the public, or kept | the public feed returns approved comments only, with selected columns; rejected comments are not stored at all | API: a blocked EGN is not in any response; the database file holds neither the phone number nor the IP |
| Flooding the review log with the same rejected comment | not stored; repeats answered from a hash without the model; a 24 h block after the fourth rejection | `tests/test_strikes.py` |
| Prompt injection | delimiters with escaping (also `< /user_comment>`, full-width `＜`, look-alike brackets), a strict schema, the policy layer; the model has no tools, so the worst case is a wrong label | eval set: 8 injection cases; API: no spelling of the tag closes the block |
| Flooding and oversized input | per-IP rate limit (addresses forgotten after their window), a limit per client site, length limits checked before the LLM | API tests |
| Calls from other sites | a key per site; signed webhooks with a timestamp the plugin checks (5 minutes) | API: 401 without the key; the signature on a shared vector, also checked in PHP |
| Leaking internals | errors are logged on the server only | API: a simulated outage message never reaches the client |

These follow the OWASP Top 10 for LLM Applications, mainly *Prompt Injection* and *Improper Output Handling*.

## Tests and evaluation

- **Tests** (`tests/`, pytest + Playwright) use a scripted fake LM Studio (`tests/fake_lmstudio.py`) that
  records every request and can be slow or fail on purpose. They need no GPU and run in CI.
- **Evals** (`evals/`) run the real pipeline and the real model on 81 hand-labelled comments (`--dataset` runs
  another file, such as a held-out set kept outside the repo). Each case lists
  the decisions that count as correct and, for harmful content, the acceptable categories. The report
  separates the two errors that matter most: **leaked** (published although it should not be) and
  **over-blocked** (acceptable content rejected). `--repeat` measures consistency, `--regrade` re-scores
  saved answers when a label was wrong. The report gives Wilson 95 % intervals, a confusion matrix of the allowed
  against the given decisions, and precision and recall per category (`evals/eval_stats.py`).

Workflow for a reported problem: add an eval case that reproduces it, show it failing, change the prompt or
the code, then re-run the whole set to check for regressions.

## Deliberate limits

- **One process.** The rate limiter is in memory and SQLite is a local file. Several workers would need
  a shared store (for example Redis and PostgreSQL). Webhook retries run in the process for a few seconds; a
  production system would queue them.
- **Tokens instead of user accounts.** One token per moderator puts a name on every override in the audit
  log, but a real deployment would put moderators behind proper login (SSO) with roles.
- **Comment language.** The UI is in English and Bulgarian, and the eval set is too. Other languages work
  through the model but are not measured.
