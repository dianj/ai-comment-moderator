# How it was built

The code was written with AI coding agents. This page describes the process that kept the result checkable: a
working moderator built step by step with tests, a person reviewing every change before it was committed,
independent reviews that probe the running app, and evaluations that decide whether a change is kept.

## 1. The model classifies, the code decides

The first design decision was what the model may decide. It only classifies a comment (a category, a decision, a
toxicity score and a reason, in a strict JSON schema). Exact checks run before it (personal numbers with their
checksums, IBANs, phone numbers, emails, links, empty text), and a policy in code turns its answer into the final
decision and names the rule that made it ([ARCHITECTURE.md](ARCHITECTURE.md)). The policy is a versioned file
(`policies/default.toml`), so a site can be stricter or more relaxed without a code change, and every automatic
decision records which policy made it.

## 2. What the model is not trusted with

| Decision | Made by |
|---|---|
| Whether a comment holds personal data | the detectors (EGN date and checksum, IBAN mod 97, phone, email), also in spellings written to slip past a filter |
| What a category means for the comment | the policy file, checked at start-up: every category needs an action; personal data, threats, hate speech and injections are always rejected |
| Whether an automatic publish or reject stands | a calibrated second question read from the model's log-probabilities; below the threshold a person decides ([DECISIONS.md](DECISIONS.md)) |
| What happens when the model is down or answers invalidly | the comment waits for a moderator (fails closed); nothing is published without a verdict |
| What is stored | approved and held comments only; a rejected comment is not stored, and the audit log keeps findings as kind, position and a keyed hash |
| Whether the audit log was changed | triggers that refuse edits, and a hash chain checked by `GET /api/admin/audit/verify` |
| What a client site hears about a decision | a signed webhook with the comment id and the decision only, never the text or the moderator's name |

## 3. A person reviews every change

Each round of work ended uncommitted. A person ran the app, tried the scenarios by hand (posting the same rejected
comment again and again found that every attempt was stored; rejected comments are now not stored at all) and read
the diff; only then was it split into small commits, each of which passes the whole suite on its own. Nothing was
pushed without that person's explicit approval.

## 4. Independent reviews that probe the app

A separate review read the code and **probed the running app**: a phone number and a personal number still in the
audit log after a "permanent" deletion, an audit row changed with a plain `UPDATE`, five spellings of personal data
the detectors missed (`0888.123.456`, full-width digits, `ivan [at] gmail [dot] com`, a split EGN, a dashed IBAN),
a delimiter closed with `< /user_comment>`, buttons below the contrast minimum, overrides without a reason or a
name, and database calls that held every other request while they ran. Every finding became a work item with the
file and function, a fix and a test. The rule for each item:

1. write the test that shows the problem, and see it fail;
2. fix it;
3. run the whole suite and the linter; update the README where behaviour or a number changed.

## 5. Evaluations decide

- **Real-model evals** (`evals/run_evals.py`) run hand-labelled comments in English and Bulgarian through the whole
  pipeline on each local model and track the two errors that matter for a comment section: content published that
  should not be (leaked) and acceptable content rejected (over-blocked). The report gives a 95 % interval (Wilson)
  per rate, a confusion matrix of expected against given decisions, and precision and recall per category. Every
  failure is read and classified before anything changes; problems found by hand become eval cases first.
- **Saved verdicts** can be re-scored without a model (`--regrade`), so a change in the report or in a label is
  checked on the same answers.
- **A held-out set** of comments was written after development by a separate review and is kept outside the
  repository; the agent that changes the code runs it but never opens its cases. It is reported apart from the
  development numbers, and nothing is tuned on it.
- **Calibration** for the decision gate is measured on labelled comments per model; changing the gate's question
  changes its prompt hash and requires a new calibration.

## 6. What this does not prove

The evals are small (81 development and 46 held-out comments), so one run's rate has a wide interval: 80/81 is
93–100 %, not 99 %. The labels are one person's judgement of a comment section's norms. The fake LLM in the tests is
only as faithful as the scripts written for it. The WordPress plugin's signature check is tested against the
moderator's own signing code and its comment check against WordPress stubs; it was run by hand once in WordPress 7.2
(Docker), which found three bugs the stubs had not (each comment sent twice, slashed text, a webhook URL that answers
200 without applying anything). That run is not repeated in CI.
