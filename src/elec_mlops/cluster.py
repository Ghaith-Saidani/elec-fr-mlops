"""A small Kubernetes cluster on this computer, and the API in it.

It calls kind, kubectl and docker. It has its own kubeconfig, so the one of the user never
changes, and no command can reach another cluster by mistake.
"""

import json
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from elec_fr.api import DataError

from elec_mlops import bundle
from elec_mlops.export import IMAGE
from elec_mlops.source import ROOT

CLUSTER = NAMESPACE = "elec-fr"
FILES = ROOT / "k8s"
KUBECONFIG = ROOT / ".cache" / "kubeconfig"
DEPLOYMENT = f"deployment/{IMAGE}"
PODS = f"app.kubernetes.io/name={IMAGE}"
URL = "http://127.0.0.1:30080"
# Longer than progressDeadlineSeconds for each of the two replicas.
ROLLOUT_SECONDS = 240
# An update is reported as finished while the last old pod still stops: 5 s of preStop, then its
# end. The clients must keep asking until after it, or they would miss its failures.
STOP_SECONDS = 12
# The image in deployment.yaml that `deploy` replaces.
PLACEHOLDER = f"{IMAGE}:chosen-by-cluster-deploy"


class CommandError(DataError):
    pass


def tool(name: str) -> str:
    """A program of the PATH, or of the folder .tools, which Git ignores."""
    found = shutil.which(name) or shutil.which(name, path=str(ROOT / ".tools"))
    if not found:
        raise DataError(f"{name} is not installed: put it in the PATH or in {ROOT / '.tools'}")
    return found


def run(name: str, *arguments: str, text: str | None = None, show: bool = False) -> str:
    """Run a program and return what it printed. `show` prints it as it comes instead."""
    result = subprocess.run(
        [tool(name), *arguments],
        input=text,
        stdout=None if show else subprocess.PIPE,
        stderr=None if show else subprocess.PIPE,
        encoding="utf-8",
        cwd=ROOT,
    )
    if result.returncode:
        details = "" if show else f": {(result.stderr or result.stdout).strip()}"
        raise CommandError(f"{name} {arguments[0]} failed{details}")
    return "" if show else result.stdout


def kubectl(*arguments: str, **options) -> str:
    own = ("--kubeconfig", str(KUBECONFIG), "--context", f"kind-{CLUSTER}", "-n", NAMESPACE)
    return run("kubectl", *own, *arguments, **options)


def create() -> None:
    if CLUSTER in run("kind", "get", "clusters").split():
        raise DataError(f"The cluster {CLUSTER} already exists. To remove it: cluster delete")
    KUBECONFIG.parent.mkdir(exist_ok=True)
    config = ("--config", str(FILES / "kind.yaml"), "--kubeconfig", str(KUBECONFIG))
    run("kind", "create", "cluster", *config, "--wait", "120s", show=True)


def delete() -> None:
    own = ("--name", CLUSTER, "--kubeconfig", str(KUBECONFIG))
    run("kind", "delete", "cluster", *own, show=True)
    KUBECONFIG.unlink(missing_ok=True)


def version_of(folder: Path) -> int:
    return bundle.load(folder).manifest["model_version"]


def build(folder: Path, tag: str) -> str:
    """Build the image of a bundle, and return its name."""
    path = folder.resolve()
    # The Dockerfile only sees the folders `bundle*` of the repository.
    if path.parent != ROOT or not path.name.startswith("bundle"):
        raise DataError(f"{folder} must be a folder of {ROOT} whose name starts with 'bundle'")
    image = f"{IMAGE}:{tag}"
    # Without the provenance record, the image has one platform and kind can load it.
    options = ("--provenance=false", "--build-arg", f"BUNDLE={path.name}", "-t", image)
    run("docker", "build", "-q", *options, ".")
    return image


def load(image: str) -> None:
    run("kind", "load", "docker-image", image, "--name", CLUSTER)


def manifests(image: str) -> str:
    """The Kubernetes files, with this image."""
    text = run("kubectl", "kustomize", str(FILES))
    if text.count(PLACEHOLDER) != 1:
        raise DataError(f"deployment.yaml must have the image {PLACEHOLDER} exactly once")
    return text.replace(PLACEHOLDER, image)


def apply(image: str) -> None:
    kubectl("apply", "-f", "-", text=manifests(image))


def wait() -> None:
    """Wait for the end of an update. Fails if the new pods do not become ready."""
    kubectl("rollout", "status", DEPLOYMENT, f"--timeout={ROLLOUT_SECONDS}s")


