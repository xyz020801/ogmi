"""Probe the real offscreen Qt collaboration window from two isolated team launches."""

import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/ogmi"


# Each child runs in its own isolated profile. The observer never opens a dialog.
WINDOW = r"""
import json, os, sys, traceback
from pathlib import Path

root = Path(__file__).resolve().parents[1]
assert Path.home().resolve() == root and os.environ['QT_QPA_PLATFORM'] == 'offscreen'
sys.path.insert(0, os.environ['TEST_OGMI_PLUGIN'])
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from workbench.team_view import TeamDialog
import ogmi

assert ogmi.HOME == root / '.ogmi-community'
app = QApplication([])
assert app.platformName() == 'offscreen'
legacy = 'TEST_OGMI_LEGACY' in os.environ
seen = set()

def forbid(event, args):
    if event in ('subprocess.Popen', 'socket.connect'):
        (root / 'unexpected').touch()
        raise AssertionError('A progress dialog must not launch a model')
sys.addaudithook(forbid)

def observe():
    try:
        if (root / 'done').exists():
            app.quit()
            return
        dialogs = [d for d in app.topLevelWidgets() if isinstance(d, TeamDialog) and d.isVisible()]
        assert len(dialogs) <= 1, 'Duplicate collaboration windows'
        for d in dialogs:
            if not d.shown or not d.main.isVisible():
                continue
            key = d.history.currentData()
            if not key or key in seen:
                continue
            seen.add(key)
            w = d.parentWidget()
            if legacy:
                from bubble import Bubble
                assert w is None and not any(isinstance(x, Bubble) for x in app.topLevelWidgets())
            report = dict(pid=os.getpid(), bubble=id(w) if w else None, run=d.shown['run'],
                          thread=d.team.thread if legacy else w.bridge.thread,
                          window=d.windowTitle(), stage=d.chip.text(), text=d.main.toPlainText(),
                          visible=d.chip.isVisible() and (legacy or not w.collapsed) and not d.isModal(),
                          draft='' if legacy else w.editor.toPlainText())
            if len(seen) == 1:
                if not legacy:
                    w.editor.setPlainText('这条草稿还没有发出')
                # A passive history refresh must not satisfy the second wake.
                d.tabs.setCurrentIndex(1)
                assert not d.main.isVisible()
            tmp = root / ('observing-' + key)
            tmp.write_text(json.dumps(report), encoding='utf8')
            tmp.replace(root / ('seen-' + key))
    except BaseException:
        (root / 'probe-error').write_text(traceback.format_exc(), encoding='utf8')
        app.exit(16)

timer = QTimer()
timer.timeout.connect(observe)
timer.start(50)
QTimer.singleShot(19000, lambda: app.exit(17))
sys.exit(ogmi.main(command=['unused']))
"""


