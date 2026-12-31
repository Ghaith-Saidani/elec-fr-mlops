"""Command line: python -m elec_mlops --help"""

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

from elec_fr.api import DataError

from elec_mlops import (
    champion,
    cluster,
    decisions,
    drift_replay,
    drift_report,
    export,
    live,
    monitoring,
    replay,
    source,
    state,
    train,
    watch,
)
from elec_mlops.promotion import Reason
from elec_mlops.recipes import RECIPES, get_recipe
from elec_mlops.replay import show_reasons
from elec_mlops.reproduce import REFERENCE_DATA_COMMIT, reproduce
from elec_mlops.source import latest_data_commit, repo_commit, upstream_commit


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
    command.add_argument("--recipe", choices=RECIPES, default="ridge-v1")

    command = commands.add_parser(
        "weekly", parents=[in_state], help="train every recipe, then decide who is the champion"
    )
    command.add_argument("--data-commit", required=True)
    command.add_argument("--last-training-day", required=True, help="such as 2026-12-27")

    commands.add_parser("live", parents=[in_state], help="forecast tomorrow with the champion")
    commands.add_parser("status", parents=[in_state], help="show the champion and the last choices")
    for name, text in {
        "rollback": "return to the previous champion, and stop automatic changes",
        "release": "allow automatic changes again after a rollback",
    }.items():
        command = commands.add_parser(name, parents=[in_state], help=text)
        command.add_argument("--reason", required=True, help="written in the decision log")

    command = commands.add_parser("compare", help="apply the promotion rules to a past year")
    command.add_argument("--champion", choices=RECIPES, default="ridge-v1")
    command.add_argument("--challenger", choices=RECIPES, default="trees-v1")
    command.add_argument("--last-day", required=True, help="end of the 365 days")
    command.add_argument("--data-commit", default=REFERENCE_DATA_COMMIT)

    command = commands.add_parser(
        "refreshes", help="apply the refresh rules to each week of a year"
    )
    command.add_argument("--year", type=int, choices=(2025, 2026), required=True)
    command.add_argument("--recipe", choices=RECIPES, default="ridge-v1")
    command.add_argument("--data-commit", default=REFERENCE_DATA_COMMIT)

    command = commands.add_parser(
        "drift", parents=[in_state], help="check the newest data and the live forecasts for drift"
    )
    command.add_argument("--output", type=Path, default=drift_report.FILE)
    command = commands.add_parser("drift-tune", help="choose the drift limits on 2025")
    command.add_argument("--data-commit", default=REFERENCE_DATA_COMMIT)
    command = commands.add_parser("drift-evaluate", help="measure the drift detectors on a year")
    command.add_argument("--year", type=int, choices=(2025, 2026), required=True)
    command.add_argument("--quick", action="store_true", help="fewer dates, for a first check")
    command.add_argument("--data-commit", default=REFERENCE_DATA_COMMIT)

    command = commands.add_parser(
        "check", parents=[in_state], help="look for problems, and make the status page"
    )
    command.add_argument("--drift", type=Path, default=drift_report.FILE)
    command.add_argument("--output", type=Path, default=source.ROOT / "checks.json")
    command.add_argument("--site", type=Path, default=source.ROOT / "site")
    command = commands.add_parser("alert", help="open and close GitHub issues from the checks")
    command.add_argument("--checks", type=Path, default=source.ROOT / "checks.json")
    command.add_argument("--test-problem", action="store_true", help="add one that means nothing")
    command.add_argument("--dry-run", action="store_true", help="only print what would change")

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

    command = commands.add_parser(
        "export", parents=[in_state], help="write the bundle of the champion, for the image"
    )
    command.add_argument("--output", type=Path, default=export.FOLDER, help="a new folder")
    command.add_argument("--version", type=int, help="another version than the champion, for tests")

    command = commands.add_parser(
        "cluster", help="the API in a Kubernetes cluster on this computer"
    )
    actions = command.add_subparsers(dest="action", required=True)
    actions.add_parser("create", help="create the cluster, empty")
    for name, text in {
        "deploy": "build, load and start the image of a bundle",
        "smoke": "check the pods, and a real forecast",
    }.items():
        action = actions.add_parser(name, help=text)
        action.add_argument("--bundle", type=Path, default=export.FOLDER)
    action = actions.add_parser("monitoring", help="add Prometheus and Grafana")
    action.add_argument(
        "--check", type=Path, metavar="BUNDLE", help="send requests and check that panels are full"
    )
    actions.add_parser("rollback", help="return to the image before the last update")
    actions.add_parser(
        "status", parents=[in_state], help="compare the version that answers with the champion"
    )
    action = actions.add_parser(
        "drill", help="update, roll back and break the API of a test cluster, under requests"
    )
    action.add_argument("--first", type=Path, required=True, help="a bundle")
    action.add_argument("--second", type=Path, required=True, help="a bundle of another version")
    actions.add_parser("delete", help="delete the cluster")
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
                arguments.data_commit,
                arguments.last_training_day,
                arguments.state,
                get_recipe(arguments.recipe),
            )
            print(f"Version {number}, trained up to {arguments.last_training_day}")
            print("REPLAY of past days, not live results")
            show(metrics)
        case "retrain":
            result = train.retrain(arguments.version, arguments.state)
            show(result)
            if result["largest_difference_mw"] > train.SAME_MW:
                sys.exit("The forecasts differ from those of the stored model")
            exact = result["different_hours"] == 0
            print("The forecasts are identical" + ("" if exact else f" within {train.SAME_MW} MW"))
        case "state-clone":
            state.clone(arguments.state, arguments.url)
        case "state-push":
            saved = state.save(arguments.state, arguments.message)
            print("Saved" if saved else "Nothing to save")
        case "export":
            manifest = export.export(arguments.state, arguments.output, arguments.version)
            print(f"model_version={manifest['model_version']}")
            print(f"image={export.IMAGE}:v{manifest['model_version']}")
        case "cluster":
            run_cluster(arguments)
        case "weekly":
            print("Scores are a REPLAY of past days, not live results")
            now = datetime.now(UTC)
            for decision in champion.weekly(
                arguments.data_commit, arguments.last_training_day, arguments.state, now
            ):
                show_decision(decision)
        case "live":
            now = datetime.now(UTC)
            stored = live.run(arguments.state, now)
            print("Forecast stored" if stored else "Already stored: the first forecast is kept")
        case "rollback":
            before, after = champion.rollback(arguments.state, arguments.reason, datetime.now(UTC))
            print(f"The champion is version {after} again, instead of {before}")
            print("Automatic changes are stopped. To allow them: release --reason ...")
        case "release":
            champion.release(arguments.state, arguments.reason, datetime.now(UTC))
            print("The next weekly run may change the champion again")
        case "status":
            show_status(arguments.state)
        case "compare":
            print("REPLAY of past days, not live results")
            replay.compare(
                get_recipe(arguments.champion),
                get_recipe(arguments.challenger),
                train.load(arguments.data_commit),
                arguments.last_day,
            )
        case "refreshes":
            print(f"REPLAY of {arguments.year}, not live results")
            replay.refreshes(get_recipe(arguments.recipe), arguments.data_commit, arguments.year)
        case "drift":
            drift_report.run(arguments.state, arguments.output, datetime.now(UTC))
        case "check":
            check = (arguments.state, arguments.drift, arguments.output, arguments.site)
            watch.check(*check, datetime.now(UTC))
        case "alert":
            now = datetime.now(UTC)
            watch.alert(arguments.checks, arguments.test_problem, arguments.dry_run, now)
        case "drift-tune":
            drift_replay.write_limits(drift_replay.tune(arguments.data_commit))
            print("Limits written. Commit them before any replay of 2026")
        case "drift-evaluate":
            if arguments.year != drift_replay.TUNING_YEAR:
                # Refuses changes without a commit: the limits must be older than the result.
                print(f"Code and limits: commit {repo_commit()}")
            result = drift_replay.evaluate(arguments.data_commit, arguments.year, arguments.quick)
            print(drift_replay.summary(result))


