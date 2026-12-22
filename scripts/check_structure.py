"""Keep files small, lines short, and the docs in step with the files. CI runs this.

Run from the repository root: python scripts/check_structure.py
Limits (see CLAUDE.md): lines at most 120 characters; app files at most 300 lines, tests at most 400.
Split a file that grows past its limit (by responsibility), rather than raising the limit.
Also: every app file is named in docs/architecture/codemap.md, and links between the docs lead to a file.
"""

import re
import subprocess
import sys
from pathlib import Path

MAX_LINE = 120
MAX_LINES = {"test": 400, "app": 300}
CODE = (".py", ".ts", ".tsx", ".mjs", ".css")
CODEMAP = Path("docs/architecture/codemap.md")
LINK = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")


def tracked(*folders: str) -> list[str]:
    """Files git knows, plus new ones that are not ignored; not the ones deleted on disk."""
    cmd = ["git", "ls-files", "--cached", "--others", "--exclude-standard", *folders]
    out = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
    return sorted(f for f in set(out.splitlines()) if Path(f).exists())


def is_test(path: str) -> bool:
    return "/tests/" in path or "/e2e/" in path


def size_problems(path: str) -> list[str]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    kind = "test" if is_test(path) else "app"
    found = []
    if len(lines) > MAX_LINES[kind]:
        found.append(f"{path}: {len(lines)} lines (max {MAX_LINES[kind]} for {kind} files): split it")
    for number, line in enumerate(lines, start=1):
        if len(line) > MAX_LINE:
            found.append(f"{path}:{number}: {len(line)} characters (max {MAX_LINE})")
    return found


def codemap_problems(paths: list[str]) -> list[str]:
    """The codemap gives each file as its path below the heading's folder, for example `jobs/queue.py`."""
    named = set(re.findall(r"^\| `([^`]+)`", CODEMAP.read_text(encoding="utf-8"), re.MULTILINE))
    roots = ("apps/api/litebricks/", "apps/web/src/")
    files = {p.removeprefix(r) for p in paths for r in roots if p.startswith(r) and not p.endswith("__init__.py")}
    return [f"{CODEMAP}: add {f}" for f in sorted(files - named)] + [
        f"{CODEMAP}: {f} does not exist" for f in sorted(named - files) if f.endswith(CODE) and not Path(f).exists()
    ]


def link_problems() -> list[str]:
    found = []
    for doc in tracked("*.md"):
        for target in LINK.findall(Path(doc).read_text(encoding="utf-8")):
            if "://" not in target and not target.startswith("mailto:") and not (Path(doc).parent / target).exists():
                found.append(f"{doc}: the link {target} leads nowhere")
    return found


def main() -> int:
    # notebooks (*.nb.py) hold SQL, so their lines may be long
    paths = [f for f in tracked("apps", "scripts", "infrastructure") if f.endswith(CODE) and not f.endswith(".nb.py")]
    problems = [x for p in paths for x in size_problems(p)] + codemap_problems(paths) + link_problems()
    print("\n".join(problems) or "Structure OK")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
