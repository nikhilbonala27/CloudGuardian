"""Deterministic recommendation engine.

Only resource requests are changed. Limits, HPA configuration, replica count and
cluster state are untouched. Patches are drafts, not an application workflow.
"""
import json
import math
import statistics
from dataclasses import dataclass
from .models import ContainerFinding, DeploymentFinding, ResourceFinding, Snapshot

@dataclass(frozen=True)
class Policy:
    minimum_window_hours: float = 6
    minimum_samples: int = 24
    minimum_coverage: float = 0.80
    minimum_reduction: float = 0.20
    max_cpu_throttling: float = 0.05
    cpu_floor_m: int = 50
    memory_floor_mib: int = 64

def percentile(values, q):
    ordered = sorted(values)
    pos = (len(ordered) - 1) * q
    lower = int(pos)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (pos - lower)

def _valid(metric):
    return [v for v in metric.values if isinstance(v, (int, float))
            and math.isfinite(v) and v >= 0]

def _resource(dep, c, resource, window_hours, policy):
    cpu = resource == "cpu"
    metric = c.cpu if cpu else c.memory
    request = c.cpu_request_m if cpu else c.memory_request_mib
    limit = c.cpu_limit_m if cpu else c.memory_limit_mib
    vals = _valid(metric)
    coverage = min(1.0, len(vals) / metric.expected) if metric.expected else 0.0
    avg, p95, peak = (statistics.mean(vals), percentile(vals, .95), max(vals)) if vals else (None, None, None)
    reasons = []
    if request is None or request <= 0:
        reasons.append("No positive explicit resource request; automatic sizing is out of scope.")
    if window_hours < policy.minimum_window_hours:
        reasons.append(f"At least {policy.minimum_window_hours:g} hours of observations required.")
    if len(vals) < policy.minimum_samples or coverage < policy.minimum_coverage or metric.missing_replicas:
        reasons.append("Insufficient telemetry coverage across current replicas.")
    if dep.replicas < 1 or dep.ready_replicas != dep.replicas:
        reasons.append("Deployment is not fully ready at its declared replica count.")
    if resource in dep.hpa_utilization:
        reasons.append("HPA uses utilization of this resource; changing its request changes utilization-based scaling.")
    if c.restarted:
        reasons.append("A current container has restarted; review stability and OOM history first.")
    if cpu:
        throttle = _valid(c.throttling)
        throttle_coverage = len(throttle) / c.throttling.expected if c.throttling.expected else 0
        if (len(throttle) < policy.minimum_samples or
            throttle_coverage < policy.minimum_coverage or c.throttling.missing_replicas):
            reasons.append("CPU throttling telemetry is incomplete.")
        elif max(throttle) > policy.max_cpu_throttling:
            reasons.append("Observed CPU throttling exceeds policy; investigate before rightsizing.")
    if limit is not None and request is not None and limit < request:
        reasons.append("Resource limit is below request; inspect the configuration.")
    proposed = None
    status = "review" if reasons else "right-sized"
    if not reasons:
        # Peak matters in addition to p95; memory reduction is deliberately conservative.
        if cpu:
            target = max(policy.cpu_floor_m, p95 * 1.5, peak * 1.3)
            candidate = int(math.ceil(target / 10) * 10)
        else:
            target = max(policy.memory_floor_mib, p95 * 1.35, peak * 1.25)
            candidate = int(math.ceil(target / 16) * 16)
        if candidate <= request * (1 - policy.minimum_reduction) and candidate < request:
            proposed = candidate
            status = "opportunity"
            reasons.append("Peak and p95 headroom fit within a meaningfully smaller request.")
        elif candidate > request:
            status = "review"
            reasons.append("Observed peak or required headroom exceeds the current request; no reduction proposed.")
        else:
            reasons.append("Available headroom does not justify a meaningful reduction.")
    return ResourceFinding(resource, request, limit, avg, p95, peak, coverage, proposed, status, reasons)

def render_patch(dep, container_findings):
    # JSON-quoted scalars are valid YAML; names are never executable or sourced from an LLM.
    edits = []
    for c in container_findings:
        requests = {}
        for f in c.resources:
            if f.proposed is not None:
                requests[f.resource] = f"{f.proposed}{'m' if f.resource == 'cpu' else 'Mi'}"
        if requests:
            edits.append((c.container, requests))
    if not edits:
        return None
    lines = ["apiVersion: apps/v1", "kind: Deployment", "metadata:",
             f"  name: {json.dumps(dep.name)}", f"  namespace: {json.dumps(dep.namespace)}",
             "spec:", "  template:", "    spec:", "      containers:"]
    for name, requests in edits:
        lines.extend([f"        - name: {json.dumps(name)}", "          resources:", "            requests:"])
        for resource, quantity in requests.items():
            lines.append(f"              {resource}: {json.dumps(quantity)}")
    return "\n".join(lines) + "\n"

def analyze(snapshot: Snapshot, policy=Policy()):
    findings = []
    for dep in snapshot.deployments:
        containers = []
        cpu_savings = mem_savings = 0.0
        for c in dep.containers:
            resources = [_resource(dep, c, resource, snapshot.window_hours, policy)
                         for resource in ("cpu", "memory")]
            containers.append(ContainerFinding(c.name, resources))
            for f in resources:
                if f.proposed is not None:
                    savings = (f.request - f.proposed) * dep.replicas
                    if f.resource == "cpu":
                        cpu_savings += savings
                    else:
                        mem_savings += savings
        findings.append(DeploymentFinding(dep.namespace, dep.name, dep.replicas, containers,
                                          render_patch(dep, containers), cpu_savings, mem_savings,
                                          dep.hpa_present, dep.notes))
    return findings

def report(snapshot, policy=Policy(), cpu_core_hour_price=None, memory_gib_hour_price=None):
    from dataclasses import asdict
    findings = analyze(snapshot, policy)
    cpu = sum(f.cpu_savings_m for f in findings)
    memory = sum(f.memory_savings_mib for f in findings)
    summary = {"deployments": len(findings), "opportunities": sum(bool(f.patch) for f in findings),
               "cpu_savings_cores": round(cpu / 1000, 3), "memory_savings_gib": round(memory / 1024, 3)}
    if cpu_core_hour_price is not None or memory_gib_hour_price is not None:
        rates = [x for x in (cpu_core_hour_price, memory_gib_hour_price) if x is not None]
        if any(x < 0 or not math.isfinite(x) for x in rates):
            raise ValueError("Cost rates must be finite and non-negative.")
        # Request capacity value is not necessarily a cloud bill reduction.
        summary["illustrative_monthly_capacity_value_usd"] = round(
            730 * (cpu / 1000 * (cpu_core_hour_price or 0) + memory / 1024 * (memory_gib_hour_price or 0)), 2)
    return {"source": snapshot.source, "window_hours": snapshot.window_hours,
            "warnings": snapshot.warnings, "policy": asdict(policy), "summary": summary,
            "deployments": [asdict(f) for f in findings]}
