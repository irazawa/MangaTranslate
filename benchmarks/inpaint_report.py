"""Create a local, offline six-way inspection page from the frozen benchmark."""
import json
from pathlib import Path
import sys


def build(root):
    pages = json.loads((root / "pages.json").read_text())
    runs = {}
    for result in root.glob("*/results.json"):
        rows = json.loads(result.read_text())
        if [row["page"] for row in rows] == [p["page"] for p in pages]:
            runs[result.parent.name] = rows
    review = json.dumps([pages, runs], ensure_ascii=True).replace("<", "\\u003c")
    template = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
    (root / "index.html").write_text(template.replace("/*DATA*/", review), encoding="utf-8")


if __name__ == "__main__":
    build(Path(sys.argv[1]))
