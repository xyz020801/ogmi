"""Shared presentation preferences. No permissions or task state live here."""

import json
from pathlib import Path

from PySide6.QtCore import QIODevice, QSaveFile, QTimer


KEYS = (
    "bubble_pair",
    "bubble_code",
    "bubble_time",
    "bubble_mode",
    "bubble_desk",
    "bubble_import",
    "bubble_team",
    "team_copy",
)
FILE = "ui-layout.json"


def full():
    return dict.fromkeys(KEYS, True)


def simple():
    return dict.fromkeys(KEYS, False)


def _normalize(data):
    if not isinstance(data, dict):
        return simple()
    return {key: data.get(key) is True for key in KEYS}


def load(home):
    if not home:
        return simple()
    try:
        return _normalize(json.loads((Path(home) / FILE).read_text(encoding="utf8")))
    except (OSError, ValueError, RecursionError):
        return simple()


def save(home, values):
    data = json.dumps(_normalize(values), indent=2).encode()
    target = QSaveFile(str(Path(home) / FILE))
    if not target.open(QIODevice.WriteOnly) or target.write(data) != len(data) or not target.commit():
        raise OSError(target.errorString())


def follow(owner, home, apply):
    """Bubbles run in separate processes. Watch replacements without reopening a conversation."""
    if not home:
        apply(simple())
        return
    path = Path(home) / FILE
    previous = object()

    def refresh():
        nonlocal previous
        try:
            stat = path.stat()
            stamp = stat.st_mtime_ns, stat.st_size
        except OSError:
            stamp = None
        if stamp != previous:
            previous = stamp
            apply(load(home))

    refresh()
    timer = QTimer(owner)
    timer.timeout.connect(refresh)
    timer.start(650)
