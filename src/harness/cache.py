"""Where the harness keeps downloads (external benchmark datasets)."""

import os
from pathlib import Path

CACHE_ENV = "T5_HARNESS_CACHE"


def cache_root() -> Path:
    """Directory for downloaded data.

    Returns:
        `$T5_HARNESS_CACHE` if set, else `~/.cache/t5-harness`. The scenario repository's
        generator reads the same variable, so both tools share one cache.
    """
    env = os.environ.get(CACHE_ENV)
    return Path(env) if env else Path.home() / ".cache" / "t5-harness"
