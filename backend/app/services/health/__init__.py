"""Wearable services share the same package location as the WF1 bridge."""

import sys

from app.workflows.algorithm_path import algorithm_root

root = str(algorithm_root(__file__))
if root not in sys.path:
    sys.path.insert(0, root)
