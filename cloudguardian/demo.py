"""Reproducible synthetic telemetry. No cluster, credentials, or internet needed."""
import math
from .models import Container, Deployment, Metric, Snapshot

def series(base, variation, spikes=(), count=288):
    values = [round(base + variation * (0.5 + 0.5 * math.sin(i * 0.24)), 3)
              for i in range(count)]
    for index, value in spikes:
        if index < count:
            values[index] = value
    return Metric(values, count)

def sample(name, cpu_request, mem_request, cpu_base, cpu_var, mem_base, mem_var,
           cpu_spikes=(), mem_spikes=(), throttling=0.002, restarted=False,
           missing=False):
    cpu = series(cpu_base, cpu_var, cpu_spikes)
    mem = series(mem_base, mem_var, mem_spikes)
    throttle = series(throttling, 0)
    if missing:
        cpu = Metric(cpu.values[:25], 288, 1)
        mem = Metric(mem.values[:25], 288, 1)
    return Container(name, cpu_request, mem_request, cpu_request * 2,
                     mem_request * 2, cpu, mem, throttle, restarted)

def get_demo_snapshot():
    return Snapshot("demo", 24, [
        Deployment("checkout", "payment-api", 3, [
            sample("api", 1000, 512, 90, 90, 105, 45, cpu_spikes=[(120, 205)])
        ], ready_replicas=3),
        Deployment("checkout", "order-api", 2, [
            sample("api", 500, 256, 270, 130, 145, 57)
        ], ready_replicas=2),
        Deployment("messaging", "notification-worker", 2, [
            sample("worker", 400, 1024, 105, 95, 175, 55, mem_spikes=[(99, 290)])
        ], ready_replicas=2),
        Deployment("search", "search-api", 4, [
            sample("api", 1000, 512, 80, 80, 280, 80, cpu_spikes=[(133, 930)])
        ], ready_replicas=4, notes=["Synthetic burst workload."]),
        Deployment("checkout", "cart-api", 3, [
            sample("api", 800, 384, 90, 80, 120, 50)
        ], hpa_present=True, hpa_utilization={"cpu"}, ready_replicas=3),
        Deployment("platform", "reporting-api", 1, [
            sample("api", 800, 768, 70, 50, 90, 50, restarted=True, missing=True)
        ], ready_replicas=1, notes=["Incomplete telemetry and a recorded restart."]),
        Deployment("platform", "catalog-api", 2, [
            sample("api", 600, 384, 75, 80, 100, 65),
            sample("proxy", 200, 128, 25, 20, 60, 12)
        ], ready_replicas=2),
    ], ["Synthetic 24-hour fixture; never use its recommendations on a real cluster."])
