import sys

import scripts.smoke.kiwi_mcp as km


def run_with(monkeypatch, capsys, result):
    async def fake_search(args):
        return result

    monkeypatch.setattr(km, "search", fake_search)
    monkeypatch.setattr(sys, "argv", ["kiwi_mcp"])
    rc = km.main()
    return rc, capsys.readouterr().out.strip().splitlines()[-1]


def test_empty_itineraries_is_not_success(monkeypatch, capsys):
    rc, last = run_with(monkeypatch, capsys, (['{"itineraries": []}'], {"itineraries": []}, False))
    assert rc == 1 and last.startswith("結論：不成立")


def test_itineraries_present_is_success(monkeypatch, capsys):
    rc, last = run_with(monkeypatch, capsys, ([], {"itineraries": [{"price": 8292.0}]}, False))
    assert rc == 0 and last.startswith("結論：成立")
