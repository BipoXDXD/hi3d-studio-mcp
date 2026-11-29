"""Check version consistency and local documentation links without dependencies."""
from pathlib import Path
import re
import tomllib


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    metadata = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    init = (root / "src/hi3d_studio_mcp/__init__.py").read_text(encoding="utf-8")
    version = re.search(r'__version__ = "([^"]+)"', init)
    if not version or version.group(1) != metadata["project"]["version"]:
        raise SystemExit("Package and CLI versions differ")
    files = [*root.glob("*.md"), *(root / "docs").rglob("*.md"), *(root / "scripts").glob("*.md")]
    checked = 0
    errors = []
    for path in files:
        for target in re.findall(r"\]\(([^)]+)\)", path.read_text(encoding="utf-8")):
            if "://" in target or target.startswith(("#", "mailto:")):
                continue
            target = target.split("#", 1)[0]
            if target and not (path.parent / target).exists():
                errors.append(f"{path.relative_to(root)}: missing {target}")
            checked += 1
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"Version {version.group(1)} and {checked} local documentation links checked")


if __name__ == "__main__":
    main()
