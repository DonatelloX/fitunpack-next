from pathlib import Path
import subprocess
import sys


GATE = Path(__file__).resolve().parents[1] / "tools/check-content.py"


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def test_public_gate_checks_staged_blobs_and_intermediate_commits(tmp_path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.name", "Fixture")
    git(tmp_path, "config", "user.email", "fixture@example.com")
    git(tmp_path, "commit", "-qm", "base", "--allow-empty")
    base = git(tmp_path, "rev-parse", "HEAD")

    source = tmp_path / "source with spaces.py"
    source.write_text("# " + "ghp_" + "X" * 36 + "\n")
    git(tmp_path, "add", source.name)
    source.write_text("# clean working tree version\n")
    staged = subprocess.run(
        [sys.executable, GATE, "--staged"], cwd=tmp_path, capture_output=True, text=True, check=False,
    )
    assert staged.returncode == 1
    assert "source with spaces.py" in staged.stderr
    assert "X" * 36 not in staged.stderr

    git(tmp_path, "commit", "-qm", "intermediate")
    git(tmp_path, "add", source.name)
    git(tmp_path, "commit", "-qm", "clean tip")
    tip = git(tmp_path, "rev-parse", "HEAD")
    check = subprocess.run(
        [sys.executable, GATE, "--push", "origin"], cwd=tmp_path,
        input=f"refs/heads/main {tip} refs/heads/main {base}\n",
        capture_output=True, text=True, check=False,
    )
    assert check.returncode == 1
    assert not check.stdout
    assert "possible credential" in check.stderr
