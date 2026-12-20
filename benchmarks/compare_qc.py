"""Compare frozen QC signatures across separate offline runs."""
import json
from pathlib import Path
import sys


def compare(reference, candidate):
    expected = json.loads(reference.read_text(encoding="utf-8"))["pages"]
    actual = json.loads(candidate.read_text(encoding="utf-8"))["pages"]
    if not expected:
        raise ValueError("Empty reference")
    changes = []
    for name in sorted(expected.keys() | actual.keys()):
        before, after = expected.get(name, {}), actual.get(name, {})
        fields = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
        if fields:
            changes.append(f"{name} ({', '.join(fields)})")
    if changes:
        raise SystemExit(f"{candidate}: " + ", ".join(changes))
    print(f"{candidate}: {len(expected)} pages match")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit("Usage: compare_qc.py reference.json candidate.json [...]")
    for path in sys.argv[2:]:
        compare(Path(sys.argv[1]), Path(path))
