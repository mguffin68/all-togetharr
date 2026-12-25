"""Task 116e: ``rows.dateheaders`` in ``parse_rows``."""

from __future__ import annotations

from all_togetharr.indexers.cardigann.parser import parse_rows

HTML = ('<table width="95%"><tbody>'
  '<tr><td class="ui-widget-header">Torrents added <b>Monday 01 Dec 2025</b></td></tr>'
  '<tr class="trhover"><td><a href="/t/1">One</a></td></tr>'
  '<tr class="trhover"><td><a href="/t/2">Two</a></td></tr>'
  '<tr><td class="ui-widget-header">Torrents added <b>Sunday 30 Nov 2025</b></td></tr>'
  '<tr class="trhover"><td><a href="/t/3">Three</a></td></tr>'
  '</tbody></table>')
DH = {"selector": "td.ui-widget-header",
      "filters": [{"name": "replace", "args": ["Torrents added ", ""]},
                  {"name": "dateparse", "args": "dddd dd MMM yyyy"}]}
SEARCH = {"rows": {"selector": "tr.trhover", "dateheaders": DH},
          "fields": {"title": {"selector": "a"}}}


def test_rows_get_date_from_nearest_preceding_header() -> None:
    rows = parse_rows(HTML, SEARCH, {})
    assert [r["title"] for r in rows] == ["One", "Two", "Three"]
    assert [r["date"] for r in rows] == [
        "Mon, 01 Dec 2025 00:00:00 +0000",
        "Mon, 01 Dec 2025 00:00:00 +0000",
        "Sun, 30 Nov 2025 00:00:00 +0000",
    ]


def test_date_field_is_overridden_by_header_date() -> None:
    search = {"rows": {"selector": "tr.trhover", "dateheaders": DH},
              "fields": {"title": {"selector": "a"},
                         "date": {"text": "x"}}}
    rows = parse_rows(HTML, search, {})
    assert [r["date"] for r in rows] == [
        "Mon, 01 Dec 2025 00:00:00 +0000",
        "Mon, 01 Dec 2025 00:00:00 +0000",
        "Sun, 30 Nov 2025 00:00:00 +0000",
    ]


def test_missing_header_drops_row_when_required() -> None:
    html = ('<table width="95%"><tbody>'
      '<tr class="trhover"><td><a href="/t/1">One</a></td></tr>'
      '<tr class="trhover"><td><a href="/t/2">Two</a></td></tr>'
      '<tr><td class="ui-widget-header">Torrents added <b>Sunday 30 Nov 2025</b></td></tr>'
      '<tr class="trhover"><td><a href="/t/3">Three</a></td></tr>'
      '</tbody></table>')
    rows = parse_rows(html, SEARCH, {})
    assert [r["title"] for r in rows] == ["Three"]


def test_missing_header_keeps_row_when_optional() -> None:
    html = ('<table width="95%"><tbody>'
      '<tr class="trhover"><td><a href="/t/1">One</a></td></tr>'
      '<tr class="trhover"><td><a href="/t/2">Two</a></td></tr>'
      '<tr><td class="ui-widget-header">Torrents added <b>Sunday 30 Nov 2025</b></td></tr>'
      '<tr class="trhover"><td><a href="/t/3">Three</a></td></tr>'
      '</tbody></table>')
    dh = dict(DH, optional=True)
    search = {"rows": {"selector": "tr.trhover", "dateheaders": dh},
              "fields": {"title": {"selector": "a"}}}
    rows = parse_rows(html, search, {})
    assert [r["title"] for r in rows] == ["One", "Two", "Three"]
    assert "date" not in rows[0]
    assert "date" not in rows[1]
    assert rows[2]["date"] == "Sun, 30 Nov 2025 00:00:00 +0000"


def test_no_dateheaders_block_leaves_rows_unchanged() -> None:
    search = {"rows": {"selector": "tr.trhover"},
              "fields": {"title": {"selector": "a"}}}
    rows = parse_rows(HTML, search, {})
    assert len(rows) == 3
    assert all("date" not in r for r in rows)


def test_parent_sibling_fallback_across_tbodies() -> None:
    html = ('<table width="95%">'
      '<tbody>'
      '<tr><td class="ui-widget-header">Torrents added <b>Monday 01 Dec 2025</b></td></tr>'
      '</tbody>'
      '<tbody>'
      '<tr class="trhover"><td><a href="/t/1">One</a></td></tr>'
      '</tbody>'
      '</table>')
    rows = parse_rows(html, SEARCH, {})
    assert [r["title"] for r in rows] == ["One"]
    assert rows[0]["date"] == "Mon, 01 Dec 2025 00:00:00 +0000"
