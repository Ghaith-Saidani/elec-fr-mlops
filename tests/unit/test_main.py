import pytest
from conftest import DATA_COMMIT

from elec_mlops import __main__, source
from elec_mlops.__main__ import main


@pytest.fixture
def options(tmp_path):
    return ["--state", str(tmp_path / "state")]


def test_train_then_retrain_from_the_command_line(history, options, capsys):
    main(["train", "--data-commit", DATA_COMMIT, "--last-training-day", "2025-03-29", *options])
    assert "not live" in capsys.readouterr().out
    main(["retrain", "--version", "1", *options])
    assert "identical" in capsys.readouterr().out

    # A difference must fail the job, not only show in its log.
    history.loc[1_000, "demand_mw"] += 5_000
    with pytest.raises(SystemExit, match="differ"):
        main(["retrain", "--version", "1", *options])


def test_the_last_training_day_is_never_guessed(options, capsys):
    with pytest.raises(SystemExit):
        main(["train", "--data-commit", DATA_COMMIT, *options])
    assert "--last-training-day" in capsys.readouterr().err


def test_latest_prints_what_the_weekly_job_needs(history, monkeypatch, capsys):
    monkeypatch.setattr(__main__, "latest_data_commit", lambda: DATA_COMMIT)
    main(["latest"])
    assert capsys.readouterr().out.splitlines() == [
        f"data_commit={DATA_COMMIT}",
        "last_training_day=2025-03-30",
    ]


def test_state_goes_to_the_branch_and_back(history, options, remote, tmp_path, capsys):
    main(["state-clone", "--url", remote, *options])
    main(["train", "--data-commit", DATA_COMMIT, "--last-training-day", "2025-03-29", *options])
    main(["state-push", "--message", "Train", *options])
    copy = ["--state", str(tmp_path / "copy")]
    main(["state-clone", "--url", remote, *copy])
    main(["retrain", "--version", "1", *copy])
    assert "identical" in capsys.readouterr().out


def test_an_expected_problem_gives_a_message_without_a_traceback(options, tmp_path):
    (tmp_path / "state").mkdir()
    with pytest.raises(SystemExit, match="already exists"):
        main(["state-clone", *options])


def test_reproduce_still_works(monkeypatch, capsys):
    monkeypatch.setattr(__main__, "reproduce", lambda year, commit: {"mae_mw": 976.7})
    main(["reproduce", "--year", "2025"])
    out = capsys.readouterr().out
    assert "REPLAY of 2025" in out
    assert source.upstream_commit() in out
