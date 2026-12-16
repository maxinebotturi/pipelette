"""The files of a release agree with each other."""

import re
from pathlib import Path

from pipelette import __version__

ROOT = Path(__file__).resolve().parent.parent


def test_compose_asks_for_the_image_of_this_major_version():
    compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    major = __version__.split(".")[0]

    named = re.findall(r"^x-image: &image (\S+)$", compose, flags=re.MULTILINE)
    assert named == [f"ghcr.io/maxinebotturi/pipelette:{major}"]

    # Every service takes that name, and none spells out another one.
    used = re.findall(r"^\s+image: (\S+)$", compose, flags=re.MULTILINE)
    assert used == ["*image"] * 3


def test_the_changelog_describes_this_version():
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"\n## {__version__}\n" in changelog
