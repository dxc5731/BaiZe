import os
from pathlib import Path


def algorithm_root(origin: str) -> Path:
    """Accept the repository, ai-workflows or algorithm-collab as an override."""
    override = os.getenv("BAIZE_ALGO_ROOT")
    if override:
        path = Path(override).expanduser().resolve()
        if path.name == "algorithm-collab" or (path / "kernel_a").is_dir():
            return path
        if (path / "ai-workflows").is_dir():
            path = path / "ai-workflows"
        return path / "algorithm-collab"
    ancestors = Path(origin).resolve().parents
    candidates = [parent / "ai-workflows" for parent in ancestors]
    for path in candidates:
        if (path / "algorithm-collab").is_dir():
            return path / "algorithm-collab"
    return next((path for path in candidates if path.is_dir()), candidates[0]) / "algorithm-collab"


def workflows_root(origin: str) -> Path:
    return algorithm_root(origin).parent
