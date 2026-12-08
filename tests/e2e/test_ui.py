"""Browser tests (Playwright): comment text is shown as text, never run as HTML/JS."""
import httpx
import pytest
from axe import assert_no_axe_violations
from conftest import ADMIN_TOKEN, CLIENT_KEY

pytestmark = pytest.mark.e2e

XSS = '<img src=x onerror="window.__xss = (window.__xss || 0) + 1">'


def test_approved_comment_with_html_is_shown_as_text(page, app_url, fake_lm):
    fake_lm.verdict("APPROVED", "Clean", 0, "OK")
    httpx.post(f"{app_url}/api/comments", json={"author": XSS, "content": XSS})

    page.goto(app_url)
    page.wait_for_selector("#publicCommentsList .comment-item")
    assert page.evaluate("window.__xss") is None
    assert page.locator("#publicCommentsList").get_by_text(XSS).count() >= 1


def test_feedback_banner_does_not_run_model_text(page, app_url, fake_lm):
    """The model's `reason` is untrusted too: it can echo the comment back."""
    fake_lm.verdict("REJECTED", "Spam", 90, f"Коментарът съдържа {XSS}")
    page.goto(app_url)
    page.fill("#contentInput", "нещо")
    page.click("#submitBtn")
    page.wait_for_selector("#feedbackBanner", state="visible")
    assert page.evaluate("window.__xss") is None
    assert XSS in page.inner_text("#feedbackBanner")


def test_admin_log_shows_html_as_text_after_login(page, app_url, fake_lm):
    fake_lm.verdict("NEEDS_REVIEW", "Borderline", 50, XSS)
    httpx.post(f"{app_url}/api/comments", json={"author": XSS, "content": XSS})

    page.goto(app_url)
    page.click("#tabAdmin")
    page.fill("#adminTokenInput", ADMIN_TOKEN)
    page.click("#adminLoginBtn")
    page.wait_for_selector("#auditLogList .comment-item")
    assert page.evaluate("window.__xss") is None
    assert page.locator("#auditLogList").get_by_text(XSS).count() >= 1


def test_admin_log_is_hidden_without_login(page, app_url):
    page.goto(app_url)
    page.click("#tabAdmin")
    assert page.locator("#auditLogList .comment-item").count() == 0


def test_english_is_the_default_and_bulgarian_is_remembered(page, app_url):
    page.goto(app_url)
    assert page.get_attribute("html", "lang") == "en"
    assert page.inner_text("#submitBtn") == "Post comment"

    page.click(".lang-btn[data-lang='bg']")
    assert page.inner_text("#submitBtn") == "Публикувай коментар"
    page.reload()
    assert page.get_attribute("html", "lang") == "bg"
    assert page.inner_text("#submitBtn") == "Публикувай коментар"


def test_processing_indicator_while_the_model_works(page, app_url, fake_lm):
    fake_lm.delay_s = 1.5
    fake_lm.verdict("APPROVED", "Clean", 0, "OK")
    page.goto(app_url)
    page.fill("#contentInput", "Great article")
    page.click("#submitBtn")

    page.wait_for_selector("#processing.visible")
    assert page.is_disabled("#submitBtn")
    assert page.locator("#submitBtn .spinner").count() == 0  # one spinner only: in the status box
    assert page.locator("#processing .spinner").count() == 1
    assert page.get_attribute("#contentInput", "readonly") is not None

    page.wait_for_selector("#feedbackBanner.APPROVED", state="visible")
    assert not page.is_visible("#processing")
    assert page.is_enabled("#submitBtn")
    assert page.inner_text("#submitBtn") == "Post comment"
    assert page.get_attribute("#contentInput", "readonly") is None


