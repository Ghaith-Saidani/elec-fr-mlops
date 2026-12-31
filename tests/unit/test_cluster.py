"""The parts of the cluster commands that need no cluster. CI runs the rest in a real one."""

import json
from types import SimpleNamespace

import pytest
from elec_fr.api import DataError

from elec_mlops import cluster

DEPLOYMENT = (cluster.FILES / "deployment.yaml").read_text("utf-8")


def champion(version=1, values=(50_000.0, 51_000.0)):
    return SimpleNamespace(
        manifest={"model_version": version},
        check={"request": {"target_date": "2027-01-01"}, "forecast_mw": list(values)},
    )


def answer(version=1, values=(50_000.0, 51_000.0)):
    return 200, {"model_version": version, "forecast": [{"forecast_mw": v} for v in values]}


def pod(ready=True, image="x", **metadata):
    status = "True" if ready else "False"
    return {
        "metadata": {"name": "pod"} | metadata,
        "spec": {"containers": [{"image": image}]},
        "status": {"conditions": [{"type": "Ready", "status": status}]},
    }


@pytest.mark.parametrize(
    ("result", "failure"),
    [
        (answer(), None),
        (answer(version=3, values=(1.0, 2.0)), None),  # another version, another forecast
        (answer(values=(50_000.0, 51_000.1)), "MW from the export"),
        (answer(values=(50_000.0,)), "1 hours instead of 2"),
        (answer(values=(50_000.0, float("nan"))), "MW from the export"),
        ((503, {"detail": "not ready"}), "HTTP 503"),
        (ConnectionResetError("reset"), "ConnectionResetError"),
    ],
)
def test_every_bad_answer_is_a_failed_request(monkeypatch, result, failure):
    def call(path, body):
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(cluster, "call", call)
    traffic = cluster.Traffic([champion()])
    traffic.send(champion())
    assert traffic.versions.total() == 1
    if failure is None:
        traffic.require_no_failure()
    else:
        with pytest.raises(DataError, match=f"(?s)1 of 1 requests failed.*{failure}"):
            traffic.require_no_failure()


def test_clients_keep_asking_during_a_change_and_stop_after_it(monkeypatch, capsys):
    monkeypatch.setattr(cluster, "call", lambda path, body: answer())
    monkeypatch.setattr(cluster.time, "sleep", lambda seconds: None)
    seen = []
    traffic = cluster.during("CHANGE", [champion()], lambda: seen.append("changed"))
    assert seen == ["changed"]
    assert not any(thread.is_alive() for thread in traffic._threads)
    assert "0 failed" in capsys.readouterr().out


def test_clients_stop_when_the_change_fails(monkeypatch):
    monkeypatch.setattr(cluster, "call", lambda path, body: answer())
    traffic = cluster.Traffic([champion()])
    with pytest.raises(DataError), traffic:
        raise DataError("no")
    assert not any(thread.is_alive() for thread in traffic._threads)


def test_the_image_is_replaced_exactly_once(monkeypatch):
    monkeypatch.setattr(cluster, "run", lambda *arguments: DEPLOYMENT)
    text = cluster.manifests("elec-fr-demand-api:v9")
    assert "image: elec-fr-demand-api:v9\n" in text
    assert cluster.PLACEHOLDER not in text
    monkeypatch.setattr(cluster, "run", lambda *arguments: "image: other")
    with pytest.raises(DataError, match="exactly once"):
        cluster.manifests("elec-fr-demand-api:v9")


def test_kubectl_only_reaches_the_test_cluster(monkeypatch):
    called = []
    monkeypatch.setattr(cluster, "run", lambda *arguments, **options: called.extend(arguments))
    cluster.kubectl("exec", "pod", "--", "python")
    assert called[called.index("--context") + 1] == "kind-elec-fr"
    assert called[called.index("--kubeconfig") + 1] == str(cluster.KUBECONFIG)
    # After `--`, they would be given to the program in the pod.
    assert called.index("--context") < called.index("--")


def test_only_a_bundle_that_docker_can_see_is_built(tmp_path):
    for folder in (tmp_path / "bundle", cluster.ROOT / "other"):
        with pytest.raises(DataError, match="must be a folder"):
            cluster.build(folder, "v1")


def test_a_pod_that_stops_does_not_count(monkeypatch):
    items = [pod(), pod(ready=False), pod(deletionTimestamp="now")]
    monkeypatch.setattr(cluster, "kubectl", lambda *arguments: json.dumps({"items": items}))
    assert [cluster.is_ready(each) for each in cluster.pods()] == [True, False]


@pytest.mark.parametrize(("versions", "served"), [([1, 1], 1), ([1, 3], None), ([], None)])
def test_the_served_version_is_the_one_of_every_pod(monkeypatch, versions, served):
    answers = iter(versions)
    monkeypatch.setattr(cluster, "pods", lambda: [pod()] * len(versions))
    monkeypatch.setattr(
        cluster, "kubectl", lambda *arguments: json.dumps({"model_version": next(answers)})
    )
    if served:
        assert cluster.served_version() == served
    else:
        with pytest.raises(DataError, match="not one version"):
            cluster.served_version()


def test_a_missing_program_gives_a_clear_message(monkeypatch):
    monkeypatch.setattr(cluster.shutil, "which", lambda name, path=None: None)
    with pytest.raises(DataError, match="kind is not installed"):
        cluster.tool("kind")
