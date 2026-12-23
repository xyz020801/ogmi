"""A single local Windows host. Only a user action can attach a thread."""

import hashlib
import os
from pathlib import Path
from PySide6.QtCore import QTimer, QLockFile
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication
from .text import THREAD
from .window import Desk


def server_name(home):
    return (
        "ogmi-community-desk-"
        + hashlib.sha256(os.path.normcase(str(Path(home).resolve())).encode()).hexdigest()[:28]
    )


def run(home, quick=False, ready=None, focus="", *, tray_only=False):
    if focus and not THREAD.fullmatch(focus):
        raise ValueError("对话标识无效。")
    app = QApplication.instance() or QApplication([])
    app.setApplicationName("OGMi")
    app.setApplicationDisplayName("OGMi Community")
    home = Path(home).resolve()
    home.mkdir(exist_ok=True, parents=True)
    name = server_name(home)
    lock = QLockFile(str(home / "workbench.lock"))
    lock.setStaleLockTime(0)

    def notify(status):
        if ready and ready.parent.is_dir():
            ready.write_text(status, encoding="utf8")

    if not lock.tryLock(0):
        if tray_only and lock.error() == QLockFile.LockFailedError:
            notify("shown")
            return 0
        client = QLocalSocket()
        client.connectToServer(name)
        if not client.waitForConnected(1700):
            raise RuntimeError("工作台启动中，请稍后重试。")
        client.write((b"n" if quick else b"d") + focus.encode("ascii") + b"\n")
        client.flush()
        if not client.waitForReadyRead(3500) or client.readAll().data() != b"ok":
            raise RuntimeError("原工作台暂未响应，请稍后重试。")
        notify("shown")
        return 0
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.UserAccessOption)
    if not server.listen(name):
        raise RuntimeError("工作台无法建立本机通信。")
    desk = Desk(home, system=True)
    app.setWindowIcon(desk.windowIcon())

    def on_client():
        peer = server.nextPendingConnection()
        peer.setReadBufferSize(50)

        def act():
            if not peer.canReadLine():
                return
            packet = bytes(peer.readLine(48)).rstrip(b"\n")
            cmd, thread = packet[:1], packet[1:].decode("ascii", "replace")
            if cmd == b"d" and (not thread or THREAD.fullmatch(thread)):
                desk.route(cmd == b"n", thread)
                peer.write(b"ok")
                peer.flush()
            peer.disconnectFromServer()

        peer.disconnected.connect(peer.deleteLater)
        peer.readyRead.connect(act)
        QTimer.singleShot(4500, peer, peer.disconnectFromServer)
        act()

    server.newConnection.connect(on_client)

    def open_main():
        if not tray_only or not desk.tray:
            desk.route(quick, focus)
        notify("opened")

    QTimer.singleShot(0, open_main)
    try:
        return app.exec()
    finally:
        desk.shutdown()
        server.close()
        lock.unlock()
