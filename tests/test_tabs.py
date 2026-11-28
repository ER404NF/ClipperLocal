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
