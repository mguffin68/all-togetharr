"""Task 129a: definition detail exposes Newznab category id per category."""

from types import SimpleNamespace

from all_togetharr.indexers.definition_routes import get_definition


class FakeStore:
    def __init__(self, definition, custom_dir):
        self._definition = definition
        self.custom_dir = custom_dir

    def load(self, file):
        return self._definition


def _definition():
    return SimpleNamespace(
        id="t",
        name="T",
        description="d",
        type="private",
        language="en-US",
        links=["https://t.example/"],
        settings=[],
        caps=SimpleNamespace(
            category_mappings=[
                SimpleNamespace(id=1, cat="Movies/UHD", desc="UHD"),
                SimpleNamespace(id=2, cat="TV", desc="TV"),
                SimpleNamespace(id=3, cat="Weird/Thing", desc="x"),
                SimpleNamespace(id=4, cat=None, desc="y"),
            ],
            modes={"search": ["q"]},
        ),
    )


def test_newznab_ids_and_shape(tmp_path):
    store = FakeStore(_definition(), tmp_path)
    result = get_definition("t.yml", store)

    categories = result["caps"]["categories"]
    assert [c["newznab"] for c in categories] == [2045, 5000, None, None]
    assert categories[0] == {
        "id": "1",
        "cat": "Movies/UHD",
        "desc": "UHD",
        "newznab": 2045,
    }
    assert result["caps"]["modes"] == ["search"]
