"""Command line: python -m elec_mlops --help"""

import argparse
import sys
from pathlib import Path

from elec_fr.api import DataError

from elec_mlops import state, train
from elec_mlops.reproduce import REFERENCE_DATA_COMMIT, reproduce
from elec_mlops.source import latest_data_commit, upstream_commit

# Other processors may round the last digits differently. Published forecasts have one decimal.
SAME_MW = 1e-6


def main(argv: list[str] | None = None) -> None:
    arguments = parse(argv)
    try:
        run(arguments)
    except DataError as error:
        sys.exit(f"{arguments.command}: {error}")


def parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="elec_mlops")
    commands = parser.add_subparsers(dest="command", required=True)
    in_state = argparse.ArgumentParser(add_help=False)
    in_state.add_argument("--state", type=Path, default=state.FOLDER, help="clone of the branch")

    command = commands.add_parser("reproduce", help="replay a year and compare with the published")
    command.add_argument("--year", type=int, choices=(2025, 2026), required=True)
    command.add_argument("--data-commit", default=REFERENCE_DATA_COMMIT)

    commands.add_parser("latest", help="print the newest data commit and its last complete day")

    command = commands.add_parser("train", parents=[in_state], help="train and register a version")
    command.add_argument("--data-commit", required=True)
    command.add_argument("--last-training-day", required=True, help="such as 2026-12-27")

    command = commands.add_parser(
        "retrain", parents=[in_state], help="train a version again and compare the forecasts"
    )
    command.add_argument("--version", type=int, required=True)

    command = commands.add_parser(
        "state-clone", parents=[in_state], help="download the state branch, or start an empty one"
    )
    command.add_argument("--url", default=state.URL)

    command = commands.add_parser("state-push", parents=[in_state], help="commit and push it")
    command.add_argument("--message", required=True)
    return parser.parse_args(argv)


def run(arguments: argparse.Namespace) -> None:
    match arguments.command:
        case "reproduce":
            print(f"REPLAY of {arguments.year}, not live results")
            print(f"data    {arguments.data_commit}\nelec_fr {upstream_commit()}")
            show(reproduce(arguments.year, arguments.data_commit))
        case "latest":
            commit = latest_data_commit()
            print(f"data_commit={commit}")
            print(f"last_training_day={train.last_complete_day(train.load(commit)):%Y-%m-%d}")
        case "train":
            number, metrics = train.train(
                arguments.data_commit, arguments.last_training_day, arguments.state
            )
            print(f"Version {number}, trained up to {arguments.last_training_day}")
            print("REPLAY of past days, not live results")
            show(metrics)
        case "retrain":
            result = train.retrain(arguments.version, arguments.state)
            show(result)
            if result["largest_difference_mw"] > SAME_MW:
                sys.exit("The forecasts differ from those of the stored model")
            exact = result["different_hours"] == 0
            print("The forecasts are identical" + ("" if exact else f" within {SAME_MW} MW"))
        case "state-clone":
            state.clone(arguments.state, arguments.url)
        case "state-push":
            state.save(arguments.state, arguments.message)


def show(values: dict[str, float]) -> None:
    for name, value in values.items():
        # Small differences must stay visible: 0.0 would look like exactly zero.
        text = f"{value:.1e}" if 0 < abs(value) < 0.05 else f"{value:,.1f}"
        print(f"{name:<24}{text:>10}")


if __name__ == "__main__":
    main()
