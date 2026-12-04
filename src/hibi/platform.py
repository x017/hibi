"""Runtime platform detection helpers (no heavy imports — safe everywhere)."""

from __future__ import annotations

import os


def is_android() -> bool:
    """True when running inside a python-for-android packaged app.

    p4a's PythonActivity exports ``ANDROID_APP_PATH`` (and historically
    ``ANDROID_PRIVATE``); none of these exist on desktop, so this stays
    False there.
    """
    return bool(
        os.environ.get("ANDROID_APP_PATH")
        or os.environ.get("ANDROID_PRIVATE")
        or os.environ.get("ANDROID_ENTRYPOINT")
    )