def test_admin_can_delete_a_comment_after_giving_a_reason(page, app_url, admin_headers):
    page.goto(app_url)
    page.click("#tabAdmin")
    page.fill("#adminTokenInput", ADMIN_TOKEN)
    page.click("#adminLoginBtn")
    page.wait_for_selector("#auditLogList .comment-item")
    before = page.locator("#auditLogList .comment-item").count()

    dialogs = []
    page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))   # no browser dialogs any more

    page.locator("#auditLogList .btn-delete").first.click()
    form = page.locator(".reason-form")
    assert "Delete comment" in form.locator("label").inner_text()
    form.get_by_role("button", name="Cancel").click()                    # Cancel keeps the comment
    form.wait_for(state="detached")
    assert page.locator("#auditLogList .comment-item").count() == before

    first = page.locator("#auditLogList .comment-item").first.inner_text()
    cid = int(first.split("—")[0].strip().lstrip("#"))
    page.locator("#auditLogList .btn-delete").first.click()
    form.locator("input").fill("no")
    assert form.get_by_role("button", name="Confirm").is_disabled()     # under 3 characters
    form.locator("input").fill("Spam link")
    form.get_by_role("button", name="Confirm").click()
    page.wait_for_function(f"document.querySelectorAll('#auditLogList .comment-item').length === {before - 1}")
    assert dialogs == []
    events = httpx.get(f"{app_url}/api/admin/comments/{cid}/events", headers=admin_headers).json()["events"]
    assert events[-1]["details"] == {"moderator": "admin", "reason": "Spam link"}


def test_override_asks_for_a_reason_and_cancel_changes_nothing(page, app_url, fake_lm, admin_headers):
    fake_lm.verdict("NEEDS_REVIEW", "Borderline", 40, "Sarcasm.")
    cid = httpx.post(f"{app_url}/api/comments", json={"author": "Ana", "content": "Sure, genius."}).json()["id"]
    _login(page, app_url)
    item = page.locator("#auditLogList .comment-item").first

    item.get_by_role("button", name="Approve").click()
    item.locator(".reason-form input").fill("Irony")
    item.locator(".reason-form input").press("Escape")                  # Escape cancels
    item.locator(".reason-form").wait_for(state="detached")
    assert len(httpx.get(f"{app_url}/api/admin/comments/{cid}/events", headers=admin_headers).json()["events"]) == 1

    item.get_by_role("button", name="Approve").click()
    item.locator(".reason-form input").fill("Irony, not an insult")
    item.locator(".reason-form input").press("Enter")                   # Enter confirms
    page.wait_for_selector("#auditLogList .comment-item >> text=Reviewed by admin")
    events = httpx.get(f"{app_url}/api/admin/comments/{cid}/events", headers=admin_headers).json()["events"]
    assert events[-1]["details"] == {"moderator": "admin", "reason": "Irony, not an insult"}


def test_waiting_messages_change_as_time_passes(page, app_url, fake_lm):
    """Real stages are 10/20/30 s; the test compresses them to keep the run short."""
    page.add_init_script(
        "window.__slowHints = [[0.4, 'processingSlow'], [0.8, 'processingSlower'], [1.2, 'processingSlowest']]")
    fake_lm.delay_s = 2.0
    page.goto(app_url)
    page.fill("#contentInput", "Great article")
    page.click("#submitBtn")

    hint = page.locator("#processingHint")
    for text in ("This can take up to a minute.", "Still checking. Some comments need a closer look.",
                 "Almost there. Thanks for your patience."):
        page.wait_for_function("t => document.getElementById('processingHint').textContent === t", arg=text)
        assert hint.is_visible()
    page.wait_for_selector("#feedbackBanner", state="visible")
    assert not page.is_visible("#processing")


def _login(page, app_url):
    page.goto(app_url)
    page.click("#tabAdmin")
    page.fill("#adminTokenInput", ADMIN_TOKEN)
    page.click("#adminLoginBtn")
    page.wait_for_selector("#adminFilters", state="visible")


