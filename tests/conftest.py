import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import config  # noqa: E402


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    """Every test that writes data gets its own empty data folder."""
    old = (config.DATA_DIR, config.RAW_DIR, config.STATE_DIR, config.STAGING_DIR,
           config.WAREHOUSE_PATH, config.MANIFEST_PATH)
    config.set_data_dir(tmp_path / "data")
    monkeypatch.setattr(config, "POLITE_DELAY_S", 0.0)
    monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
    yield tmp_path / "data"
    (config.DATA_DIR, config.RAW_DIR, config.STATE_DIR, config.STAGING_DIR,
     config.WAREHOUSE_PATH, config.MANIFEST_PATH) = old
