"""Read-only kubectl inventory + Prometheus range queries.

No use of kubectl apply, patch, exec, delete, or cluster mutation APIs.
"""
import json
import math
import os
import re
import subprocess
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from .models import Container, Deployment, Metric, Snapshot
from .quantities import cpu_m, memory_mib

class LiveError(RuntimeError):
    pass

def _inventory(resource, namespace, context):
    args = ["kubectl"]
    if context:
        args.extend(["--context", context])
    args.extend(["get", resource, "-n", namespace] if namespace else
                ["get", resource, "--all-namespaces"])
    args.extend(["-o", "json", "--request-timeout=30s"])
    try:
        result = subprocess.run(args, capture_output=True, text=True, check=True, timeout=40)
        return json.loads(result.stdout)["items"]
    except FileNotFoundError as exc:
        raise LiveError("kubectl was not found. Install it or use the demo source.") from exc
    except subprocess.CalledProcessError as exc:
        raise LiveError(f"Unable to read {resource}: {exc.stderr.strip()[:400]}") from exc
    except (subprocess.TimeoutExpired, json.JSONDecodeError, KeyError) as exc:
        raise LiveError(f"Unable to read {resource}: invalid response or timeout.") from exc

def _owner(obj, kind):
    for owner in obj.get("metadata", {}).get("ownerReferences", []):
        if owner.get("kind") == kind and owner.get("controller", False):
            return owner.get("uid")
    return None

def _hpa_resources(hpa):
    # v2 metrics + v1 CPU target (for older clusters).
    out = set()
    spec = hpa.get("spec", {})
    if spec.get("targetCPUUtilizationPercentage") is not None:
        out.add("cpu")
    for metric in spec.get("metrics", []):
        data = metric.get("resource") if metric.get("type") == "Resource" else (
            metric.get("containerResource") if metric.get("type") == "ContainerResource" else None)
        if data and data.get("target", {}).get("type") == "Utilization":
            out.add(data.get("name"))
    return out

def _quote(text):
    return json.dumps(text)

