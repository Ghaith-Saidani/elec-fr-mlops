# Phase 5 report: monitoring

31 December 2026.

## Result

Prometheus and Grafana run in the same small cluster as the API. A new cluster shows its dashboards without a manual step. In CI, every panel is asked for its value through Grafana, as a visitor without an account would do.

```powershell
.venv\Scripts\python -m elec_mlops cluster monitoring
```

Then open Grafana at <http://127.0.0.1:30030> and Prometheus at <http://127.0.0.1:30090>, on this computer only. Clusters made before this phase must be created again, because the two ports are opened at the creation.

## The dashboards

| Dashboard | Shows |
|---|---|
| Demand API | Replicas ready, version that answers, requests, refused or failed requests by reason, and time to answer of each replica |
| Live forecast | Live days scored, error and bias of our forecast and of RTE's on the same hours, champion, drift, age of the numbers |

They are files in [k8s/monitoring](../../k8s/monitoring/kustomization.yaml). Grafana refuses changes, so a dashboard is only changed in Git.

**The two error panels are still empty, and say "No live day scored yet".** The first live forecast is for 1 January 2027. No replay is shown in their place.

## The live error comes from the status page

The daily job already computes the live error. It now also writes it to [`metrics.txt`](https://ghaith-saidani.github.io/elec-fr-mlops/metrics.txt), beside the status page, and Prometheus reads this public file. So no exporter has to be built or run, and both places show the same numbers.

- **A value that is not known is left out.** It is never written as zero.
- The price: the numbers change once a day, and the cluster needs the internet. One panel shows their age.

## The check

`cluster monitoring --check bundle` sends real requests, then waits at most three minutes until:

- both replicas and the public file are reached by Prometheus;
- both dashboards are loaded;
- each query of each panel returns a value.

The two error panels may be empty only while the number of scored days is known and is zero. From the first scored day, an empty one fails the check.

## The choices

| Choice | Why |
|---|---|
| Replicas found by DNS, through a Service without an address of its own | Each replica is seen alone, also when it is not ready. Prometheus needs no right on the cluster |
| No login in Grafana | No password to store. Visitors can only look, and only from this computer |
| Images fixed by their digest | The same version everywhere |
| Same security rules as the API | The namespace refuses a pod that breaks them |
| No Alertmanager | GitHub issues already carry the alerts |

## Known limits

- **The history is lost with the cluster**, and after two days.
- The time to answer is estimated from the buckets of a histogram.
- Tried on Windows with older images that were already there (Prometheus 3.5.0, Grafana 12.1.1). The versions of the files run in CI.
- The error panels with a real live error are only proven by tests.
