"""The box "Moderators against the model" in the moderator panel, and the comment buttons on a phone."""
import json

import httpx
import pytest
from axe import assert_no_axe_violations
from conftest import ADMIN_TOKEN

pytestmark = pytest.mark.e2e

FIGURES = {
    "published": {"total": 412, "overruled": 9, "overrule_rate": 0.0218},
    "held": {"total": 63, "waiting": 7, "approved": 38, "rejected": 15, "deleted": 3}, "fallback": 2,
    "by_category": {"Borderline": {"published": 0, "overruled": 0, "held": 22, "approved": 9, "rejected": 9},
                    "Clean": {"published": 412, "overruled": 9, "held": 24, "approved": 21, "rejected": 1}}}
HEADERS = {"X-Admin-Token": ADMIN_TOKEN}


def open_panel(page, app_url, figures=None, width=1000):
    if figures:
        page.route("**/api/admin/agreement", lambda route: route.fulfill(json=figures))
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(app_url)
    page.click("#tabAdmin")
    page.fill("#adminTokenInput", ADMIN_TOKEN)
    page.click("#adminLoginBtn")
    page.wait_for_selector("#agreementBox", state="visible", timeout=5000)


def test_closed_it_shows_the_main_figure_and_open_the_details(page, app_url):
    open_panel(page, app_url, FIGURES)
    summary = page.locator("#agreementBox summary")
    assert summary.inner_text() == "Moderators against the model: 9 of 412 published taken down (2.2%)"
    assert not page.locator("#agreementDetails").is_visible()
    summary.click()
    details = page.inner_text("#agreementDetails")
    assert "63" in details and "38 approved, 15 blocked, 3 deleted, 7 waiting" in details
    assert "2 more" in details                                           # the model did not answer
    assert page.locator("#agreementDetails tbody tr").first.inner_text().split() == [
        "Borderline", "–", "–", "22", "9", "9"]
    assert_no_axe_violations(page)

    page.click("[data-lang=bg]")
    page.wait_for_function("document.querySelector('#agreementBox summary').innerText.includes('свалени 9 от 412')")
    assert "(2,2%)" in summary.inner_text()
    assert page.locator("#agreementDetails").is_visible()                # still open


def test_few_decisions_give_counts_without_a_percentage(page, app_url, fake_lm):
    fake_lm.verdict("APPROVED", "Clean", 5, "Fine.")
    cid = httpx.post(f"{app_url}/api/comments", json={"author": "A", "content": "A real comment."}).json()["id"]
    open_panel(page, app_url)
    summary = page.locator("#agreementBox summary")
    assert summary.inner_text().endswith("0 of 1 published taken down")

    card = page.locator(".comment-item", has_text="A real comment.").last      # a decision here changes the figure
    card.locator(".btn-reject").click()
    page.fill(".reason-form input", "Not suitable.")
    page.click(".reason-form .btn-confirm")
    page.wait_for_function("document.querySelector('#agreementBox summary').innerText.includes('1 of 1')")
    assert "%" not in summary.inner_text()

    summary.click()
    with page.expect_download() as download:
        page.click("#agreementDownload")
    assert download.value.suggested_filename == "moderator-cases.jsonl"
    with open(download.value.path(), encoding="utf-8") as f:
        assert json.loads(f.readline())["id"] == f"moderator-{cid}"


def test_nothing_decided_yet(page, app_url):
    open_panel(page, app_url)
    assert page.inner_text("#agreementBox summary") == "Moderators against the model: no automatic decisions yet"
    page.click("#agreementBox summary")
    assert page.locator("#agreementDetails table").count() == 0
    assert page.locator("#agreementDownload").count() == 0


@pytest.mark.parametrize("lang", ["en", "bg"])
@pytest.mark.parametrize("width", [320, 375])
@pytest.mark.parametrize("font", ["system-ui", "Verdana, 'DejaVu Sans'; letter-spacing: 0.4px"])   # wide, as on Linux
def test_on_a_phone_everything_fits(page, app_url, lang, width, font):
    row = FIGURES["by_category"]["Borderline"]
    long_names = {"by_category": FIGURES["by_category"] | {"Harassment": row, "Prompt Injection": row}}
    open_panel(page, app_url, FIGURES | long_names, width)
    page.add_style_tag(content=f"* {{ font-family: {font}; }}")
    page.click(f"[data-lang={lang}]")
    page.click("#agreementBox summary")
    page.wait_for_selector("#auditLogList .btn-delete")
    cut = page.evaluate("""() => {
        const out = [];
        for (const el of document.querySelectorAll('#agreementDetails *, #auditLogList button')) {
            const box = el.closest('.comment-item, .rejections').getBoundingClientRect();
            const r = el.getBoundingClientRect();
            if (r.width && (r.right > box.right + 0.5 || r.left < box.left)) out.push(el.outerHTML.slice(0, 80));
        }
        return out;
    }""")
    assert cut == []
    assert page.locator("#agreementDetails thead th:visible").count() == 4     # category, held, approved, blocked


def test_logging_out_hides_the_figures(page, app_url):
    open_panel(page, app_url, FIGURES)
    page.route("**/api/admin/comments?*", lambda route: route.fulfill(status=401, json={}))
    page.click("#filterReset")
    page.wait_for_selector("#adminLogin", state="visible")
    assert not page.locator("#agreementBox").is_visible()