def test_admin_filters_status_search_and_reset(page, app_url, fake_lm):
    fake_lm.verdict("NEEDS_REVIEW", "Low Quality", 10, "test post")
    httpx.post(f"{app_url}/api/comments", json={"author": "Tester", "content": "Testing testing"})
    _login(page, app_url)
    items = page.locator("#auditLogList .comment-item")
    assert items.count() == 4

    page.click(".chip[data-status='NEEDS_REVIEW']")
    page.wait_for_function("document.querySelectorAll('#auditLogList .comment-item').length === 1")
    assert "Testing testing" in items.first.inner_text()
    assert page.locator(".chip[data-status='NEEDS_REVIEW'] .chip-count").inner_text() == "1"

    page.click(".chip[data-status='']")
    page.wait_for_function("document.querySelectorAll('#auditLogList .comment-item').length === 4")
    page.fill("#filterSearch", "crypto")
    page.wait_for_function("document.querySelectorAll('#auditLogList .comment-item').length === 1")
    assert "CRYPTO" in items.first.inner_text()

    page.select_option("#filterCategory", "Clean")
    page.wait_for_selector("#auditLogList .empty")

    page.click("#filterReset")
    page.wait_for_function("document.querySelectorAll('#auditLogList .comment-item').length === 4")
    assert page.input_value("#filterSearch") == ""


def test_admin_load_more_pages_through_the_log(page, app_url, fake_lm):
    from moderator import api
    api.rate_limiter.reset()
    for i in range(20):  # 3 demo comments + 20 = 23, page size is 20
        fake_lm.verdict("APPROVED", "Clean", 0, "ok")
        api.rate_limiter.reset()
        httpx.post(f"{app_url}/api/comments", json={"author": "Bulk", "content": f"Comment {i}"})
    _login(page, app_url)
    assert page.locator("#auditLogList .comment-item").count() == 20
    assert page.inner_text("#resultInfo") == "Showing 20 of 23"
    page.click("#loadMoreBtn")
    page.wait_for_function("document.querySelectorAll('#auditLogList .comment-item').length === 23")
    assert not page.is_visible("#loadMoreBtn")


def test_admin_sees_who_decided_and_the_history(page, app_url, fake_lm, admin_headers):
    r = httpx.post(f"{app_url}/api/comments", json={"author": "Ivan", "content": "See https://example.org !!!"})
    cid = r.json()["id"]
    httpx.post(f"{app_url}/api/moderate", json={"comment_id": cid, "new_status": "REJECTED", "reason": "Checked."},
               headers=admin_headers)

    _login(page, app_url)
    item = page.locator("#auditLogList .comment-item").first
    assert "AI" in item.inner_text() and "Reviewed by admin" in item.inner_text()
    item.get_by_role("button", name="History").click()
    history = page.locator(f"#history-{cid}")
    history.wait_for(state="visible")
    text = history.inner_text()
    assert "AI — decided" in text and "rule: clean" in text and "found: url" in text
    assert "Moderator — changed" in text and "APPROVED → REJECTED" in text and "admin: “Checked.”" in text


def test_admin_sees_the_client_site_and_the_policy(page, app_url, fake_lm):
    """T19.C1-C2: a comment from a client site shows the site and post; its history names the policy."""
    fake_lm.verdict("NEEDS_REVIEW", "Borderline", 40, "Sarcasm.")
    r = httpx.post(f"{app_url}/api/v1/moderate", json={"author": "Reader", "content": "Sure, genius",
                                                        "post_ref": "post-42"}, headers={"X-API-Key": CLIENT_KEY})
    cid = r.json()["id"]
    _login(page, app_url)
    item = page.locator("#auditLogList .comment-item").first
    assert "from blog · post-42" in item.inner_text()
    item.get_by_role("button", name="History").click()
    history = page.locator(f"#history-{cid}")
    history.wait_for(state="visible")
    assert "policy: default v1" in history.inner_text()
    assert_no_axe_violations(page)


