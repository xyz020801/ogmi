"""One local progress listener per profile and Codex pair, independent of the old show-only pipe."""

from hashlib import sha256
import re

from PySide6.QtCore import QLockFile, QTimer, Qt
from PySide6.QtNetwork import QLocalServer, QLocalSocket


class ProgressWindow:
    def __init__(self, bridge, bubble):
        self.bridge = bridge
        self.bubble = bubble
        self.dialog = None
        key = sha256(str(bridge.db.resolve()).casefold().encode()).hexdigest()
        self.name = "ogmi-community-progress-" + key
        self.lock = QLockFile(str(bridge.folder / "progress.lock"))
        self.lock.setStaleLockTime(0)
        self.server = QLocalServer()
        self.server.setSocketOptions(QLocalServer.UserAccessOption)
        self.server.newConnection.connect(self._accept)
        if self.lock.tryLock(0) and not self.server.listen(self.name):
            self.lock.unlock()

    def close(self):
        self.server.close()
        if self.lock.isLocked():
            self.lock.unlock()

    def _show(self, run):
        if self.bubble is not None:
            return self.bubble.show_team(run)
        # A pre-upgrade bubble can still own window.lock. Keep its draft and show
        # just the new progress dialog in this process until the user closes it.
        from .team_view import TeamDialog

        if self.dialog is None:
            self.dialog = TeamDialog(None, self.bridge)
            self.dialog.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.dialog.follow_run(run)
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()
        if not self.dialog.isVisible():
            raise RuntimeError("协作进度未能显示。")
        return "shown"

    def _accept(self):
        peer = self.server.nextPendingConnection()
        peer.setReadBufferSize(34)

        def receive():
            if not peer.canReadLine():
                return
            line = bytes(peer.readLine(34))
            if re.fullmatch(rb"[0-9a-f]{32}\n", line):
                try:
                    status = self._show(line[:-1].decode("ascii"))
                except (RuntimeError, OSError, ValueError, ImportError):
                    status = "unavailable"
                peer.write(status.encode("ascii") + b":" + line)
                peer.flush()
            peer.disconnectFromServer()

        peer.disconnected.connect(peer.deleteLater)
        peer.readyRead.connect(receive)
        QTimer.singleShot(4500, peer, peer.disconnectFromServer)
        receive()

    def show(self, run):
        if not re.fullmatch(r"[0-9a-f]{32}", run):
            raise ValueError("协作标识无效。")
        if self.server.isListening():
            return self._show(run)
        client = QLocalSocket()
        client.connectToServer(self.name)
        if not client.waitForConnected(1600):
            raise RuntimeError("本窗协作进度尚未就绪。")
        # Neither question nor drafts go on the wire. The receiver checks its own team database.
        line = run.encode("ascii") + b"\n"
        client.write(line)
        client.flush()
        if client.canReadLine() or client.waitForReadyRead(4500):
            ack = bytes(client.readLine(64))
            for status in ("shown", "deferred"):
                if ack == status.encode("ascii") + b":" + line:
                    return status
        raise RuntimeError("未确认当前轮次的协作进度。")
