"""Write the README's "What connects to the internet" section from the egress inventory.

Run it after changing ``EGRESS_INVENTORY`` in ``services/egress.py``. It
replaces everything between the egress-inventory markers in README.md.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

README = ROOT / "README.md"
START = "<!-- egress-inventory:start -->"
END = "<!-- egress-inventory:end -->"


def render_section() -> str:
    from bookmark_organizer_pro.services.egress import (
        EGRESS_INVENTORY,
        EGRESS_TRIGGER_HEADINGS,
        EGRESS_TRIGGER_NOTES,
        EGRESS_TRIGGERS,
        egress_summary_line,
    )

    lines = [
        "", egress_summary_line(), "",
        "Generated from the same inventory the first-run notice uses, so a feature",
        "cannot reach the network without appearing here.",
    ]
    for trigger in EGRESS_TRIGGERS:
        features = [feature for feature in EGRESS_INVENTORY if feature.trigger == trigger]
        if not features:
            continue
        lines += ["", f"**{EGRESS_TRIGGER_HEADINGS[trigger]}:**", ""]
        lines += [
            f"- **{feature.name}** reaches {feature.destination}. Control: {feature.control}."
            for feature in features
        ]
        if trigger in EGRESS_TRIGGER_NOTES:
            lines += ["", EGRESS_TRIGGER_NOTES[trigger]]
    return "\n".join(lines) + "\n\n"


def write_readme(path: Path = README) -> bool:
    """Rewrite the section in place. Returns True when the file changed."""
    text = path.read_bytes().decode("utf-8")
    head, start, rest = text.partition(START)
    body, end, tail = rest.partition(END)
    if not start or not end:
        raise SystemExit(f"{path} lacks the {START} / {END} markers")
    updated = head + START + "\n" + render_section() + END + tail
    if updated == text:
        return False
    path.write_bytes(updated.encode("utf-8"))
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--readme", type=Path, default=README)
    args = parser.parse_args(argv)
    changed = write_readme(args.readme)
    print(f"{args.readme}: {'updated' if changed else 'already matches the inventory'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