def deploy(folder: Path) -> str:
    """Build, load and start the image of a bundle. The old pods answer until it is ready."""
    image = build(folder, f"v{version_of(folder)}")
    load(image)
    apply(image)
    wait()
    return image


def rollback() -> None:
    """Return to the image before the last update."""
    kubectl("rollout", "undo", DEPLOYMENT)
    wait()


def image_in_use() -> str:
    path = "jsonpath={.spec.template.spec.containers[0].image}"
    return kubectl("get", DEPLOYMENT, "-o", path)


def pods() -> list[dict]:
    """The pods that are not stopping."""
    found = json.loads(kubectl("get", "pods", "-l", PODS, "-o", "json"))["items"]
    return [pod for pod in found if "deletionTimestamp" not in pod["metadata"]]


def is_ready(pod: dict) -> bool:
    conditions = pod["status"].get("conditions", [])
    return any(each["type"] == "Ready" and each["status"] == "True" for each in conditions)


def call(path: str, body: bytes | None = None, seconds: float = 30) -> tuple[int, dict]:
    """One request on its own connection, as a new caller would make it."""
    request = urllib.request.Request(URL + path, body, {"Connection": "close"})
    try:
        with urllib.request.urlopen(request, timeout=seconds) as answer:
            return answer.status, json.load(answer)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def served_version() -> int:
    """The model version that answers. Fails if the pods do not agree."""
    versions = set()
    for pod in filter(is_ready, pods()):
        name = pod["metadata"]["name"]
        read = "import urllib.request as r; print(r.urlopen('http://127.0.0.1:8000/ready').read().decode())"
        versions.add(json.loads(kubectl("exec", name, "--", "python", "-c", read))["model_version"])
    if len(versions) != 1:
        raise DataError(f"The pods serve {sorted(versions) or 'nothing'}, not one version")
    return versions.pop()


def smoke(folder: Path) -> None:
    """Check each pod from the inside, then a real forecast through the Service."""
    script = (ROOT / "serving" / "smoke.py").read_text("utf-8")
    ready = [pod["metadata"]["name"] for pod in pods() if is_ready(pod)]
    if len(ready) != 2:
        raise DataError(f"{len(ready)} pods are ready, not 2")
    for name in ready:
        print(f"\n{name}")
        print(kubectl("exec", "-i", name, "--", "python", "-", "--pod", text=script), end="")
    champion = bundle.load(folder)
    traffic = Traffic([champion])
    traffic.send(champion)
    traffic.require_no_failure()
    print(f"version {champion.manifest['model_version']} answers at {URL}")


@dataclass
class Traffic:
    """Clients that never stop asking for real forecasts, and check every answer.

    Each asks for the examples of the bundles in turn. When the version that answers is the one of
    the example, the forecast must be the one of the export.
    """

    champions: list[bundle.Champion]
    clients: int = 2
    versions: Counter = field(default_factory=Counter)
    compared: int = 0
    failures: list[str] = field(default_factory=list)
    slowest: float = 0

    def __post_init__(self) -> None:
        self._stop, self._lock = threading.Event(), threading.Lock()

    def __enter__(self) -> "Traffic":
        self._threads = [threading.Thread(target=self._loop) for _ in range(self.clients)]
        for thread in self._threads:
            thread.start()
        return self

    def __exit__(self, *_) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join()

    def _loop(self) -> None:
        while not self._stop.is_set():
            for champion in self.champions:
                self.send(champion)

    def send(self, champion: bundle.Champion) -> None:
        body = json.dumps(champion.check["request"]).encode()
        start, version, compared, failure = time.perf_counter(), None, 0, None
        try:
            status, answer = call("/predict", body)
            if status != 200:
                failure = f"HTTP {status}: {answer}"
            else:
                version = answer["model_version"]
                if version == champion.manifest["model_version"]:
                    compared = 1
                    failure = difference(champion, answer)
        except Exception as error:  # whatever stops a caller is a failed request
            failure = repr(error)
        seconds = time.perf_counter() - start
        with self._lock:
            self.versions[version] += 1
            self.compared += compared
            self.slowest = max(self.slowest, seconds)
            if failure:
                self.failures.append(f"{time.strftime('%H:%M:%S')} {failure}")

    def require_no_failure(self) -> None:
        if self.failures:
            shown = "\n".join(self.failures[:5])
            raise DataError(
                f"{len(self.failures)} of {self.versions.total()} requests failed:\n{shown}"
            )


