"""Cardigann login flow (Prowlarr's ``CardigannRequestGenerator``).

Implements the ``login:`` block of a Cardigann definition against
:class:`~all_togetharr.indexers.cardigann.client.CardigannClient`: the
``post``, ``get``, ``oneurl``, ``cookie`` and ``form`` methods, the
``error:`` selector blocks, and session export with a 30-day expiry.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from urllib.parse import urlencode

import httpx

if TYPE_CHECKING:
    from all_togetharr.indexers.cardigann.captcha import CaptchaChallenge

from all_togetharr.indexers.cardigann.client import (
    CardigannClient,
    CardigannError,
    ErrorKind,
    SessionBlob,
    parse_cookie_header,
)
from all_togetharr.indexers.cardigann.definition import CardigannDefinition, LoginBlock
from all_togetharr.indexers.cardigann.flaresolverr import FlareSolverrClient, is_challenge
from all_togetharr.indexers.cardigann.selector import Document, Tag, apply_block, parse_document
from all_togetharr.indexers.cardigann.template import render

SESSION_LIFETIME = timedelta(days=30)


class LoginError(CardigannError):
    """Raised when a tracker login fails (bad credentials or bad page)."""


def login(
    client: CardigannClient,
    definition: CardigannDefinition,
    config: Mapping[str, str],
    *,
    now: datetime | None = None,
    captcha: tuple[CaptchaChallenge, str] | None = None,
) -> SessionBlob:
    """Run ``definition.login`` with ``config`` and export the session.

    Raises :class:`LoginError` (kind ``UNAUTHORIZED`` for credential
    problems, ``BAD_RESPONSE`` for a page that does not match the
    definition).
    """
    block = definition.login
    variables: dict[str, object] = {"Config": dict(config)}

    # Secrets first: every password setting plus a configured raw cookie.
    for setting in definition.settings or []:
        if setting.type == "password":
            client.add_secret(config.get(setting.name))
    client.add_secret(config.get("cookie"))
    if captcha is not None:
        client.add_secret(captcha[1])

    if block is None:
        return client.export_session(_expires_at(now))

    if block.captcha is not None and captcha is None:
        raise LoginError(ErrorKind.CAPTCHA_FAILED, "captcha required")

    headers = _render_headers(block, definition, variables)
    # Any login cookies are in the jar before the first request goes out.
    login_cookies = parse_cookie_header("; ".join(block.cookies or []))
    if captcha is not None:
        client.set_cookies({**client.cookies, **login_cookies})
    else:
        client.set_cookies(login_cookies)

    inputs = {
        str(key): render(str(value), variables) for key, value in (block.inputs or {}).items()
    }
    path = render(block.path or "", variables)
    method = (block.method or "").lower()

    if method == "post":
        resp = client.request(
            "POST", path, data=inputs, headers={**headers, "Referer": client.site_link}
        )
    elif method == "get":
        url = path + "?" + urlencode(inputs)
        resp = client.request("GET", url, headers={**headers, "Referer": client.site_link})
    elif method == "oneurl":
        if "oneurl" not in inputs:
            raise LoginError(ErrorKind.BAD_RESPONSE, "oneurl input missing")
        url = path + inputs["oneurl"]
        resp = client.request("GET", url, headers={**headers, "Referer": client.site_link})
    elif method == "cookie":
        value = inputs.get("cookie") or config.get("cookie") or ""
        if not value:
            raise LoginError(ErrorKind.UNAUTHORIZED, "no cookie configured")
        client.set_cookies(parse_cookie_header(value))
        verify_login(client, definition, config)
        return client.export_session(_expires_at(now))
    elif method == "form":
        resp = _form_login(client, block, path, headers, inputs, variables, captcha)
    else:
        raise LoginError(ErrorKind.BAD_RESPONSE, f"unsupported login method {block.method!r}")

    try:
        _check_login_response(resp, block, variables)
        verify_login(client, definition, config)
    except LoginError as exc:
        if captcha is not None and exc.kind == ErrorKind.UNAUTHORIZED:
            raise LoginError(ErrorKind.CAPTCHA_FAILED, exc.detail) from None
        raise
    return client.export_session(_expires_at(now))


# ---------------------------------------------------------------------------
# Re-login helpers
# ---------------------------------------------------------------------------


def login_needed(response: httpx.Response, definition: CardigannDefinition) -> bool:
    """Prowlarr ``CheckIfLoginIsNeeded``, in this order."""
    # 1. definition.login is None -> False
    if definition.login is None:
        return False
    # 2. response.is_redirect -> True
    if response.is_redirect:
        return True
    # 3. response.status_code >= 400 -> True
    if response.status_code >= 400:
        return True
    # 4. test block: a 200 HTML page missing the selector means logged out
    test = definition.login.test
    if test and test.selector and "html" in response.headers.get("content-type", "text/html"):
        if parse_document(response.text).select_all(test.selector) == []:
            return True
    # 5. -> False
    return False


def verify_login(
    client: CardigannClient,
    definition: CardigannDefinition,
    config: Mapping[str, str],
) -> None:
    """Run the login test block; raise :class:`LoginError` if it fails."""
    test = definition.login.test if definition.login else None
    if not test or not test.path:
        return
    resp = client.request("GET", render(test.path, {"Config": dict(config)}))
    if login_needed(resp, definition):
        raise LoginError(ErrorKind.UNAUTHORIZED, "login test failed")


def _is_magnet_redirect(resp: httpx.Response) -> bool:
    return resp.is_redirect and resp.headers.get("location", "").lower().startswith("magnet:")


def fetch(
    client: CardigannClient,
    definition: CardigannDefinition,
    config: Mapping[str, str],
    method: str,
    url: str,
    *,
    flaresolverr: FlareSolverrClient | None = None,
    follow_redirects: bool | None = None,
    **kwargs,
) -> httpx.Response:
    """Request ``url``; clear a Cloudflare challenge once through FlareSolverr,
    and re-login once and retry if the session is expired."""
    follow = bool(definition.follow_redirect) if follow_redirects is None else follow_redirects
    resp = client.request(method, url, follow_redirects=follow, **kwargs)
    if is_challenge(resp):
        if flaresolverr is None:
            raise CardigannError(
                ErrorKind.BAD_RESPONSE, "blocked by a Cloudflare challenge; set up FlareSolverr"
            )
        _solve_challenge(client, flaresolverr, method, url, kwargs.get("data"))
        resp = client.request(method, url, follow_redirects=follow, **kwargs)
        if is_challenge(resp):
            raise CardigannError(
                ErrorKind.BAD_RESPONSE, "Cloudflare challenge not cleared by FlareSolverr"
            )
    if _is_magnet_redirect(resp):
        return resp
    if not login_needed(resp, definition):
        return resp
    login(client, definition, config)  # one re-login
    resp = client.request(method, url, follow_redirects=follow, **kwargs)  # one retry
    if _is_magnet_redirect(resp):
        return resp
    if login_needed(resp, definition):
        raise LoginError(ErrorKind.UNAUTHORIZED, "session expired and re-login did not help")
    return resp


def _solve_challenge(client, flaresolverr, method, url, data) -> None:
    """Adopt FlareSolverr's cookies and User-Agent as the session."""
    try:
        solution = flaresolverr.solve(method, client.resolve(url), data)
    except CardigannError as exc:
        raise CardigannError(exc.kind, client.redact(exc.detail or "")) from None
    except (KeyError, TypeError, ValueError):
        raise CardigannError(ErrorKind.BAD_RESPONSE, "FlareSolverr: invalid solution") from None
    client.set_cookies({**client.cookies, **solution.cookies})
    if solution.user_agent:
        client.user_agent = solution.user_agent


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _expires_at(now: datetime | None) -> datetime:
    return (now or datetime.now(UTC)) + SESSION_LIFETIME


