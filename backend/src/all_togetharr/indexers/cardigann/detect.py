"""Detection of empty/unauthorized cardigann responses.

Pure and offline: given a response body and the two configured signals,
classify it as ``"unauthorized"`` (a login page that looks logged out) or
``"no_results"`` (the configured no-results message, matched exactly), or
``None`` when neither signal applies.
"""

from __future__ import annotations

from all_togetharr.indexers.cardigann.selector import parse_document

__all__ = ["detect_empty_reason"]


def detect_empty_reason(
    body: str,
    *,
    login_test_selector: str | None,
    no_results_message: str | None,
    is_json: bool = False,
) -> str | None:
    """Classify an empty/unauthorized cardigann response body.

    The login signal wins over the no-results signal.
    """
    if login_test_selector and not is_json:
        if not parse_document(body).select_all(login_test_selector):
            return "unauthorized"
    if no_results_message is not None and body == no_results_message:
        return "no_results"
    return None
