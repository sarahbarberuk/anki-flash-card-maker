"""In CI a test that cannot run is a failure, not a skip (D43)."""

from __future__ import annotations

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

TESTS = Path(__file__).parent
# Runs pytest as if the package named first were not installed.
WITHOUT = """import sys; sys.modules[sys.argv[1]] = None
import pytest; sys.exit(pytest.main(sys.argv[2:]))"""


def _run(target: Path, *, ci: bool, without: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "CI"} | ({"CI": "true"} if ci else {})
    command = [sys.executable, "-c", WITHOUT, without, str(target), "-q", "-p", "no:cacheprovider"]
    return subprocess.run(command, env=env, cwd=TESTS.parent, capture_output=True, text=True)


def _in_ci_and_locally(
    file: str, without: str = "none"
) -> tuple[subprocess.CompletedProcess[str], subprocess.CompletedProcess[str]]:
    with ThreadPoolExecutor() as pool:
        ci = pool.submit(_run, TESTS / file, ci=True, without=without)
        local = pool.submit(_run, TESTS / file, ci=False, without=without)
        return ci.result(), local.result()


@pytest.mark.parametrize(
    ("package", "file"), [("anki", "test_reimport.py"), ("playwright", "test_card_browser.py")]
)
def test_missing_package_fails_in_ci(package: str, file: str) -> None:
    ci, local = _in_ci_and_locally(file, without=package)
    assert ci.returncode not in (0, pytest.ExitCode.NO_TESTS_COLLECTED), ci.stdout
    assert "could not run in CI" in ci.stdout
    assert "1 skipped" in local.stdout and "error" not in local.stdout


def test_missing_browser_fails_in_ci(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    pytest.importorskip("playwright", reason="run with: uv run --group integration pytest")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))  # empty: no Chromium
    ci, local = _in_ci_and_locally("test_card_browser.py")
    assert ci.returncode == pytest.ExitCode.TESTS_FAILED, ci.stdout
    assert "could not run in CI" in ci.stdout
    assert local.returncode == 0 and " skipped" in local.stdout
    assert "passed" not in local.stdout and "failed" not in local.stdout
