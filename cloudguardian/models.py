from dataclasses import dataclass, field, asdict
from typing import Optional

@dataclass
class Metric:
    values: list[float] = field(default_factory=list)
    expected: int = 0
    # Every current replica must have data; missing replicas cannot be averaged away.
    missing_replicas: int = 0

    @property
    def coverage(self) -> float:
        return min(1.0, len(self.values) / self.expected) if self.expected else 0.0

@dataclass
class Container:
    name: str
    cpu_request_m: Optional[float]
    memory_request_mib: Optional[float]
    cpu_limit_m: Optional[float]
    memory_limit_mib: Optional[float]
    cpu: Metric = field(default_factory=Metric)
    memory: Metric = field(default_factory=Metric)
    throttling: Metric = field(default_factory=Metric)
    restarted: bool = False

@dataclass
class Deployment:
    namespace: str
    name: str
    replicas: int
    containers: list[Container]
    hpa_utilization: set[str] = field(default_factory=set)
    hpa_present: bool = False
    notes: list[str] = field(default_factory=list)
    ready_replicas: Optional[int] = None

    @property
    def key(self) -> str:
        return f"{self.namespace}/{self.name}"

@dataclass
class Snapshot:
    source: str
    window_hours: float
    deployments: list[Deployment]
    warnings: list[str] = field(default_factory=list)

@dataclass
class ResourceFinding:
    resource: str
    request: Optional[float]
    limit: Optional[float]
    average: Optional[float]
    p95: Optional[float]
    peak: Optional[float]
    coverage: float
    proposed: Optional[int]
    status: str
    reasons: list[str]

@dataclass
class ContainerFinding:
    container: str
    resources: list[ResourceFinding]

@dataclass
class DeploymentFinding:
    namespace: str
    name: str
    replicas: int
    containers: list[ContainerFinding]
    patch: Optional[str]
    cpu_savings_m: float
    memory_savings_mib: float
    hpa_present: bool
    notes: list[str]

    @property
    def key(self) -> str:
        return f"{self.namespace}/{self.name}"

def to_dict(value):
    return asdict(value)