def difference(champion: bundle.Champion, answer: dict) -> str | None:
    """What is wrong with this answer to the example of the champion, or None."""
    values = [row["forecast_mw"] for row in answer["forecast"]]
    expected = champion.check["forecast_mw"]
    if len(values) != len(expected):
        return f"{len(values)} hours instead of {len(expected)}"
    gaps = [abs(a - b) for a, b in zip(values, expected, strict=True)]
    # Each one, because max() can miss a NaN.
    wrong = [gap for gap in gaps if not gap < bundle.SAME_MW]
    return f"{wrong[0]} MW from the export" if wrong else None


def during(what: str, champions: list[bundle.Champion], change: Callable[[], None]) -> Traffic:
    """Make a change while clients keep sending requests. No request may fail."""
    start = time.perf_counter()
    with Traffic(champions) as traffic:
        time.sleep(3)
        change()
        time.sleep(STOP_SECONDS)
    seconds = time.perf_counter() - start
    seen = ", ".join(f"{n} by version {v}" for v, n in sorted(traffic.versions.items(), key=str))
    print(
        f"\n{what}: {traffic.versions.total()} requests in {seconds:.0f} s, "
        f"{len(traffic.failures)} failed. Answered: {seen}. "
        f"{traffic.compared} forecasts compared. Slowest {traffic.slowest:.1f} s"
    )
    traffic.require_no_failure()
    return traffic


def drill(first: Path, second: Path) -> None:
    """Deploy, update, roll back, then deploy a broken image. In a cluster made for it.

    Its images end with `-drill`, so that they never take the name of a real one.
    """
    champions = [bundle.load(first), bundle.load(second)]
    old, new = (each.manifest["model_version"] for each in champions)
    if old == new:
        raise DataError("The two bundles must hold two model versions")
    images = [build(first, f"v{old}-drill"), build(second, f"v{new}-drill"), build_broken(old)]
    for image in images:
        load(image)

    apply(images[0])
    wait()
    smoke(first)

    def update() -> None:
        apply(images[1])
        wait()

    traffic = during(f"UPDATE {old} -> {new}", champions, update)
    require_versions(traffic, {old, new})
    smoke(second)

    traffic = during(f"ROLLBACK {new} -> {old}", champions, rollback)
    require_versions(traffic, {old, new})
    smoke(first)

    traffic = during("BROKEN IMAGE", champions, lambda: refuse_broken(images[2]))
    require_versions(traffic, {old})
    traffic = during("ROLLBACK of the broken image", champions, rollback)
    require_versions(traffic, {old})
    if image_in_use() != images[0] or len(pods()) != 2:
        raise DataError("The rollback did not clean up")
    smoke(first)


def require_versions(traffic: Traffic, expected: set[int]) -> None:
    if set(traffic.versions) != expected:
        raise DataError(f"Versions {set(traffic.versions)} answered, not {expected}")


def build_broken(version: int) -> str:
    """An image whose model has one byte too many. The Dockerfile would refuse to build it."""
    image = f"{IMAGE}:broken-drill"
    lines = (
        f"FROM {IMAGE}:v{version}-drill",
        "USER 0",
        "RUN printf x >> /app/bundle/model.skops",
        "USER 10001:10001",
    )
    run("docker", "build", "-q", "--provenance=false", "-t", image, "-", text="\n".join(lines))
    return image


def refuse_broken(image: str) -> None:
    """Deploy the broken image, and check that Kubernetes keeps the old pods."""
    apply(image)
    try:
        wait()
    except CommandError as error:
        if "progress deadline" not in str(error):
            raise
    else:
        raise DataError("The broken image became ready")
    broken = [pod for pod in pods() if pod["spec"]["containers"][0]["image"] == image]
    if len(broken) != 1 or is_ready(broken[0]) or len(list(filter(is_ready, pods()))) != 2:
        raise DataError("Expected one broken pod that is not ready, beside two that are")
    status = broken[0]["status"]["containerStatuses"][0]
    if status["restartCount"]:
        raise DataError("The broken pod was restarted, which cannot repair it")
    log = kubectl("logs", broken[0]["metadata"]["name"])
    reason = re.search(r"Not ready: .*", log)
    if not reason or "sha256" not in reason[0]:
        raise DataError(f"The log does not say why the pod is not ready:\n{log}")
    print(f"\nThe update stopped. The new pod says: {reason[0]}")
