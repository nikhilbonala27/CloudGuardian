"""Granular, session-scoped evidence tools. No eager analysis and no cluster writes.

The model may select tools and targets. It cannot supply resource values, alter
the policy, create its own patch, or bypass evidence/validation prerequisites.
"""
from dataclasses import asdict
import math
import statistics
from .analysis import analyze, percentile, Policy
from .models import Snapshot
from .demo import get_demo_snapshot

EVIDENCE_TOOLS = ("get_cpu_metrics", "get_memory_metrics", "get_hpa_config", "get_container_health")
TOOL_NAMES = ("list_deployments", *EVIDENCE_TOOLS, "calculate_recommendation",
              "validate_recommendation", "generate_yaml_patch")
DESCRIPTIONS = {
    "list_deployments": "Discover available namespace/name identifiers and replica counts. Call first.",
    "get_cpu_metrics": "Read per-container CPU request, limit, average, p95, peak, sample count and coverage in millicores. No recommendation yet.",
    "get_memory_metrics": "Read per-container memory request, limit, average, p95, peak and coverage in MiB. No recommendation yet.",
    "get_hpa_config": "Inspect HPA presence and utilization-based resource dependencies.",
    "get_container_health": "Check restarts, ready replicas, rollout warnings and historical CPU throttling.",
    "calculate_recommendation": "Run deterministic sizing for one workload after all four evidence tools have been called. This proposes but does not validate.",
    "validate_recommendation": "Recompute and verify the proposed reduction against the captured evidence and safety policy. Requires calculate_recommendation.",
    "generate_yaml_patch": "Return the exact request-only YAML draft after successful validation. Never modifies Kubernetes.",
}

def tool_schemas():
    schema = []
    for name in TOOL_NAMES:
        target = name != "list_deployments"
        schema.append({"type": "function", "function": {"name": name,
            "description": DESCRIPTIONS[name], "parameters": {
                "type": "object", "properties": {"deployment": {"type": "string",
                    "description": "Exact namespace/name returned by list_deployments"}} if target else {},
                "required": ["deployment"] if target else []}}})
    return schema

class DemoProvider:
    def __init__(self):
        self.snapshot = get_demo_snapshot()
    def fetch(self, deployment, metric):
        # Fixture data is available, but no recommendations have been calculated.
        pass

def create_provider(source):
    if source == "demo":
        return DemoProvider()
    if source == "live":
        from .live import create_live_provider
        return create_live_provider()
    raise ValueError("Unknown metric source.")

def metric_summary(metric):
    values = [v for v in metric.values if isinstance(v, (float, int)) and math.isfinite(v) and v >= 0]
    coverage = min(1., len(values) / metric.expected) if metric.expected else 0.
    return {"average": round(statistics.mean(values), 3) if values else None,
            "p95": round(percentile(values, .95), 3) if values else None,
            "peak": round(max(values), 3) if values else None,
            "samples": len(values), "expected": metric.expected, "coverage": round(coverage, 4),
            "incomplete_replicas": metric.missing_replicas}

