"""Exit successfully only if the owner-enabled worker may import a snapshot."""

import json
import sys
from pathlib import Path


def enabled(path: Path) -> bool:
    try:
        choices = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        # Preserve the deployment's explicit NETBOX_SYNC_OWNER opt-in until choices are saved.
        return True
    if not isinstance(choices, dict) or any(type(choices.get(key)) is not bool for key in ("netbox", "netbox_sync")):
        raise ValueError("Invalid NetBox integration choices.")
    return choices["netbox"] and choices["netbox_sync"]


if __name__ == "__main__":
    try:
        sys.exit(not enabled(Path(sys.argv[1])))
    except (OSError, ValueError) as exc:
        sys.exit(f"NetBox import paused: cannot read integration choices: {exc}")