class Prometheus:
    def __init__(self, base_url, timeout=20):
        parsed = urllib.parse.urlparse(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("CG_PROMETHEUS_URL must be an HTTP(S) URL.")
        self.base = base_url.rstrip("/")
        self.timeout = timeout

    def range(self, query, start, end, step):
        params = urllib.parse.urlencode({"query": query, "start": start, "end": end, "step": step})
        req = urllib.request.Request(f"{self.base}/api/v1/query_range?{params}")
        token = os.getenv("CG_PROMETHEUS_TOKEN")
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as response:
                data = json.load(response)
            if data.get("status") != "success" or data["data"]["resultType"] != "matrix":
                raise LiveError("Unexpected Prometheus range response.")
            return data["data"]["result"]
        except Exception as exc:
            if isinstance(exc, LiveError):
                raise
            raise LiveError(f"Prometheus query failed ({type(exc).__name__}). Check the URL, port-forward and metric availability.") from exc

def _metric(prom, query, pods, start, end, step, factor=1):
    results = prom.range(query, start, end, step)
    # Queries explicitly max by (pod); one finite nonnegative value per pod/time.
    per_pod = defaultdict(dict)
    for series in results:
        pod = series.get("metric", {}).get("pod")
        if pod not in pods:
            continue
        for timestamp, raw in series.get("values", []):
            try:
                v = float(raw) * factor
                ts = float(timestamp)
            except (ValueError, TypeError):
                continue
            if math.isfinite(v) and v >= 0 and start <= ts <= end:
                per_pod[pod][ts] = max(v, per_pod[pod].get(ts, 0))
    expected_per_pod = (end - start) // step + 1
    per_pod_coverage = [len(per_pod[p]) / expected_per_pod for p in pods]
    return Metric([value for p in pods for value in per_pod[p].values()],
                  expected_per_pod * len(pods), sum(c < 0.8 for c in per_pod_coverage))

def create_live_provider(window_hours=None, namespace=None, context=None):
    hours = float(window_hours if window_hours is not None else os.getenv("CG_WINDOW_HOURS", "24"))
    if not math.isfinite(hours) or not 0.25 <= hours <= 168:
        raise ValueError("Observation window must be between 0.25 and 168 hours.")
    step = int(os.getenv("CG_STEP_SECONDS", "300"))
    if not 30 <= step <= 1800:
        raise ValueError("CG_STEP_SECONDS must be between 30 and 1800.")
    limit = int(os.getenv("CG_MAX_DEPLOYMENTS", "25"))
    if not 1 <= limit <= 100:
        raise ValueError("CG_MAX_DEPLOYMENTS must be between 1 and 100.")
    namespace = namespace or os.getenv("CG_NAMESPACE")
    context = context or os.getenv("CG_KUBE_CONTEXT")
    prom = Prometheus(os.getenv("CG_PROMETHEUS_URL", "http://127.0.0.1:9090"))
    # Inventory requests are deliberately hard-coded to four read-only resources.
    deployments = _inventory("deployments", namespace, context)
    replicasets = _inventory("replicasets", namespace, context)
    pods = _inventory("pods", namespace, context)
    hpas = _inventory("horizontalpodautoscalers", namespace, context)
    # UID ownership avoids incorrectly mixing services with overlapping label selectors.
    rs_owners = {rs["metadata"]["uid"]: _owner(rs, "Deployment") for rs in replicasets}
    pods_by_deployment = defaultdict(list)
    for pod in pods:
        deployment_uid = rs_owners.get(_owner(pod, "ReplicaSet"))
        if deployment_uid and pod.get("metadata", {}).get("deletionTimestamp") is None:
            pods_by_deployment[deployment_uid].append(pod)
    hpa_map = defaultdict(list)
    for hpa in hpas:
        target = hpa.get("spec", {}).get("scaleTargetRef", {})
        if target.get("kind") == "Deployment":
            hpa_map[(hpa["metadata"]["namespace"], target.get("name"))].append(hpa)
    end = int(time.time()) // step * step
    start = end - int(hours * 3600) // step * step
    warnings = ["Live scan covers current pod identities only. Rollouts and replacements reduce coverage.",
                "Request reductions are not guaranteed cloud-bill savings. Review workload SLOs and seasonality."]
    selected = sorted(deployments, key=lambda d: (d["metadata"]["namespace"], d["metadata"]["name"]))
    if len(selected) > limit:
        warnings.append(f"Scan limited to the first {limit} deployments; narrow CG_NAMESPACE or adjust CG_MAX_DEPLOYMENTS.")
    output = []
    pod_names = {}
    for obj in selected[:limit]:
        metadata, spec, status = obj["metadata"], obj["spec"], obj.get("status", {})
        ns, name = metadata["namespace"], metadata["name"]
        owned = pods_by_deployment[metadata["uid"]]
        names = [p["metadata"]["name"] for p in owned]
        pod_names[f"{ns}/{name}"] = names
        replicas = int(spec.get("replicas", 1))
        ready = int(status.get("readyReplicas", 0))
        notes = []
        if (len(owned) != replicas or status.get("observedGeneration", -1) < metadata.get("generation", 0)
                or any(p.get("status", {}).get("phase") != "Running" for p in owned)
                or status.get("updatedReplicas", 0) != replicas):
            ready = -1  # In-progress rollouts block recommendations even if ready count looks equal.
            notes.append("Active rollout or incomplete current pod inventory.")
        matching_hpas = hpa_map[(ns, name)]
        target_resources = set().union(*[_hpa_resources(hpa) for hpa in matching_hpas]) if matching_hpas else set()
        containers = []
        for raw in spec["template"]["spec"].get("containers", []):
            cname = raw["name"]
            resources = raw.get("resources", {})
            requests, limits = resources.get("requests", {}), resources.get("limits", {})
            restarted = any(s.get("restartCount", 0) > 0 or
                            s.get("lastState", {}).get("terminated", {}).get("reason") == "OOMKilled"
                            for p in owned for s in p.get("status", {}).get("containerStatuses", [])
                            if s.get("name") == cname)
            # Admission defaults or VPA may change actual pod resources; reject mismatches.
            pod_specs = [next((c for c in p.get("spec", {}).get("containers", []) if c["name"] == cname), None)
                         for p in owned]
            try:
                c = Container(cname, cpu_m(requests.get("cpu")), memory_mib(requests.get("memory")),
                              cpu_m(limits.get("cpu")), memory_mib(limits.get("memory")), restarted=restarted)
                for ps in pod_specs:
                    if ps is None:
                        raise ValueError("Container missing from an owned pod.")
                    pr = ps.get("resources", {}).get("requests", {})
                    pl = ps.get("resources", {}).get("limits", {})
                    if (cpu_m(pr.get("cpu")), memory_mib(pr.get("memory")), cpu_m(pl.get("cpu")), memory_mib(pl.get("memory"))) != (c.cpu_request_m, c.memory_request_mib, c.cpu_limit_m, c.memory_limit_mib):
                        ready = -1
                        notes.append(f"{cname}: actual pod resources differ from the deployment template.")
                        break
            except ValueError as exc:
                notes.append(f"{cname}: unsupported resource configuration ({exc}).")
                c = Container(cname, None, None, None, None)
            containers.append(c)
        output.append(Deployment(ns, name, replicas, containers, target_resources, bool(matching_hpas), notes, ready))
    return LiveProvider(Snapshot("live", hours, output, warnings), pod_names, prom, start, end, step)


class LiveProvider:
    """Inventory is captured once; Prometheus is queried only by requested metric."""
    def __init__(self, snapshot, pod_names, prom, start, end, step):
        self.snapshot = snapshot
        self.pod_names = pod_names
        self.prom = prom
        self.start, self.end, self.step = start, end, step
        self.loaded = set()
        self.deployments = {d.key: d for d in snapshot.deployments}

    def fetch(self, deployment, metric):
        if metric not in ("cpu", "memory", "throttling"):
            raise ValueError("Unknown metric.")
        key = (deployment, metric)
        if key in self.loaded:
            return
        d = self.deployments[deployment]
        names = self.pod_names[deployment]
        if names:
            pod_regex = "^(?:" + "|".join(re.escape(n) for n in names) + ")$"
            for c in d.containers:
                labels = f'namespace={_quote(d.namespace)},pod=~{_quote(pod_regex)},container={_quote(c.name)}'
                expressions = {
                    "cpu": (f"max by (pod) (rate(container_cpu_usage_seconds_total{{{labels}}}[5m]))", 1000),
                    "memory": (f"max by (pod) (container_memory_working_set_bytes{{{labels}}})", 1 / 1024**2),
                    "throttling": (f"max by (pod) (rate(container_cpu_cfs_throttled_periods_total{{{labels}}}[5m]) / rate(container_cpu_cfs_periods_total{{{labels}}}[5m]))", 1),
                }
                expr, factor = expressions[metric]
                try:
                    setattr(c, metric, _metric(self.prom, expr, names, self.start, self.end, self.step, factor))
                except LiveError as exc:
                    d.notes.append(f"{c.name}/{metric}: {exc}")
        self.loaded.add(key)

def get_live_snapshot(window_hours=None, namespace=None, context=None):
    """Traditional scan eagerly fetches every metric; agent mode is lazy."""
    provider = create_live_provider(window_hours, namespace, context)
    for deployment in provider.snapshot.deployments:
        for metric in ("cpu", "memory", "throttling"):
            provider.fetch(deployment.key, metric)
    return provider.snapshot
