from importlib import resources

import pytest

from pharmarag.ingest import ingest_jsonl
from pharmarag.store import Store


@pytest.fixture()
def demo_store():
    store = Store(":memory:")
    with resources.as_file(resources.files("pharmarag").joinpath("demo/demo_monographs.jsonl")) as p:
        rep = ingest_jsonl(store, p)
    assert not rep.rejected
    return store
