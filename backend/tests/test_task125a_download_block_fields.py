import os
from pathlib import Path

import pytest

from all_togetharr.indexers.cardigann import load_definition
from all_togetharr.indexers.cardigann.definition import (
    DownloadBlock,
    DownloadSelectorBlock,
)


def test_download_block_fields_named():
    block = DownloadBlock.model_validate(
        {
            "method": "post",
            "headers": {"x-csrf": ["{{ .Config.k }}"]},
            "selectors": [
                {"selector": "a.dl", "attribute": "href", "usebeforeresponse": True}
            ],
        }
    )
    assert block.method == "post"
    assert block.headers == {"x-csrf": ["{{ .Config.k }}"]}
    assert block.selectors[0].use_before_response is True
    assert block.selectors[0].attribute == "href"
    assert "method" not in (block.model_extra or {})


def test_download_block_defaults():
    block = DownloadBlock.model_validate({})
    assert block.method is None
    assert block.headers is None
    assert DownloadSelectorBlock.model_validate({"selector": "a"}).use_before_response is None


def test_download_selector_dump_by_alias():
    assert DownloadSelectorBlock.model_validate({"selector": "a"}).model_dump(
        by_alias=True, exclude_none=True
    ) == {"selector": "a"}


def test_corpus_download_block_fields():
    corpus_dir = os.environ.get("CARDIGANN_DEFINITIONS_DIR")
    if not corpus_dir:
        pytest.skip("CARDIGANN_DEFINITIONS_DIR not set")
    corpus = Path(corpus_dir)
    if not corpus.is_dir():
        pytest.skip("corpus not present")
    files = sorted(corpus.glob("*.yml"))
    assert files
    failed = []
    with_method = 0
    for f in files:
        try:
            definition = load_definition(f)
        except Exception:
            failed.append(f.name)
            continue
        if definition.download is not None and definition.download.method is not None:
            with_method += 1
    assert failed == []
    assert with_method >= 1