def test_public_feed_shows_older_comments_on_request(page, app_url):
    """T19.A7: 20 comments at a time; the count shows all of them."""
    from moderator import db, policy
    d = policy.Decision("APPROVED", "Clean", 0, "ok", "clean", "ai")
    for i in range(25):
        db.add_comment("Reader", f"Comment {i}", d, {})
    page.goto(app_url)
    items = page.locator("#publicCommentsList .comment-item")
    page.wait_for_function("document.querySelectorAll('#publicCommentsList .comment-item').length === 20")
    assert page.inner_text("#pubCount") == "27"
    page.click("#olderBtn")
    page.wait_for_function("document.querySelectorAll('#publicCommentsList .comment-item').length === 27")
    assert items.last.inner_text().count("Great breakdown") + items.last.inner_text().count("Страхотна") == 1
    assert not page.is_visible("#olderBtn")
    assert_no_axe_violations(page)


def test_both_tabs_have_no_axe_violations(page, app_url, fake_lm):
    """WCAG 2.1 A/AA, incl. colour contrast of the submit and approve buttons (white on #10b981 was 2.53:1)."""
    page.goto(app_url)
    page.wait_for_selector("#submitBtn")
    assert_no_axe_violations(page)
    _login(page, app_url)
    page.wait_for_selector("#auditLogList .btn-approve")
    assert_no_axe_violations(page)


def test_repeated_rejections_block_the_visitor_and_a_moderator_can_unblock(page, app_url, fake_lm):
    for i in range(3):                                     # the browser and httpx share the address 127.0.0.1
        fake_lm.verdict("REJECTED", "Spam", 90, "Advertising.")
        httpx.post(f"{app_url}/api/comments", json={"author": "Bot", "content": f"cheap ads {i}"})
    page.goto(app_url)
    fake_lm.verdict("REJECTED", "Spam", 90, "Advertising.")
    page.fill("#contentInput", "cheap ads 3")
    page.click("#submitBtn")                               # the fourth rejection blocks
    page.wait_for_selector("#feedbackBanner >> text=now blocked from commenting")
    assert page.locator("#submitBtn").is_disabled()
    page.reload()                                          # still disabled when the page is opened again
    page.wait_for_selector("#blockedNotice >> text=blocked from commenting until")
    assert page.locator("#submitBtn").is_disabled()

    _login(page, app_url)
    box = page.locator("#rejectionsBox")
    box.locator("text=Spam 4").wait_for()
    assert "4 rejected" in box.inner_text()
    box.get_by_role("button", name="Unblock").click()
    box.locator(".reason-form input").fill("Talked to the sender")
    box.get_by_role("button", name="Confirm").click()
    box.get_by_role("button", name="Unblock").wait_for(state="detached")
    actions = page.locator("#actionsBox")
    actions.locator("summary").click()
    actions.locator("text=Talked to the sender").wait_for()
    assert "admin unblocked visitor" in actions.inner_text()
    page.click("#tabPublic")
    page.reload()
    page.wait_for_function("!document.getElementById('submitBtn').disabled")


def test_times_are_shown_in_the_readers_local_time(browser, app_url, fake_lm):
    """Stored times are UTC (T25.S7); a reader in Tokyo sees Tokyo time, without the offset."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    fake_lm.verdict("APPROVED", "Clean", 0, "OK")
    httpx.post(f"{app_url}/api/comments", json={"author": "Tokyo reader", "content": "Hello from far away."})
    [stored] = [c for c in httpx.get(f"{app_url}/api/comments").json()["public"] if c["author"] == "Tokyo reader"]
    tokyo = datetime.fromisoformat(stored["created_at"]).astimezone(ZoneInfo("Asia/Tokyo"))
    expected = tokyo.strftime("%Y-%m-%d %H:%M")

    context = browser.new_context(timezone_id="Asia/Tokyo")
    try:
        page = context.new_page()
        page.goto(app_url)
        item = page.locator("#publicCommentsList .comment-item", has_text="Hello from far away.")
        item.wait_for()
        text = item.inner_text()
        assert expected in text and "+00:00" not in text and stored["created_at"] not in text
    finally:
        context.close()