def _render_headers(
    block: LoginBlock, definition: CardigannDefinition, variables: dict[str, object]
) -> dict[str, str]:
    """``login.headers`` when set, else ``search.headers``; list values use item 0."""
    raw = block.headers
    if not raw and definition.search is not None:
        raw = definition.search.headers
    headers: dict[str, str] = {}
    for name, value in (raw or {}).items():
        if isinstance(value, list):
            value = value[0] if value else ""
        headers[str(name)] = render(str(value), variables)
    return headers


def _selector_value(
    doc: Document,
    name: str,
    block_dump: Mapping[str, object],
    optional: bool | None,
    variables: dict[str, object],
) -> str | None:
    value = apply_block(doc, dict(block_dump), variables)
    if value is None and not optional:
        raise LoginError(ErrorKind.BAD_RESPONSE, f"selectorinput {name} not found")
    return value


def _form_login(
    client: CardigannClient,
    block: LoginBlock,
    path: str,
    headers: Mapping[str, str],
    inputs: Mapping[str, str],
    variables: dict[str, object],
    captcha: tuple[CaptchaChallenge, str] | None = None,
):
    """The ``form`` method: scrape the landing page, fill it, POST it."""
    if captcha is not None:
        # The captcha belongs to the page it was fetched from: reuse that page.
        login_url = captcha[0].landing_url
        doc = parse_document(captcha[0].landing_html)
    else:
        landing = client.request("GET", path, headers=dict(headers))
        if landing.status_code == 401:
            raise LoginError(ErrorKind.UNAUTHORIZED, "401 Unauthorized")
        login_url = str(landing.url)
        doc = parse_document(landing.text)

    form = doc.select_one(str(block.form) if block.form else "form")
    if form is None:
        raise LoginError(ErrorKind.BAD_RESPONSE, "login form not found")

    # Every enabled, named input on the form is submitted (submit buttons
    # included); unchecked checkboxes and radios are dropped.
    pairs: dict[str, str] = {}
    for field in form.select("input"):
        name = field.get("name")
        if not name or field.has_attr("disabled"):
            continue
        field_type = (field.get("type") or "").lower()
        if field_type in ("checkbox", "radio") and not field.has_attr("checked"):
            continue
        pairs[str(name)] = field.get("value", "")

    if block.selectors:
        # Keys are CSS selectors; the named element they match gets the value.
        for key, value in inputs.items():
            el = doc.select_one(key)
            if el is None:
                raise LoginError(ErrorKind.BAD_RESPONSE, f"login input {key} not found")
            name = el.get("name")
            if not name:
                raise LoginError(ErrorKind.BAD_RESPONSE, f"login input {key} has no name")
            pairs[str(name)] = value
    else:
        pairs.update(inputs)

    for name, selector in (block.selectorinputs or {}).items():
        value = _selector_value(
            doc, name, selector.model_dump(exclude_none=True), selector.optional, variables
        )
        if value is not None:
            pairs[name] = value

    action = block.submitpath or form.get("action") or ""
    query: dict[str, str] = {}
    for name, selector in (block.getselectorinputs or {}).items():
        value = _selector_value(
            doc, name, selector.model_dump(exclude_none=True), selector.optional, variables
        )
        if value is not None:
            query[name] = value
    if query:
        action += "?" + urlencode(query)

    if captcha is not None:
        pairs[captcha[0].input_name] = captcha[1]

    submit_url = client.resolve(action, base=login_url)
    return client.request("POST", submit_url, data=pairs, headers={**headers, "Referer": login_url})


def _check_login_response(resp, block: LoginBlock, variables: dict[str, object]) -> None:
    """Raise :class:`LoginError` on a 401 or a matching ``error:`` block."""
    if resp.status_code == 401:
        raise LoginError(ErrorKind.UNAUTHORIZED, "401 Unauthorized")
    doc = parse_document(resp.text)
    for error_block in block.error or []:
        if not error_block.selector:
            continue
        el = doc.select_one(error_block.selector)
        if el is None:
            continue
        message = _error_message(doc, el, error_block, variables).strip()
        raise LoginError(ErrorKind.UNAUTHORIZED, "Error: " + message)


def _error_message(doc: Document, el: Tag, error_block, variables: dict[str, object]) -> str:
    message = error_block.message
    if isinstance(message, str):
        return render(message, variables)
    if message is not None and message.selector:
        inner = doc.select_one(message.selector)
        return inner.get_text() if inner is not None else ""
    if message is not None and message.text is not None:
        return render(message.text, variables)
    return el.get_text()
