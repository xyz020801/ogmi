"""Geometry and optional per-pair preferences for the frameless Gemini bubble."""

from __future__ import annotations

import json
from pathlib import Path
import re

from PySide6.QtCore import QIODevice, QRect, QSaveFile, QSize, Qt


def _settings(bridge):
    """Only use an existing local pair directory. No global settings or mkdir."""
    pair = getattr(bridge, "pair", "")
    folder = getattr(bridge, "folder", None)
    home = getattr(bridge, "home", None)
    if not isinstance(folder, Path) or not isinstance(home, Path) or not home.is_absolute():
        return None
    if not isinstance(pair, str) or not re.fullmatch("[0-9a-f]{64}", pair):
        return None
    if folder != home / "pairs" / pair or not folder.is_dir() or folder.resolve(strict=True) != folder:
        return None
    path = folder / "bubble-size.json"
    if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
        return None
    return path


def preferred(bridge, work):
    try:
        path = _settings(bridge)
        if path and path.is_file() and path.stat().st_size <= 128:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                w, h = data.get("width"), data.get("height")
                if all(type(v) is int and 0 < v <= 32768 for v in (w, h)):
                    return QSize(w, h)
    except (OSError, RuntimeError, ValueError):
        pass
    return QSize(max(480, min(600, work.width() // 3)), max(670, min(830, work.height() * 4 // 5)))


def remember(bridge, size):
    try:
        path = _settings(bridge)
        if path:
            out = QSaveFile(str(path))
            data = json.dumps({"width": size.width(), "height": size.height()}).encode("utf-8")
            if out.open(QIODevice.WriteOnly) and out.write(data) == len(data):
                out.commit()
    except (OSError, RuntimeError, ValueError):
        pass  # Preference failure must not affect the running chat.


def edges(rect, point):
    """Hit-test the shadow margin, making all four corners easy to grab."""
    if not rect.contains(point):
        return Qt.Edge(0)
    result = Qt.Edge(0)
    if point.x() < 26:
        result |= Qt.LeftEdge
    elif point.x() > rect.right() - 26:
        result |= Qt.RightEdge
    if point.y() < 26:
        result |= Qt.TopEdge
    elif point.y() > rect.bottom() - 26:
        result |= Qt.BottomEdge
    return result


def cursor(edges):
    if edges in (Qt.LeftEdge, Qt.RightEdge):
        return Qt.SizeHorCursor
    if edges in (Qt.TopEdge, Qt.BottomEdge):
        return Qt.SizeVerCursor
    if edges in (Qt.TopEdge | Qt.LeftEdge, Qt.BottomEdge | Qt.RightEdge):
        return Qt.SizeFDiagCursor
    return Qt.SizeBDiagCursor if edges else Qt.ArrowCursor


def dragged(rect, edges, delta, minimum, work):
    """Constrain only dragged sides; the opposite sides remain anchored."""
    result = QRect(rect)
    if edges & Qt.LeftEdge:
        result.setLeft(max(work.left(), min(rect.left() + delta.x(), rect.right() - minimum.width() + 1)))
    if edges & Qt.RightEdge:
        result.setRight(min(work.right(), max(rect.right() + delta.x(), rect.left() + minimum.width() - 1)))
    if edges & Qt.TopEdge:
        result.setTop(max(work.top(), min(rect.top() + delta.y(), rect.bottom() - minimum.height() + 1)))
    if edges & Qt.BottomEdge:
        result.setBottom(
            min(work.bottom(), max(rect.bottom() + delta.y(), rect.top() + minimum.height() - 1))
        )
    return result
