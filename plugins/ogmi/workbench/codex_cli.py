"""Resolve the CLI from the calling environment or the user's registered Windows package."""

import os
from pathlib import Path
import shutil
import subprocess


def _desktop_cli():
    system = Path(os.environ.get("SystemRoot", ""))
    if not system.is_absolute():
        return None
    shell = system / "System32/WindowsPowerShell/v1.0/powershell.exe"
    # Explorer does not inherit the private PATH supplied by a Codex terminal.
    query = (
        "[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); "
        "Get-AppxPackage -Name OpenAI.Codex -ErrorAction Stop | "
        "Where-Object { $_.PackageFamilyName -eq 'OpenAI.Codex_2p2nqsd0c76g0' } | "
        "Select-Object -ExpandProperty InstallLocation"
    )
    try:
        result = subprocess.run(
            [str(shell), "-NoProfile", "-NonInteractive", "-Command", query],
            cwd=system,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=4,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        roots = result.stdout.decode("utf-8-sig").strip().splitlines()
        if result.returncode or len(roots) != 1 or not Path(roots[0]).is_absolute():
            return None
        cli = Path(roots[0]) / "app/resources/codex.exe"
        if cli.is_file() and cli.resolve(strict=True) == cli and cli.parent != Path.cwd().resolve():
            return str(cli)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        pass
    return None


def executable():
    app = shutil.which("codex.exe" if os.name == "nt" else "codex")
    if app and Path(app).is_absolute() and Path(app).resolve().parent != Path.cwd().resolve():
        return app
    if os.name == "nt":
        bundled = _desktop_cli()
        if bundled:
            return bundled
    raise RuntimeError("找不到可用的 Codex CLI。请检查 Codex 桌面安装或 CLI 路径，未提交。")
