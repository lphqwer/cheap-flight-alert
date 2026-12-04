from fli.search import SearchFlights

import scripts.smoke.google_link as gl


def test_fallback_url_checked_and_printed_when_search_returns_nothing(monkeypatch, capsys):
    checked = []
    monkeypatch.setattr(SearchFlights, "search", lambda *a, **k: [])
    monkeypatch.setattr(gl, "http_status", lambda url: checked.append(url) or "200")

    assert gl.main() == 1
    out = capsys.readouterr().out
    assert len(checked) == 1 and "travel/flights?q=Flights%20from%20TPE%20to%20NRT" in checked[0]
    assert checked[0] in out and "已核准備援" in out.strip().splitlines()[-1]
