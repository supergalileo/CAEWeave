"""Derive the PEP 440 version from the current release in CHANGELOG.md."""
import re
from pathlib import Path
from setuptools import setup

changelog = Path(__file__).with_name("CHANGELOG.md").read_text(encoding="utf-8")
match = re.search(r"^\*\*当前版本：(\d{4})-(\d{2})-(\d{2})\*\*", changelog, re.M)
if not match:
    raise RuntimeError("CHANGELOG.md has no current version")
setup(version=".".join(str(int(part)) for part in match.groups()))
