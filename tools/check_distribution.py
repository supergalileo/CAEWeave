"""Validate a built wheel against the tracked runtime assets and date version."""
from pathlib import Path
import re
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def main(path):
    with zipfile.ZipFile(path) as wheel:
        names = set(wheel.namelist())
        for skill in (ROOT / "skills").glob("*/SKILL.md"):
            for file in skill.parent.rglob("*"):
                if file.is_file() and "__pycache__" not in file.parts and file.suffix not in {".pyc", ".pyo"}:
                    expected = "caeweave_assets/" + file.relative_to(ROOT).as_posix()
                    assert expected in names, expected
        for name in ("ansa_mcp_server.py", "ansa_doctor.py",
                     "caeweave_assets/tools/sync_skills.py",
                     "caeweave_assets/tools/ansa_api_index.json"):
            assert name in names, name
        meta = next(name for name in names if name.endswith(".dist-info/METADATA"))
        metadata = wheel.read(meta).decode()
        date = re.search(r"当前版本：(\d{4})-(\d{2})-(\d{2})",
                         (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))
        assert date is not None
        version = ".".join(str(int(group)) for group in date.groups())
        assert f"Version: {version}\n" in metadata
        assert "Requires-Dist: mcp<3,>=1.2.0" in metadata
    print("wheel files, API index, version and runtime requirements verified")


if __name__ == "__main__":
    main(sys.argv[1])