class InvestigationTools:
    def __init__(self, source="demo", provider=None):
        self.provider = provider or create_provider(source)
        self.snapshot = self.provider.snapshot
        self.deployments = {d.key: d for d in self.snapshot.deployments}
        self.evidence = {k: set() for k in self.deployments}
        self.calculated = {}
        self.validated = {}
        self.discovered = False

    def _get(self, deployment):
        if not self.discovered:
            raise ValueError("Call list_deployments first.")
        if deployment not in self.deployments:
            raise ValueError("Unknown deployment. Use an exact namespace/name from list_deployments.")
        return self.deployments[deployment]

    def list_deployments(self):
        self.discovered = True
        return {"source": self.snapshot.source, "window_hours": self.snapshot.window_hours,
                "warnings": self.snapshot.warnings,
                "deployments": [{"deployment": d.key, "replicas": d.replicas,
                                 "containers": [c.name for c in d.containers]}
                                for d in self.deployments.values()]}

    def get_cpu_metrics(self, deployment):
        d = self._get(deployment)
        self.provider.fetch(deployment, "cpu")
        self.evidence[deployment].add("get_cpu_metrics")
        return {"deployment": deployment, "unit": "millicores", "containers": [
            {"container": c.name, "request": c.cpu_request_m, "limit": c.cpu_limit_m,
             **metric_summary(c.cpu)} for c in d.containers]}

    def get_memory_metrics(self, deployment):
        d = self._get(deployment)
        self.provider.fetch(deployment, "memory")
        self.evidence[deployment].add("get_memory_metrics")
        return {"deployment": deployment, "unit": "MiB", "containers": [
            {"container": c.name, "request": c.memory_request_mib, "limit": c.memory_limit_mib,
             **metric_summary(c.memory)} for c in d.containers]}

    def get_hpa_config(self, deployment):
        d = self._get(deployment)
        self.evidence[deployment].add("get_hpa_config")
        return {"deployment": deployment, "hpa_present": d.hpa_present,
                "utilization_based_resources": sorted(d.hpa_utilization),
                "note": "Changing a utilization-based resource request changes HPA's utilization denominator."}

    def get_container_health(self, deployment):
        d = self._get(deployment)
        self.provider.fetch(deployment, "throttling")
        self.evidence[deployment].add("get_container_health")
        return {"deployment": deployment, "replicas": d.replicas, "ready_replicas": d.ready_replicas,
                "notes": d.notes, "containers": [{"container": c.name, "restarted": c.restarted,
                    "throttling_ratio": metric_summary(c.throttling)} for c in d.containers]}

    def _finding(self, deployment):
        d = self._get(deployment)
        missing = sorted(set(EVIDENCE_TOOLS) - self.evidence[deployment])
        if missing:
            raise ValueError("Evidence required before sizing: " + ", ".join(missing))
        snap = Snapshot(self.snapshot.source, self.snapshot.window_hours, [d], self.snapshot.warnings)
        return analyze(snap, Policy())[0]

    @staticmethod
    def _without_patch(finding):
        result = asdict(finding)
        result.pop("patch")
        return result

    def calculate_recommendation(self, deployment):
        finding = self._finding(deployment)
        self.calculated[deployment] = finding
        # Recalculation requires fresh validation; no old patch permission.
        self.validated.pop(deployment, None)
        return {"deployment": deployment, "validation": "pending",
                "finding": self._without_patch(finding)}

    def validate_recommendation(self, deployment):
        if deployment not in self.calculated:
            raise ValueError("Call calculate_recommendation for this deployment first.")
        current = self._finding(deployment)
        if current != self.calculated[deployment]:
            self.validated.pop(deployment, None)
            raise ValueError("Captured finding changed; recalculate before validating.")
        # Independent structural invariants: no increases, no HPA-protected
        # dimensions, and a draft only when at least one verified decrease exists.
        d = self._get(deployment)
        changes = []
        originals = {c.name: c for c in d.containers}
        for container in current.containers:
            original = originals[container.container]
            for r in container.resources:
                if r.proposed is None:
                    continue
                request = original.cpu_request_m if r.resource == "cpu" else original.memory_request_mib
                if (r.status != "opportunity" or request is None or not 0 < r.proposed < request
                        or r.resource in d.hpa_utilization or original.restarted):
                    raise RuntimeError("Recommendation invariant failed; no draft allowed.")
                changes.append({"container": container.container, "resource": r.resource,
                                "request": request, "proposed": r.proposed})
        if bool(changes) != bool(current.patch):
            raise RuntimeError("Recommendation/patch mismatch; no draft allowed.")
        self.validated[deployment] = current
        return {"deployment": deployment, "validation": "passed", "changes": changes,
                "patch_available": bool(changes), "finding": self._without_patch(current),
                "notice": "Captured evidence and policy verified; this is not production approval."}

    def generate_yaml_patch(self, deployment):
        if deployment not in self.validated:
            raise ValueError("Call validate_recommendation for this deployment first.")
        finding = self._finding(deployment)
        if finding != self.validated[deployment]:
            self.validated.pop(deployment, None)
            raise ValueError("Captured finding changed; revalidate before generating a draft.")
        return {"deployment": deployment, "patch": finding.patch,
                "notice": "Validated request-only draft; no cluster change. Human review required."}

    def dispatch(self, name, arguments):
        if name not in TOOL_NAMES or not isinstance(arguments, dict):
            raise ValueError("Unknown or disallowed tool.")
        expected = set() if name == "list_deployments" else {"deployment"}
        if set(arguments) != expected or (expected and not isinstance(arguments["deployment"], str)):
            raise ValueError("Unexpected tool arguments. No policy, size, command or patch inputs are accepted.")
        return getattr(self, name)(**arguments)
