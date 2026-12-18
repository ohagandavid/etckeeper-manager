import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_tree_filter_frontend_behavior() -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required for frontend tests"
    script = ROOT / "tests" / "js" / "tree_filter.test.js"
    completed = subprocess.run(
        [node, "--test", str(script)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, (
        f"Node tests failed:\n{completed.stdout}\n{completed.stderr}"
    )
