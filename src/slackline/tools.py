"""Finds and runs the EDA tools. Everything the flow executes goes through run()."""

from __future__ import annotations

import contextlib
import functools
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path


class ToolError(RuntimeError):
    """A tool is missing or failed in a way that says nothing about the design."""


@dataclass(frozen=True)
class ToolResult:
    code: int
    output: str
    seconds: float
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.code == 0 and not self.timed_out


def suite_root() -> Path | None:
    """The OSS CAD Suite directory, if the tools are not simply on PATH."""
    root = os.environ.get("SLACKLINE_TOOLS")
    return Path(root) if root else None


@functools.lru_cache(maxsize=1)
def tool_env() -> dict[str, str]:
    env = dict(os.environ)
    root = suite_root()
    if root:
        env["PATH"] = os.pathsep.join([str(root / "bin"), str(root / "lib"), env.get("PATH", "")])
        env["YOSYSHQ_ROOT"] = str(root) + os.sep
        env["VERILATOR_ROOT"] = str(root / "share" / "verilator")
    return env


@functools.cache
def find(name: str) -> str:
    # On Windows the Verilator entry point is a Perl script, so its binary is called directly.
    names = ["verilator_bin", "verilator"] if name == "verilator" else [name]
    for candidate in names:
        path = shutil.which(candidate, path=tool_env().get("PATH"))
        if path:
            return path
    raise ToolError(f"{name} not found; install the OSS CAD Suite or set SLACKLINE_TOOLS")


def available(name: str) -> bool:
    try:
        find(name)
    except ToolError:
        return False
    return True


def run(cmd: list[str], cwd: Path, timeout: float = 120.0) -> ToolResult:
    """Runs one tool. A timeout is a result, not an exception, because proofs may legitimately run out of time."""
    started = time.perf_counter()
    # Parallel runs of Yosys on Windows can choose the same temporary folder for ABC, so every run keeps its files to itself.
    own_files = dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(cwd.resolve()))
    proc = subprocess.Popen(
        [find(cmd[0]), *cmd[1:]],
        cwd=cwd,
        env=tool_env() | own_files,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        start_new_session=os.name != "nt",
    )
    try:
        out, _ = proc.communicate(timeout=timeout)
        timed_out = False
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        out, _ = proc.communicate()
        timed_out = True
    text = out.decode("utf-8", errors="replace").replace("\r\n", "\n")
    return ToolResult(proc.returncode, text, time.perf_counter() - started, timed_out)


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    """sby starts solvers of its own, which would outlive it."""
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, check=False)
    else:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, 9)


@functools.cache
def version(name: str) -> str:
    """First line of the version banner. It is part of every cache key, so an upgrade never reuses old results."""
    flag = {"yosys": "-V", "iverilog": "-V", "sta": "-version"}.get(name, "--version")
    lines = run([name, flag], Path.cwd(), 30).output.strip().splitlines()
    return lines[0].strip() if lines else "unknown"
