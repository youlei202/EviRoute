import hashlib
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
root = here.parents[2]


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def build():
    paths = [
        root / "RESEARCH_PROPOSAL.md",
        root / "RESEARCH_BRIEF.md",
        root / "AGENTS.md",
    ]
    for top in ["paper", "output", "studies", "results/studies"]:
        paths.extend(
            p
            for p in (root / top).rglob("*")
            if p.is_file()
            and here.parent not in p.parents
            and "__pycache__" not in p.parts
            and p.name != ".DS_Store"
        )
    return "".join(f"{digest(p)}  {p.relative_to(root)}\n" for p in sorted(paths))


if __name__ == "__main__":
    snap = here / "original.sha256"
    rec = build()
    if sys.argv[1:] == ["snapshot"]:
        with snap.open("x") as f:
            f.write(rec)
    else:
        frozen = snap.read_text()
        if frozen != rec:
            print(sorted(set(frozen.splitlines()) ^ set(rec.splitlines()))[:5])
            raise ValueError("File list or hash mismatch")
    print(len(rec.splitlines()), "originals", root)
