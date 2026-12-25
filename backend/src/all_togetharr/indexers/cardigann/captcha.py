from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from all_togetharr.indexers.cardigann.client import CardigannClient, ErrorKind
from all_togetharr.indexers.cardigann.definition import CardigannDefinition, DefinitionError
from all_togetharr.indexers.cardigann.selector import parse_document
from all_togetharr.indexers.cardigann.session import LoginError, _render_headers
from all_togetharr.indexers.cardigann.template import render


@dataclass(frozen=True)
class CaptchaChallenge:
    image: bytes
    content_type: str
    input_name: str
    landing_url: str     # the login page the image came from
    landing_html: str    # its HTML; 119c submits this same form

def request_captcha(client: CardigannClient, definition: CardigannDefinition,
                    config: Mapping[str, str]) -> CaptchaChallenge | None:
    block = definition.login
    if block is None or block.captcha is None:
        return None
    captcha = block.captcha
    if not captcha.input:
        raise DefinitionError(f"{definition.id}: login.captcha.input is missing")
    if not captcha.selector:
        raise DefinitionError(f"{definition.id}: login.captcha.selector is missing")
    variables = {"Config": dict(config)}
    headers = _render_headers(block, definition, variables)
    landing = client.request("GET", render(block.path or "", variables), headers=headers)
    if landing.status_code == 401:
        raise LoginError(ErrorKind.UNAUTHORIZED, "401 Unauthorized")
    landing_url = str(landing.url)
    img = parse_document(landing.text).select_one(captcha.selector)
    if img is None or not img.get("src"):
        raise LoginError(ErrorKind.BAD_RESPONSE, "captcha image not found")
    image_url = client.resolve(img["src"], base=landing_url)
    resp = client.request("GET", image_url, headers={**headers, "Referer": landing_url})
    if resp.status_code >= 400:
        raise LoginError(ErrorKind.BAD_RESPONSE, f"captcha image HTTP {resp.status_code}")
    return CaptchaChallenge(image=resp.content,
        content_type=resp.headers.get("content-type", "image/jpeg").split(";")[0].strip(),
        input_name=captcha.input, landing_url=landing_url, landing_html=landing.text)
