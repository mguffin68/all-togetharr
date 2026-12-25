"""Test-before-save probe for a Cardigann indexer definition.

Logs in from the definition + settings (without any database row), reads the
caps, runs one small RSS query and reports. When the site needs a captcha, the
first call returns the image and a token; a second call with the token and the
typed code finishes the login.
"""

from __future__ import annotations

import base64
import secrets
import time
from collections.abc import Mapping
from dataclasses import dataclass

from all_togetharr.indexers.cardigann.captcha import CaptchaChallenge, request_captcha
from all_togetharr.indexers.cardigann.client import CardigannClient, CardigannError, SessionBlob
from all_togetharr.indexers.cardigann.definition import DefinitionError
from all_togetharr.indexers.cardigann.flaresolverr import FlareSolverrClient
from all_togetharr.indexers.cardigann.indexer import (
    CardigannIndexer,
    config_variables,
    modes_for,
)
from all_togetharr.indexers.cardigann.selector import SelectorError
from all_togetharr.indexers.cardigann.session import login
from all_togetharr.indexers.cardigann.template import TemplateError
from all_togetharr.indexers.torznab import TorznabError

CAPTCHA_TTL_SECONDS = 300


@dataclass(frozen=True)
class ProbeResult:
    ok: bool
    login_ok: bool
    categories: list[int]
    modes: list[str]                 # sorted mode names
    result_count: int
    sample: list[str]                # up to 3 release TITLES only, never URLs
    error_kind: str | None = None
    detail: str | None = None        # always passed through client.redact
    captcha: dict | None = None      # {"token", "image_base64", "content_type"}
    session: SessionBlob | None = None   # the logged-in session, for the caller to keep


class CaptchaStore:
    """Holds a pending captcha between the two test requests. Single use, 5 min."""

    def __init__(self, *, clock=time.monotonic, ttl=CAPTCHA_TTL_SECONDS):
        self._clock = clock
        self._ttl = ttl
        self._entries: dict[str, tuple[float, dict]] = {}

    def put(self, entry: dict) -> str:
        now = self._clock()
        self._entries = {
            key: item for key, item in self._entries.items()
            if now - item[0] <= self._ttl
        }
        token = secrets.token_urlsafe(24)
        self._entries[token] = (now, entry)
        return token

    def take(self, token: str) -> dict | None:
        item = self._entries.pop(token, None)
        if item is None:
            return None
        created, entry = item
        if self._clock() - created > self._ttl:
            return None
        return entry


def _login_config(definition, values: Mapping[str, str], site_link: str) -> dict:
    variables = config_variables(definition, values, site_link)
    return {k: ("" if v is None else str(v)) for k, v in variables.items()}


def probe(
    definition,
    values: Mapping[str, str],
    *,
    site_link: str,
    captcha_store: CaptchaStore,
    captcha_answer: tuple[str, str] | None = None,   # (token, code)
    transport=None,
    proxy: str | None = None,
    flaresolverr_url: str | None = None,
    flaresolverr_transport=None,
) -> ProbeResult:
    try:
        client = CardigannClient(
            site_link, transport=transport, proxy=proxy, encoding=definition.encoding
        )
    except ValueError:
        return ProbeResult(
            ok=False, login_ok=False, categories=[], modes=[], result_count=0, sample=[],
            error_kind="bad_response", detail="proxy: unsupported scheme",
        )

    fs = None
    login_ok = False
    try:
        # Secrets must be registered before any request goes out.
        try:
            temp = CardigannIndexer(definition, values, client)
            for secret in temp.secrets:
                client.add_secret(secret)

            config = _login_config(definition, values, site_link)
            blob = None
            try:
                if definition.login is None:
                    pass  # No login block: the adapter starts already authenticated.
                elif definition.login.captcha is not None and captcha_answer is None:
                    challenge = request_captcha(client, definition, config)
                    token = captcha_store.put({
                        "cookies": dict(client.cookies),
                        "landing_url": challenge.landing_url,
                        "landing_html": challenge.landing_html,
                        "input_name": challenge.input_name,
                        "content_type": challenge.content_type,
                    })
                    return ProbeResult(
                        ok=False, login_ok=False, categories=[], modes=[],
                        result_count=0, sample=[],
                        error_kind="captcha_required",
                        detail="This indexer needs a captcha",
                        captcha={
                            "token": token,
                            "image_base64": base64.b64encode(challenge.image).decode("ascii"),
                            "content_type": challenge.content_type,
                        },
                    )
                elif captcha_answer is not None:
                    token, code = captcha_answer
                    entry = captcha_store.take(token)
                    if entry is None:
                        return ProbeResult(
                            ok=False, login_ok=False, categories=[], modes=[],
                            result_count=0, sample=[], error_kind="captcha_failed",
                            detail="The captcha expired; try again",
                        )
                    client.set_cookies(entry["cookies"])
                    challenge = CaptchaChallenge(
                        image=b"",
                        content_type=entry["content_type"],
                        input_name=entry["input_name"],
                        landing_url=entry["landing_url"],
                        landing_html=entry["landing_html"],
                    )
                    blob = login(client, definition, config, captcha=(challenge, code))
                else:
                    blob = login(client, definition, config)
            except (DefinitionError, TemplateError, SelectorError, LookupError,
                    TypeError, ValueError, KeyError) as exc:
                return ProbeResult(
                    ok=False, login_ok=False, categories=[], modes=[],
                    result_count=0, sample=[],
                    error_kind="definition", detail=client.redact(str(exc)),
                )
            except CardigannError as exc:
                return ProbeResult(
                    ok=False, login_ok=False, categories=[], modes=[],
                    result_count=0, sample=[],
                    error_kind=str(exc.kind), detail=client.redact(exc.detail or ""),
                )
            login_ok = True

            if flaresolverr_url and any(
                s.type == "info_flaresolverr" for s in definition.settings or []
            ):
                fs = FlareSolverrClient(flaresolverr_url, transport=flaresolverr_transport)
            adapter = CardigannIndexer(definition, values, client, flaresolverr=fs, session=blob)
            caps = adapter.caps()
            modes = sorted(modes_for(definition)["modes"])
        except (DefinitionError, TemplateError, SelectorError, LookupError,
                TypeError, ValueError, KeyError) as exc:
            return ProbeResult(
                ok=False, login_ok=login_ok, categories=[], modes=[],
                result_count=0, sample=[],
                error_kind="definition", detail=client.redact(str(exc)),
            )

        try:
            items = adapter.rss()
            return ProbeResult(
                ok=True, login_ok=login_ok, categories=caps.categories, modes=modes,
                result_count=len(items),
                sample=[client.redact(i.title) for i in items[:3]], session=blob,
            )
        except TorznabError as exc:
            return ProbeResult(
                ok=False, login_ok=login_ok, categories=caps.categories, modes=modes,
                result_count=0, sample=[], error_kind=str(exc.kind),
                detail=client.redact(exc.detail or ""),
            )
    finally:
        client.close()
        if fs is not None:
            fs.close()
