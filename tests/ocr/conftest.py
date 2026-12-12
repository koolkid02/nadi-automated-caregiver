from pathlib import Path

import pytest

from app.refdata.loader import load_reference_data
from app.rx.ocr import get_engine
from app.rx.ocr.parse import RxParser

ROOT = Path(__file__).resolve().parent.parent.parent
CORPUS = ROOT / "data" / "eval" / "rx_corpus"


@pytest.fixture(scope="session")
def ref():
    return load_reference_data(ROOT / "data")


@pytest.fixture(scope="session")
def parser(ref):
    return RxParser(ref)


def need_engine(name: str):
    """The engine, or a clean skip when its package, binary or key is missing here."""
    engine = get_engine(name)
    ok, why = engine.available()
    if not ok:
        pytest.skip(f"{name} unavailable: {why}")
    return engine
