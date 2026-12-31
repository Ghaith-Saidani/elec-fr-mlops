# Phase 4 report: Kubernetes

31 December 2026.

## Result

The API runs in a small Kubernetes cluster, with two replicas. **It goes from one model version to another and back without a failed request.** A broken image never gets a request. The same test runs in CI at each change and was run on a Windows PC.

```powershell
.venv\Scripts\python -m elec_mlops cluster create
.venv\Scripts\python -m elec_mlops cluster deploy
.venv\Scripts\python -m elec_mlops cluster smoke
.venv\Scripts\python -m elec_mlops cluster rollback
.venv\Scripts\python -m elec_mlops cluster delete
```

`cluster deploy` builds the image of the folder `bundle`, loads it into the cluster and waits until it answers. Nothing goes to a registry.

## The test

`cluster drill` does the whole test, the same on Windows and in CI. Two clients send requests without a pause. Each request opens its own connection through the Service and asks for a real forecast. When the version that answers is the one of the example, the forecast is compared with the export.

Measured on the Windows PC (i7-10750H, Docker Desktop with 12 GB, kind v0.33.0, Kubernetes 1.37.0):

| Step | Requests | Failed | Answered by | Slowest |
|---|---|---|---|---|
| Update from version 1 to 4 | 528 | **0** | 227 by 1, 301 by 4 | 0.3 s |
| Rollback from 4 to 1 | 436 | **0** | 197 by 4, 239 by 1 | 0.3 s |
| Broken image, until Kubernetes gives up | 2,802 | **0** | version 1 only | 0.2 s |
| Rollback of the broken image | 386 | **0** | version 1 only | 0.2 s |

In CI, one failed request fails the job. The numbers of each run are in the summary of the job `kubernetes`, which takes about 5 minutes.

**The test can fail.** The same updates without the `preStop` wait of 5 seconds:

| Step, without the wait | Requests | Failed | Slowest |
|---|---|---|---|
| Update from version 1 to 4 | 190 | **10** | 21.1 s |
| Rollback from 4 to 1 | 194 | **4** | 21.0 s |

So `maxUnavailable: 0` is not enough. The Service still sends requests to a pod that has just stopped. This comparison was made once, by hand.

The clients keep asking for 12 seconds after the end of each update, because the last old pod is still stopping then. A first version of the test stopped after 3 seconds, too early to see a failure of that pod.

**The two versions.** The first is the real champion, version 1. No second champion exists yet, so the second is a ridge of the same recipe, trained up to 20 December 2026 and registered in a local copy of the state. It is a real trained model, but was never chosen by the rules. Every image of the drill has a name that ends with `-drill`, so it cannot be taken for a real one.

**The broken image** is the first one with one byte added to its model. The Dockerfile refuses to build such an image from a bundle, so the test changes a finished image. The new pod starts, but is never ready, and gives the reason in its log. The two old pods keep answering. After 90 seconds without progress Kubernetes reports the update as failed. It does not roll back by itself: `cluster rollback` removes the broken pod.

## The choices

| Choice | Why |
|---|---|
| Two replicas, `maxUnavailable: 0`, `maxSurge: 1` | A new pod is ready before an old one stops |
| Start-up probe on `/health`, 60 s at most | The port opens once the bundle was read, after 5 to 11 s in phase 3 |
| Readiness probe on `/ready` | Only a pod that made its known forecast again gets requests |
| Liveness probe on `/health`, 60 s of failures | A wrong model must not restart the pod: a restart cannot repair it. A busy pod is not a dead one |
| `preStop` of 5 s, then 20 s for running requests, 35 s in total | The Service needs a moment to stop sending requests to a pod that ends |
| Memory: 192 MB asked, 384 MB at most | Phase 3 measured 133 to 138 MB |
| Processor: 0.25 asked, 1 at most | One forecast uses one core. With 0.5, a start takes twice as long |
| Not root, read-only files, no capability, no token for the cluster | The namespace has the `restricted` level, so Kubernetes itself refuses a pod that breaks most of these rules |
| Port 30080, open on this computer only | The API has no password |
| Node image fixed by its digest | The same Kubernetes 1.37.0 everywhere |

**No PodDisruptionBudget.** It protects pods when a node is emptied for maintenance. This cluster has one node, so emptying it stops everything anyway. With several nodes, `minAvailable: 1` would be right.

**The image name in `deployment.yaml` does not exist, on purpose.** `cluster deploy` writes the real one. If someone applies the files by hand, the new pod finds no image and the old ones keep answering. A fixed `v1` there would silently bring back version 1.

**The cluster has its own kubeconfig**, in `.cache`. The commands cannot reach another cluster by mistake.

## Rolling back a model

Two things must agree. The `state` branch says who is the champion, and the daily live forecast uses it. The cluster runs an image, and the API answers with it. **Neither follows the other by itself.**

1. Roll back the state. This writes the reason in the log and stops automatic changes:

   ```powershell
   gh workflow run rollback.yml -f action=rollback -f reason="forecasts too low"
   ```

2. When it is finished, roll back the cluster:

   ```powershell
   .venv\Scripts\python -m elec_mlops cluster rollback
   ```

3. Download the state again in a new folder, and compare:

   ```powershell
   .venv\Scripts\python -m elec_mlops state-clone --state .cache\state-after
   .venv\Scripts\python -m elec_mlops cluster status --state .cache\state-after
   ```

`cluster rollback` returns to the image before the last update, which is not always the previous champion. For example, a version may never have been deployed. Step 3 then fails, and this repairs it in every case:

```powershell
.venv\Scripts\python -m elec_mlops export --state .cache\state-after --output bundle-after
.venv\Scripts\python -m elec_mlops cluster deploy --bundle bundle-after
```

Do not run `cluster rollback` twice: the second one returns to the version you left.

If only the image is broken and the model is right, use step 2 alone.

## Size

One node with the two replicas uses 1.2 GB of memory. Each replica uses 139 MB. The cluster was ready 16 seconds after its start, once the node image was there. That image was downloaded in 11 minutes on this connection.

## Not proven

- **A rollback of both sides on the real state.** It needs a second real champion, after the first accepted refresh. Each side was tested alone: the state in phase 2, the cluster here. `cluster status` was seen to fail with version 4 and to pass with version 1.
- **Clients that keep one connection open.** Each request of the test opens a new one. A kept connection can be closed by a pod that stops, and its client must then try again.
- **The loss of a node.** There is only one.
- **Heavy load.** Two clients at a time, for less than two minutes.
- **The liveness probe on a process that hangs.**

## Known limits

- Nothing deploys a new champion by itself. After an accepted refresh, someone runs `export` and `cluster deploy`. `cluster status` shows the difference.
- The cluster exists only on one computer, or for a few minutes in CI. It is a demonstration, not a public service.
- During an update both versions answer for some seconds. Each answer gives its `model_version`.
- The drill changes the version that answers. Use it in a cluster made for it.
