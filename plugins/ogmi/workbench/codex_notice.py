"""Live handoff from a single Codex sender to its own bubble, never a second model request."""

from datetime import datetime
from hashlib import sha256
import json
import secrets
import threading
import time

from PySide6.QtCore import QSharedMemory


def _channel(bridge):
    # Also separate local test profiles that share the same project and thread.
    name = sha256(str(bridge.db.resolve()).casefold().encode()).hexdigest()
    return QSharedMemory("ogmi-community-codex-" + name)


class Notice:
    """Only the sender owns the shared memory. No history, file contents or prompts on disk."""

    def __init__(self, bridge, question, show):
        self.bridge = bridge
        self.question = question
        self.show = show
        self.outcome = {}
        self.memory = _channel(bridge)
        self.progress = None
        self._lock = threading.Lock()
        self._timer = None
        self._next_activity = 0.0

    def start(self, topic):
        # Called after the pair, topic and send budget have been validated under the writer lock.
        bridge = self.bridge
        bridge.metrics["dispatch_id"] = secrets.token_hex(16)
        self.message = dict(
            id=bridge.metrics["dispatch_id"],
            topic=topic,
            time=datetime.now().astimezone().isoformat(timespec="seconds"),
            question=self.question,
            mode=bridge.mode,
            model=bridge.model,
        )
        if self.memory.create(len(json.dumps(self.message).encode()) + 8192):
            self.update()
        else:
            self.outcome["warning"] = "气泡无法同步等待进度，回复完成后可查看。"
        try:
            self.outcome["bubble"] = self.show()["window"]
        except (RuntimeError, OSError, ImportError):
            self.outcome.update(bubble="unavailable", warning="未能弹出气泡，请在原窗口查看本轮记录。")

    def update(self):
        with self._lock:
            self._publish()

    def _flush(self):
        with self._lock:
            self._timer = None
            self._publish()

    def _publish(self):
        metrics = self.bridge.metrics.copy()
        # File lists can exceed this transient shared-memory channel. Only transfer counts.
        # The completed receipt is available in the originating topic's own database.
        if report := metrics.pop("evidence", None):
            metrics["live_evidence"] = {
                name: len(report.get(name, ())) for name in ("provided", "read", "image_done", "missing")
            }
        receipt = tuple(
            metrics.get(k) for k in ("read_parts", "end_parts", "dispatch_state", "stage", "live_evidence")
        )
        state = receipt, metrics.get("_activity")
        if self.progress == state or "_started" not in metrics or not self.memory.isAttached():
            return
        # Read receipts bypass throttling. Always flush the last tool in a burst,
        # even if the CLI goes silent immediately afterwards.
        now = time.monotonic()
        if self.progress and self.progress[0] == receipt and now < self._next_activity:
            if self._timer is None:
                self._timer = threading.Timer(self._next_activity - now, self._flush)
                self._timer.daemon = True
                self._timer.start()
            return
        raw = json.dumps(dict(self.message, metrics=metrics), ensure_ascii=False).encode("utf8")
        if len(raw) + 4 <= self.memory.size() and self.memory.lock():
            try:
                self.memory.data()[: 4 + len(raw)] = len(raw).to_bytes(4, "little") + raw
                self.progress = state
                if state[1]:
                    self._next_activity = now + 0.25
            finally:
                self.memory.unlock()

    def close(self):
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            if self.memory.isAttached():
                self.memory.detach()
            self.progress = None


def _read(bridge):
    memory = _channel(bridge)
    if not memory.attach(QSharedMemory.ReadOnly):
        return None
    try:
        if not memory.lock():
            return None
        try:
            data = memory.constData()
            length = int.from_bytes(data[:4], "little")
            raw = bytes(data[4 : 4 + length])
            del data
        finally:
            memory.unlock()
    finally:
        memory.detach()
    if raw:
        try:
            return json.loads(raw)
        except ValueError:
            pass
    return None


def pending(bridge):
    """Report a lost sender briefly. A committed partial answer already has its own display."""
    live = _read(bridge)
    seen = getattr(bridge, "_last_notice", None)
    if not live and not seen:
        return None
    with bridge._connect() as db:
        topic = bridge._topic(db)
        if live and live["topic"] == topic:
            bridge._last_notice = live
            return live
        if not seen or seen["topic"] != topic:
            bridge._last_notice = None
            return None
        last = db.execute(
            "SELECT metrics FROM turn_metrics JOIN turns ON turn_id=turns.id "
            "WHERE topic=? ORDER BY turn_id DESC LIMIT 1",
            (topic,),
        ).fetchone()
        partial = db.execute(
            "SELECT metrics FROM unfinished WHERE topic=? ORDER BY id DESC LIMIT 1", (topic,)
        ).fetchone()
    if any(row and json.loads(row[0]).get("dispatch_id") == seen["id"] for row in (last, partial)):
        bridge._last_notice = None
        return None
    if "error" not in seen:
        metrics = {k: v for k, v in seen["metrics"].items() if k != "_activity"}
        launched = bool(metrics.get("dispatch_state") or metrics.get("init") is not None)
        metrics["dispatch_state"] = "failed" if launched else "unconfirmed"
        seen = dict(
            seen,
            metrics=metrics,
            error=("请求失败或中断" if launched else "未确认发起")
            + "，未收到完整回复。请查看本窗 Codex 的错误提示，未自动重发。",
            until=time.monotonic() + 15,
        )
        bridge._last_notice = seen
    if time.monotonic() < seen["until"]:
        return seen
    bridge._last_notice = None
    return None