SENDER = r"""
import contextlib, io, json, os, subprocess, sys, time
from pathlib import Path
from unittest.mock import patch

root = Path.cwd().resolve()
assert Path.home().resolve() == root and Path(os.environ['CODEX_HOME']) == root / '.codex'
def offline(event, args):
    if event == 'socket.connect':
        (root / 'unexpected').touch()
        raise AssertionError('A local team launch must not access the network')
sys.addaudithook(offline)
sys.path.insert(0, os.environ['TEST_OGMI_PLUGIN'])
from workbench.store import Store
import ogmi

assert ogmi.HOME == root / '.ogmi-community'
ogmi.HERE = root / 'launcher'
project = root / 'project'
tid = os.environ['CODEX_THREAD_ID']
store = Store(ogmi.HOME)
pid = store.add_project(project, '隔离测试')
store.write("INSERT INTO project_links(project,external,folder,position,roots) VALUES(?,?,?,0,'[]')",
            (pid, 'test-project', str(project)))
store.write("INSERT INTO sessions(ref,external,project,folder,title,present,warning,provider,cursor) "
            "VALUES(?,?,?,?,?,1,'','codex','{}')",
            ('codex:' + tid, tid, pid, str(project), '本窗协作'))

legacy = 'TEST_OGMI_LEGACY' in os.environ
if legacy:
    # The old process owns the bubble lock and a show-only pipe, but no progress listener.
    from PySide6.QtCore import QCoreApplication, QLockFile
    from PySide6.QtNetwork import QLocalServer
    app = QCoreApplication([])
    owner = ogmi.Bridge(project, tid, home=ogmi.HOME, command=['unused'])
    lock = QLockFile(str(owner.folder / 'window.lock'))
    lock.setStaleLockTime(0)
    assert lock.tryLock(0)
    old_pipe = QLocalServer()
    old_pipe.setSocketOptions(QLocalServer.UserAccessOption)
    assert old_pipe.listen('ogmi-community-' + owner.pair)

children = []
spawn = subprocess.Popen
def track(command, **kw):
    assert Path(command[0]).name.lower() == 'pythonw.exe'
    assert str(ogmi.HERE / 'ogmi.py') in command and 'window' in command
    child = spawn(command, **kw)
    children.append(child)
    return child

def call(action, text='', run=None):
    args = ['team', action] + (['--run', run] if run else [])
    output = io.StringIO()
    with patch.object(sys, 'stdin', io.StringIO(text)), contextlib.redirect_stdout(output):
        assert ogmi.main(args, workspace=project, command=['unused']) == 0
    return json.loads(output.getvalue())

def wait(key):
    proof = root / ('seen-' + key)
    error = root / 'probe-error'
    until = time.monotonic() + 6
    while not proof.exists() and time.monotonic() < until:
        assert not error.exists(), error.read_text(encoding='utf8')
        time.sleep(.04)
    assert proof.exists(), 'No visible TeamDialog for ' + key
    return json.loads(proof.read_text(encoding='utf8'))

try:
    with patch.object(subprocess, 'Popen', side_effect=track), \
         patch('workbench.team.ask_agy', side_effect=AssertionError('unexpected Gemini call')) as model:
        reports = []
        first = 'shown' if legacy else 'opened'
        for i, (brief, expected) in enumerate([('如何验证本机展示', first), ('第二场的新题面', 'shown')]):
            result = call('start', brief)
            assert result.get('progress_window') == expected, result
            key = result['run']
            report = wait(key)
            reports.append(report)
            assert report['run'] == key and report['thread'] == tid, report
            assert report['visible'] and '协作进度' in report['window'], report
            assert '共同题面' in report['text'] and brief in report['text'], report
            assert report['stage'] == '分别起草', report
            if not i:
                stopped = call('stop', run=key)
                assert 'progress_window' not in stopped
                assert len(children) == 1
        assert reports[0]['pid'] == reports[1]['pid']
        assert reports[0]['bubble'] == reports[1]['bubble']
        assert reports[0]['run'] != reports[1]['run']
        if legacy:
            assert reports[0]['bubble'] is None
        else:
            assert reports[1]['draft'] == '这条草稿还没有发出'
        assert len(children) == 2
        model.assert_not_called()
finally:
    (root / 'done').touch()
    for child in children:
        try:
            code = child.wait(timeout=4)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=3)
            raise
        assert code == 0, code
    if legacy:
        app.processEvents()
        assert lock.isLocked() and (owner.folder / 'window.lock').is_file()
        assert old_pipe.isListening() and not old_pipe.hasPendingConnections()
        assert not old_pipe.waitForNewConnection(80)[0], 'Legacy bubble received a show request'
        old_pipe.close()
        lock.unlock()
assert not (root / 'unexpected').exists()
"""


@unittest.skipUnless(sys.platform == "win32", "Windows Pythonw entry point")
class TeamPopup(unittest.TestCase):
    def test_team_start_opens_then_reuses_pair_and_preserves_draft(self):
        self._launch(legacy=False)

    def test_legacy_bubble_stays_untouched_and_only_standalone_progress_opens(self):
        self._launch(legacy=True)

    def _launch(self, *, legacy):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for folder in (
                "project",
                "launcher",
                ".ogmi-community",
                ".codex",
                "Local",
                "Roaming",
            ):
                (root / folder).mkdir()
            (root / "launcher/ogmi.py").write_text(WINDOW, encoding="utf8")
            (root / ".ogmi-community/bubble-venv.txt").write_text(sys.prefix, encoding="utf8")
            env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "PATH") if k in os.environ}
            env.update(
                TEMP=str(root),
                TMP=str(root),
                HOME=str(root),
                USERPROFILE=str(root),
                LOCALAPPDATA=str(root / "Local"),
                APPDATA=str(root / "Roaming"),
                CODEX_HOME=str(root / ".codex"),
                CODEX_THREAD_ID=str(uuid.uuid4()),
                TEST_OGMI_PLUGIN=str(PLUGIN),
                QT_QPA_PLATFORM="offscreen",
            )
            if legacy:
                env["TEST_OGMI_LEGACY"] = "1"
            result = subprocess.run(
                [sys.executable, "-B", "-I", "-X", "utf8", "-c", SENDER],
                cwd=root,
                env=env,
                check=False,
                capture_output=True,
                encoding="utf8",
                timeout=40,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
