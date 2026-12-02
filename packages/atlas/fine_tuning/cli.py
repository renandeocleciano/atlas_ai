from __future__ import annotations

import argparse
from typing import Any


def register(sub: Any) -> None:
    """Subcommands are added in a later phase."""
    _ = argparse
