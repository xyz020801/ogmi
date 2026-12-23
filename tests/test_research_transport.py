import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/ogmi"))
import agy

SCRIPT = """
from pathlib import Path
import sys,json
config=json.loads(sys.argv[sys.argv.index('--settings')+1])
assert '--new-project' in sys.argv and '--conversation' not in sys.argv
assert not config['allowNonWorkspaceAccess']
assert 'command(*)' in config['permissions']['deny']
assert 'read_file(*)' not in config['permissions']['deny']
sys.stdin.buffer.readline()
def send(event,**data):
    data.update(conversation_id='new')
    print(json.dumps({'event':event,event:data}),flush=True)
send('init')
for i,rel in enumerate(['image.png','index.md','../image.png','fake.png']):
    info=dict(name='read_file',parameters={'Path':str(Path.cwd()/rel)})
    if i==1: info['output']='10 lines'
    if i==3 or (i==2 and not info.get('output')): info['error']='denied'
    send('step_update',step_index=i,state='DONE',step_type='tool',tool_name='read_file',tool_info=info)
send('result',status='SUCCESS',response='test')
"""


class Transport(unittest.TestCase):
    def test_partial_cli_init_excludes_private_conversation_even_on_failure(self):
        import sqlite3
        from bridge import Bridge

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            b = Bridge(
                root,
                "12345678-1234-1234-1234-123456789001",
                home=root / "state",
                command=[
                    sys.executable,
                    "-B",
                    "-I",
                    "-c",
                    "import json,sys;sys.stdin.buffer.readline();print(json.dumps(dict(event='init',init=dict(conversation_id='isolate-71'))))",
                ],
            )
            b.enter_private()
            with self.assertRaises(RuntimeError):
                b.ask("私密")
            self.assertTrue((b.home / "research-private.sqlite3").is_file())
            db = sqlite3.connect(b.home / "research-private.sqlite3")
            try:
                self.assertIn(("isolate-71",), db.execute("select cid from blocked").fetchall())
            finally:
                db.close()
            self.assertFalse(b.history())

    def test_only_successful_selected_image_tool_completions_and_text_reads(self):
        m = {"_started": time.monotonic()}
        seen, imgs, phases = [], [], []
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            names = ["index.md", "image.png", "fake.png"]
            for name in names:
                (root / name).write_bytes(b"test")
            agy.ask_agy(
                command=[sys.executable, "-I", "-B", "-c", SCRIPT],
                cwd=root,
                model=agy.DEFAULT_MODEL,
                conversation=None,
                cancel=None,
                on_delta=None,
                timeout=10,
                question="检查",
                metrics=m,
                evidence=names,
                on_read=seen.append,
                on_image=imgs.append,
                on_state=lambda: phases.append(m["dispatch_state"]),
            )
        self.assertEqual(seen, ["index.md"])
        self.assertEqual(imgs, ["image.png"])
        self.assertEqual(phases, ["sending", "waiting"])

    def test_unapproved_file_read_stops_transport(self):
        script = SCRIPT.replace("if i==1:", "if i==1 or i==2:")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            names = ["index.md", "image.png", "fake.png"]
            for name in names:
                (root / name).write_bytes(b"evidence")
            with self.assertRaisesRegex(RuntimeError, "范围"):
                agy.ask_agy(
                    command=[sys.executable, "-I", "-B", "-c", script],
                    cwd=root,
                    model=agy.DEFAULT_MODEL,
                    conversation=None,
                    cancel=None,
                    on_delta=None,
                    timeout=10,
                    question="check",
                    evidence=names,
                )
