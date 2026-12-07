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
REST route `/wp-json/ai-moderator/v1/decision`. The plugin checks the signature (HMAC-SHA256 with the site key,
at most 5 minutes old) and approves the comment, moves it to the trash, or deletes it. The webhook carries only the
moderator's comment id, the decision and the id of its audit event: no comment text, no moderator name.

Rejected comments go to the trash, not away: a moderator here can reverse a decision, and the plugin then finds the
comment in the trash and approves or deletes it. The plugin applies a decision only if its event id is above the last one it applied to that comment (409 otherwise), so a
captured older webhook cannot be replayed after a later decision.

Comments written by users who can moderate comments, and comments another plugin already marked as spam, are not
sent.

## Set-up

1. On the moderator: `CLIENT_SITES=myblog:<a long random key>` and
   `CLIENT_WEBHOOKS=myblog:https://<blog>/wp-json/ai-moderator/v1/decision`.
2. Copy `ai-comment-moderator/` to `wp-content/plugins/` and activate it.
3. Settings → AI Comment Moderator: the moderator's URL and the same key. The page shows the webhook URL.

The moderator and the blog must reach each other. Locally both run on one machine. In production use HTTPS for both
URLs: the webhook body is signed, not encrypted, and the site key travels in the `X-API-Key` header.

Visitors of the site have no strike ladder here (the moderator does not see their address): the site's own
anti-spam, which runs before this plugin, should stop floods. The moderator limits calls per site
(`CLIENT_RATE_LIMIT_PER_MINUTE`, 120 by default).

## Tests

`tests/signature-test.php` checks the signature function on a vector that the Python tests sign with the
moderator's code (`tests/test_client_api.py`), so both sides agree on the format; CI runs it with `php -l` on the
plugin. The plugin has not been run against a WordPress installation yet.
