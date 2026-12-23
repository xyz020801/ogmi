"""Windows user-level installs. No host profiles, package downloads, or real CLI calls."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PWSH = shutil.which("pwsh")
ID = "ogmi-public@ogmi-community"
VERSION = "3.8.0-beta.1"


def put(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


# The only commands available to child processes are the three stubs in the fixture.
PYTHON = r"""
if ($args -contains 'venv') {
    & $env:TEST_PYTHON @args --without-pip
    if ($LASTEXITCODE -ne 0) {exit $LASTEXITCODE}
    $stub = Join-Path $args[-1] 'Lib\site-packages\pip.py'
    @'
from pathlib import Path
import sys
assert sys.argv[1] == "install"
assert "--require-hashes" in sys.argv
lock = Path(sys.argv[sys.argv.index("-r") + 1])
assert lock.is_file() and lock.name == "requirements.lock"
'@ | Set-Content -LiteralPath $stub
    exit 0
}
& $env:TEST_PYTHON @args
if ($LASTEXITCODE -ne 0) {exit $LASTEXITCODE}
"""

CODEX = r"""
$ErrorActionPreference = 'Stop'
Add-Content -LiteralPath "$env:TEMP\calls" -Value ($args -join ' ')
$catalog = "$env:TEMP\catalog"
$plugin = "$env:TEMP\installed"
switch -Wildcard ($args -join ' ') {
  'plugin marketplace list*' {
    $entries = @()
    if (Test-Path $catalog) { $entries += @{name='ogmi-community';root=(Get-Content $catalog -Raw).Trim()} }
    @{marketplaces=$entries} | ConvertTo-Json -Depth 4 -Compress
  }
  'plugin marketplace add *' { Set-Content $catalog -Value $args[3]; '{}' }
  'plugin marketplace remove ogmi-community *' { Remove-Item -LiteralPath $catalog; '{}' }
  'plugin add ogmi-public@ogmi-community *' {
    if ($env:FAIL_INSTALL) {exit 3}
    Set-Content $plugin -Value 'ok'
    '{}'
  }
  'plugin list --marketplace ogmi-community *' {
    $entries = @()
    if (Test-Path $plugin) {
      $entries += @{pluginId='ogmi-public@ogmi-community';enabled=$true;version='3.8.0-beta.1'}
    }
    @{installed=$entries} | ConvertTo-Json -Depth 4 -Compress
  }
  'plugin remove ogmi-public@ogmi-community *' { Remove-Item -LiteralPath $plugin; '{}' }
  default {throw 'Unexpected test command'}
}
exit 0
"""


@unittest.skipUnless(os.name == "nt" and PWSH, "PowerShell 7 on Windows required")
class InstallWindows(unittest.TestCase):
    def setUp(self):
        qa = ROOT.parent / "qa" / "install"
        qa.mkdir(parents=True, exist_ok=True)
        job = tempfile.TemporaryDirectory(dir=qa, prefix="安装 测试 ")
        self.addCleanup(job.cleanup)
        self.home = Path(job.name)
        self.source = self.home / "源码 版本"
        self.state = self.home / ".ogmi-community"
        self.target = self.home / "Local" / "OGMi Community"
        self.bin = self.home / "tools"
        self.log = self.home / "calls"
        for key in ("Local", "Roaming", "codex"):
            (self.home / key).mkdir()
        self.env = {k: os.environ[k] for k in ("WINDIR", "SYSTEMROOT", "PATHEXT", "COMSPEC")}
        self.env.update(
            USERPROFILE=job.name,
            HOME=job.name,
            TEMP=job.name,
            TMP=job.name,
            LOCALAPPDATA=str(self.home / "Local"),
            APPDATA=str(self.home / "Roaming"),
            CODEX_HOME=str(self.home / "codex"),
            PATH=str(self.bin),
            TEST_PYTHON=sys.executable,
            PIP_NO_INDEX="1",
            PIP_CONFIG_FILE=os.devnull,
            USERNAME="synthetic-identity",
            PRIVATE_DATA="synthetic-credential",
        )
        put(self.bin / "python.ps1", PYTHON)
        put(self.bin / "codex.ps1", CODEX)
        put(self.bin / "agy.ps1", "throw 'AGY must not be run'")
        self.source.mkdir()
        for script in ("install.ps1", "doctor.ps1", "start.ps1", "uninstall.ps1"):
            self.assertTrue((ROOT / script).is_file(), f"Missing release command {script}")
            shutil.copy2(ROOT / script, self.source)
        if (ROOT / "packaging").is_dir():
            shutil.copytree(ROOT / "packaging", self.source / "packaging")
        put(
            self.source / "plugins/ogmi/.codex-plugin/plugin.json",
            json.dumps({"name": "ogmi-public", "version": VERSION}),
        )
        put(
            self.source / ".agents/plugins/marketplace.json",
            json.dumps({"name": "ogmi-community", "plugins": [{"name": "ogmi-public"}]}),
        )
        put(self.source / "plugins/ogmi/ogmi.py", "raise SystemExit('do not launch')")
        put(self.source / "plugins/ogmi/art/icon.svg", "<svg/>")
        put(self.source / "plugins/ogmi/__pycache__/cache.pyc", "ignored")
        put(self.source / ".env", "ignored")
        put(self.source / "requirements.txt", "# offline fixture")
        put(self.source / "requirements.lock", "# offline fixture")

    def run_script(self, script, *flags, ok=True, root=None):
        result = subprocess.run(
            [PWSH, "-NoProfile", "-NonInteractive", "-File", str((root or self.source) / script), *flags],
            cwd=self.home,
            env=self.env,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        text = result.stdout + result.stderr
        self.assertEqual(result.returncode == 0, ok, text)
        return text

    def test_desktop_uses_isolated_venv_and_does_not_touch_clients(self):
        self.run_script("install.ps1", "-DesktopOnly")
        self.assertFalse(self.log.exists())
        self.assertFalse((self.home / ".gemini").exists())
        self.assertFalse(list((self.home / "codex").iterdir()))
        self.assertTrue((self.target / ".venv/Scripts/pythonw.exe").is_file())
        self.assertTrue((self.target / "plugins/ogmi/art/icon.svg").is_file())
        self.assertFalse((self.target / ".env").exists())
        self.assertFalse((self.target / "plugins/ogmi/__pycache__").exists())
        marker = self.state / "bubble-venv.txt"
        self.assertEqual(Path(marker.read_text(encoding="utf-8-sig").strip()), self.target / ".venv")
        put(self.state / "history.sqlite", "keep")
        put(self.target / "plugins/ogmi/ogmi.py", "modified")
        put(self.target / "notes.txt", "mine")
        self.run_script("uninstall.ps1", root=self.target)
        self.assertFalse(marker.exists())
        self.assertFalse((self.target / ".venv/Scripts/python.exe").exists())
        self.assertEqual((self.state / "history.sqlite").read_text(), "keep")
        self.assertEqual((self.target / "notes.txt").read_text(), "mine")
        self.assertEqual((self.target / "plugins/ogmi/ogmi.py").read_text(), "modified")
        self.assertFalse(self.log.exists())

    def test_plugin_round_trip_upgrade_from_a_new_path_and_dry_run(self):
        self.run_script("install.ps1", "-WhatIf")
        self.assertFalse(self.target.exists())
        self.assertFalse(self.log.exists())
        self.run_script("install.ps1")
        self.assertIn(f"plugin add {ID}", self.log.read_text())
        self.assertEqual((self.home / "catalog").read_text().strip(), str(self.target))
        self.assertTrue((self.target / ".agents/plugins/marketplace.json").is_file())
        self.assertTrue((self.target / "plugins/ogmi/.codex-plugin/plugin.json").is_file())
        self.assertFalse((self.home / ".gemini").exists())
        self.source = self.source.rename(self.home / "新版 目录")
        put(self.source / "plugins/ogmi/ogmi.py", "# revised")
        self.run_script("install.ps1")
        self.assertEqual((self.target / "plugins/ogmi/ogmi.py").read_text(), "# revised")
        self.run_script("uninstall.ps1", "-WhatIf")
        self.assertTrue((self.home / "installed").exists())
        self.run_script("uninstall.ps1")
        self.assertIn(f"plugin remove {ID}", self.log.read_text())
        self.assertFalse((self.home / "installed").exists())
        self.assertFalse((self.home / "catalog").exists())
        self.assertFalse(self.target.exists())

    def test_foreign_marketplace_and_foreign_directory_are_protected(self):
        put(self.home / "catalog", "another-directory")
        self.run_script("install.ps1", ok=False)
        self.assertNotIn("plugin add ", self.log.read_text())
        self.assertFalse(self.target.exists())
        put(self.target / "notes", "reserve")
        self.run_script("install.ps1", "-DesktopOnly", ok=False)
        self.assertEqual((self.target / "notes").read_text(), "reserve")
        self.assertFalse((self.target / ".venv").exists())

    def test_interrupted_plugin_install_remains_uninstallable(self):
        self.env["FAIL_INSTALL"] = "1"
        self.run_script("install.ps1", ok=False)
        self.assertIn(f"plugin add {ID}", self.log.read_text())
        self.run_script("uninstall.ps1")
        self.assertFalse((self.home / "catalog").exists())
        self.assertFalse(self.target.exists())

    def test_doctor_reports_presence_without_reading_or_invoking_accounts(self):
        result = self.run_script("doctor.ps1")
        for value in ("synthetic-credential", "synthetic-identity", str(self.home)):
            self.assertNotIn(value, result)
        self.assertFalse(self.log.exists())
        self.assertFalse(self.state.exists())
        self.assertFalse(self.target.exists())