def run_cluster(arguments: argparse.Namespace) -> None:
    match arguments.action:
        case "create":
            cluster.create()
        case "deploy":
            print(f"{cluster.deploy(arguments.bundle)} answers at {cluster.URL}")
        case "smoke":
            cluster.smoke(arguments.bundle)
        case "monitoring":
            monitoring.install()
            print(f"Grafana: {monitoring.GRAFANA}  Prometheus: {monitoring.PROMETHEUS}")
            if arguments.check:
                monitoring.check(arguments.check)
        case "rollback":
            before = cluster.image_in_use()
            cluster.rollback()
            print(f"{cluster.image_in_use()} answers again, instead of {before}")
            print("Compare with the champion: cluster status")
        case "status":
            wanted = int(
                champion.checked_champion(state.client(arguments.state), arguments.state).version
            )
            served = cluster.served_version()
            print(f"champion_version={wanted}\nserved_version={served}")
            if served != wanted:
                sys.exit("The cluster does not serve the champion. Export it, then: cluster deploy")
        case "drill":
            cluster.drill(arguments.first, arguments.second)
        case "delete":
            cluster.delete()


def show_decision(decision: dict) -> None:
    candidate = decision["candidate"]
    print(
        f"\n{decision['kind'].upper()} of version {candidate['version']} ({candidate['recipe']}): "
        f"{'accepted' if decision['accepted'] else 'refused'}. "
        f"Champion: version {decision['champion_after']}"
    )
    show_reasons([Reason(**reason) for reason in decision["reasons"]])


def show_status(folder: Path) -> None:
    version = champion.checked_champion(state.client(folder), folder)
    print(f"champion_version={version.version}")
    log = decisions.read(folder)
    hold = decisions.hold(log)
    print(f"on_hold={'yes: ' + hold['reason'] if hold else 'no'}")
    for decision in log[-5:]:
        accepted = "accepted" if decision["accepted"] else "refused"
        change = f"{decision['champion_before']} -> {decision['champion_after']}"
        print(f"{decision['date_utc']}  {decision['kind']:<10} {accepted:<9} champion {change}")


def show(values: dict[str, float]) -> None:
    for name, value in values.items():
        # Small differences must stay visible: 0.0 would look like exactly zero.
        text = f"{value:.1e}" if 0 < abs(value) < 0.05 else f"{value:,.1f}"
        print(f"{name:<24}{text:>10}")


if __name__ == "__main__":
    main()
