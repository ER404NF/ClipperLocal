"""Account tabs: each account keeps the same DevTools port for good, so the crew never attaches to another account's tab."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("CLIPPERLOCAL_DATA", tempfile.mkdtemp(prefix="clipperlocal_test_"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from app import agent_browser, browser_ctl, channels, db  # noqa: E402


@pytest.fixture(autouse=True)
def clean():
    db.q("DELETE FROM channels")
    db.q("DELETE FROM tab_ports")
    yield


def ports():
    return {t["key"]: t["cdp_port"] for t in browser_ctl.tabs()}


def test_ports_do_not_shift_when_accounts_are_added_or_removed():
    channels.save("tiktok", "b", "browser")
    channels.save("youtube", "c", "browser")
    before = ports()
    assert before["tiktok:b"] == 9301 and before["youtube:c"] == 9302
    channels.save("instagram", "a", "browser")   # sorts before the others: used to push every port up by one
    after = ports()
    assert after["tiktok:b"] == before["tiktok:b"] and after["youtube:c"] == before["youtube:c"]
    assert after["instagram:a"] == 9303
    db.q("DELETE FROM channels WHERE name='b'")   # a removed account's port is never given to someone else
    channels.save("tiktok", "d", "browser")
    final = ports()
    assert final["youtube:c"] == before["youtube:c"] and final["tiktok:d"] == 9304 and 9301 not in final.values()


def test_every_tab_has_its_own_port_and_the_research_tab_keeps_its_own():
    for p, n in (("tiktok", "x"), ("tiktok", "y"), ("youtube", "x"), ("instagram", "x")):
        channels.save(p, n, "browser")
    tabs = browser_ctl.tabs()
    nums = [t["cdp_port"] for t in tabs]
    assert len(nums) == len(set(nums))
    research = next(t for t in tabs if t["key"] == agent_browser.AGENT_TAB)
    assert research["cdp_port"] == browser_ctl.TAB_BASE_PORT - 1


def test_the_same_account_always_gets_the_same_port():
    channels.save("tiktok", "main", "browser")
    assert ports() == ports()
    assert db.tab_port("tiktok:main") == ports()["tiktok:main"]


# ------------------------------------------------------------------ a tab that should exit through Italy must prove it
class FakePage:
    def __init__(self, answers):
        self.answers, self.closed = answers, False

    def goto(self, url):
        pass

    def evaluate(self, js, url):
        a = self.answers[url]
        if isinstance(a, Exception):
            raise a
        return a

    def close(self):
        self.closed = True


class FakeCtx:
    def __init__(self, answers):
        self.page = FakePage(answers)

    def new_page(self):
        return self.page


ITALY = {"proxy": "socks5://100.1.1.1:1080"}


@pytest.fixture(autouse=True)
def fresh_cache():
    browser_ctl._exit_cache.clear()


def test_a_tab_exiting_through_italy_may_work():
    ctx = FakeCtx({"https://ipinfo.io/json": {"country": "IT"}})
    assert browser_ctl.exit_guard(ctx, "tiktok:a", ITALY, "IT") == "" and ctx.page.closed


def test_a_tab_exiting_through_turkey_is_stopped_and_told_what_to_do():
    ctx = FakeCtx({"https://ipinfo.io/json": {"country": "TR"}})
    msg = browser_ctl.exit_guard(ctx, "tiktok:a", ITALY, "IT")
    assert "TR, not IT" in msg and "reopen ClipperLocal" in msg and "Nothing was posted" in msg


def test_a_tab_that_cannot_prove_its_country_is_stopped():
    ctx = FakeCtx({"https://ipinfo.io/json": RuntimeError("blocked"), "https://api.country.is/": RuntimeError("blocked")})
    assert "Couldn't confirm" in browser_ctl.exit_guard(ctx, "tiktok:a", ITALY, "IT")


def test_the_second_service_is_used_when_the_first_is_down():
    ctx = FakeCtx({"https://ipinfo.io/json": RuntimeError("down"), "https://api.country.is/": {"country": "it"}})
    assert browser_ctl.exit_guard(ctx, "tiktok:a", ITALY, "IT") == ""


def test_a_direct_tab_is_not_checked():
    ctx = FakeCtx({})
    assert browser_ctl.exit_guard(ctx, "tiktok:a", {"proxy": ""}, "IT") == ""


def test_the_answer_is_remembered_for_a_few_minutes():
    ctx = FakeCtx({"https://ipinfo.io/json": {"country": "IT"}})
    browser_ctl.exit_guard(ctx, "tiktok:a", ITALY, "IT")
    ctx.page.answers = {}   # would raise KeyError if asked again
    assert browser_ctl.exit_guard(ctx, "tiktok:a", ITALY, "IT") == ""


def test_when_a_second_page_is_not_allowed_the_current_page_is_used():
    class NoNewPage:
        def new_page(self):
            raise RuntimeError("not supported")
    current = FakePage({"https://ipinfo.io/json": {"country": "IT"}})
    assert browser_ctl.exit_guard(NoNewPage(), "tiktok:a", ITALY, "IT", page=current) == ""
    assert not current.closed   # it's the account's own page: never closed
    browser_ctl._exit_cache.clear()
    assert "Couldn't confirm" in browser_ctl.exit_guard(NoNewPage(), "tiktok:b", ITALY, "IT", page=None)
