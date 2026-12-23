# WordPress plugin

`ai-comment-moderator/` is a small WordPress plugin that sends every new comment to the moderator before WordPress
saves it, through `POST /api/v1/moderate` with the site's key.

| Moderator's answer | WordPress |
|---|---|
| `APPROVED` | the comment is published |
| `NEEDS_REVIEW` | the comment is saved as pending; a moderator decides in the moderator panel |
| `REJECTED` | the comment is refused and the visitor sees the reason; it is not stored anywhere |
| no answer (moderator down, timeout, wrong key) | the comment is saved as pending (fails closed) |

When a moderator later approves, rejects or deletes the comment, the moderator POSTs the decision to the plugin's
REST route `ai-moderator/v1/decision` and answers 204 when it applied it. The plugin checks the signature (HMAC-SHA256 with the site key,
at most 5 minutes old) and approves the comment, moves it to the trash, or deletes it. The webhook carries only the
moderator's comment id, the decision and the id of its audit event: no comment text, no moderator name.

Rejected comments go to the trash, not away: a moderator here can reverse a decision, and the plugin then finds the
comment in the trash and approves or deletes it. The plugin applies a decision only if its event id is above the last one it applied to that comment (409 otherwise), so a
captured older webhook cannot be replayed after a later decision.

Comments written by users who can moderate comments, and comments another plugin already marked as spam, are not
sent.

The moderator is asked once per comment. WordPress 6.7 and later check a new comment twice (`wp_new_comment` runs
`pre_comment_approved` again after its own filters, which may change the text, e.g. remove a tag): the second check
gets the first answer without a second call, so the model runs once and the moderator's queue has one entry. The
moderator gets the text as the visitor wrote it (WordPress's copy is slashed: `O\'Brien`).

## Set-up

1. Copy `ai-comment-moderator/` to `wp-content/plugins/` and activate it.
2. Settings → AI Comment Moderator: the moderator's URL and a long random key. The page shows the webhook URL. It
   never shows the saved key: the field stays empty, an empty field keeps the key, a new value replaces it.
3. On the moderator: `CLIENT_SITES=myblog:<the same key>` and `CLIENT_WEBHOOKS=myblog:<the URL the page shows>`.
   Copy the URL, do not type it: with the default Plain permalinks it is
   `https://<blog>/index.php?rest_route=/ai-moderator/v1/decision`, and `https://<blog>/wp-json/...` then answers
   with the home page. The moderator records any answer other than 204 as not applied and logs a warning.

The moderator and the blog must reach each other. Locally both run on one machine. In production use HTTPS for both
URLs: the webhook body is signed, not encrypted, and the site key travels in the `X-API-Key` header.

Visitors of the site have no strike ladder here (the moderator does not see their address): the site's own
anti-spam, which runs before this plugin, should stop floods. The moderator limits calls per site
(`CLIENT_RATE_LIMIT_PER_MINUTE`, 120 by default).

## Tests

`tests/signature-test.php` checks the signature function on a vector that the Python tests sign with the
moderator's code (`tests/test_client_api.py`), so both sides agree on the format. `tests/check-comment-test.php`
runs the comment check with WordPress replaced by small stubs: one moderator call per comment although WordPress
checks it twice, the first answer's id kept, the text sent unslashed, fail closed. `tests/settings-test.php` checks
that the settings page never prints the saved key and that an empty field keeps it. CI runs all three with `php -l`
on the plugin. The settings page was also tried by hand in WordPress 7.2 on 2026-12-23 (key not in the page; empty
save keeps it, a new key replaces it, the first save works).

Run by hand on 2026-12-22 against WordPress 7.2 (official Docker image, local only) with comments posted through
the site's form: publish, refuse with the reason (403, nothing stored), pending; approve, reject (trash), approve
again from the trash and delete from the moderator; an older decision 409; an old or wrong signature or key 401;
moderator down → pending; an administrator's comment not sent. That run found the double call, the slashed text and
the `/wp-json/` URL that answers 200 with Plain permalinks (all fixed since); it also showed the saved key in the
settings page's HTML (fixed 2026-12-23). It is not part of CI.
