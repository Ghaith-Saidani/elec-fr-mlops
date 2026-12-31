"""Command line: python -m elec_mlops reproduce --year 2026"""

import argparse

from elec_mlops.reproduce import REFERENCE_DATA_COMMIT, reproduce
from elec_mlops.source import upstream_commit


def main() -> None:
    parser = argparse.ArgumentParser(prog="elec_mlops")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("reproduce", help="replay a year and compare with the published")
    command.add_argument("--year", type=int, choices=(2025, 2026), required=True)
    command.add_argument("--data-commit", default=REFERENCE_DATA_COMMIT)
    arguments = parser.parse_args()

    print(f"REPLAY of {arguments.year}, not live results")
    print(f"data    {arguments.data_commit}\nelec_fr {upstream_commit()}")
    for name, value in reproduce(arguments.year, arguments.data_commit).items():
        print(f"{name:<22}{value:>10,.1f}")


if __name__ == "__main__":
    main()
