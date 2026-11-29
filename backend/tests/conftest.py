import os
import tempfile
from pathlib import Path

import pytest

# Isolated data dir per test session; reuse downloaded HPO files if present.
_tmp = Path(tempfile.mkdtemp(prefix="genedoc-test-"))
os.environ["GENEDOC_DATA_DIR"] = str(_tmp)
_ref = Path(__file__).resolve().parents[2] / "data" / "reference"
if (_ref / "hp.json").exists():
    (_tmp / "reference").symlink_to(_ref)

HAS_HPO = (_ref / "hp.json").exists()
needs_hpo = pytest.mark.skipif(not HAS_HPO, reason="run scripts/fetch_reference_data.sh first")
