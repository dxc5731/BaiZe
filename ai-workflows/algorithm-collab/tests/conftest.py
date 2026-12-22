import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "ai-workflows" / "algorithm-collab"))


@pytest.fixture(scope="session")
def run():
    from health_kernel.scenarios.linche_14d import replay

    return replay()
