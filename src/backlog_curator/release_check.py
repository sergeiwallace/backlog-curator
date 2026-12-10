"""Check public source and the reviewed example bundle."""

import hashlib
import re
from os import walk
from pathlib import Path

_REVIEWED_EXAMPLES = {
    "README.md": "0723976bbb9cd7b8390d84def3bbbbfef93059180e0deea6712a0a9c6b29b4a4",
    "CHANGELOG.md": "cdf2ebb984e809e1ec13dc59b48f1e824421f73e952ad499cc7b7fa589d63031",
    "config/curator.example.toml": "86f338ae718970885915ff2f82c82bac7e0a7978110179dd11de00bd57555a9b",
    "tests/fixtures/task.example.toml": "35aabab510d33c9b0f5c0771b65075c74ebde9af44a4aeff66f3b65e20efb042",
}
_SKIP = {
    ".git",
    ".venv",
    ".ruff_cache",
    ".pytest_cache",
    ".agents",
    ".aws",
    ".claude",
    ".codex",
    "dist",
    "__pycache__",
}
_PRIVATE = re.compile(
    rb"\b(?:AI[H]|S[W])-[a-z0-9]+\b"
    rb"|(?:/hom[e]/|/User[s]/|[A-Z]:\\User[s]\\)[^\s/\"']+"
    rb"|\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b"
    rb"|\b[\w.-]+\.(?:internal|corp|local)\b",
    re.IGNORECASE,
)


def check_source(root: Path) -> tuple[str, ...]:
    problems = []
    reviewed = set()
    for directory, subdirs, names in walk(root):
        directory = Path(directory)
        subdirs[:] = sorted(name for name in subdirs if name not in _SKIP)
        for name in sorted(
            [*names, *(name for name in subdirs if (directory / name).is_symlink())]
        ):
            path = directory / name
            relative = path.relative_to(root).as_posix()
            if path.is_symlink() or _PRIVATE.search(relative.encode()):
                problems.append("unsafe source path")
                continue
            data = path.read_bytes()
            if relative in _REVIEWED_EXAMPLES:
                reviewed.add(relative)
                if hashlib.sha256(data).hexdigest() != _REVIEWED_EXAMPLES[relative]:
                    problems.append(f"unreviewed example content in {relative}")
                    continue
            elif (
                "example" in name.lower()
                or "examples" in path.relative_to(root).parts[:-1]
                or "fixtures" in path.relative_to(root).parts[:-1]
                or relative.startswith("config/")
                or path.suffix == ".md"
            ):
                problems.append(f"unreviewed example file {relative}")
                continue
            if _PRIVATE.search(data):
                problems.append("private identifier in source")
    problems.extend(
        f"missing reviewed example {name}"
        for name in sorted(_REVIEWED_EXAMPLES.keys() - reviewed)
    )
    return tuple(problems)
