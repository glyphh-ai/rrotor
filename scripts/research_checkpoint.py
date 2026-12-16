"""Export a stopped research network or restore a trusted checkpoint to unused program names."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from rrotor_research.checkpoints import Checkpoints
from rrotord.config import on_off
from rrotord.errors import RrotorError


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True, type=Path, help="the offline research data directory")
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("export")
    export.add_argument("file", type=Path)
    export.add_argument("programs", nargs="+")
    restore = commands.add_parser("restore")
    restore.add_argument("file", type=Path)
    restore.add_argument("--sha256", required=True, help="digest from the trusted export")
    args = parser.parse_args()
    try:
        network = Checkpoints(args.data, research=on_off(os.environ, "RROTOR_RESEARCH"))
        if args.command == "export":
            print(network.export(args.programs, args.file))
        else:
            print("Restored", ", ".join(asyncio.run(network.restore(args.file, args.sha256))))
    except (OSError, RrotorError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
