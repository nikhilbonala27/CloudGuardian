from .analysis import report
from .demo import get_demo_snapshot

def snapshot(source="demo", **options):
    if source == "demo":
        return get_demo_snapshot()
    if source == "live":
        from .live import get_live_snapshot
        return get_live_snapshot(**options)
    raise ValueError("source must be demo or live")

def scan(source="demo", cpu_core_hour_price=None, memory_gib_hour_price=None, **options):
    return report(snapshot(source, **options), cpu_core_hour_price=cpu_core_hour_price,
                  memory_gib_hour_price=memory_gib_hour_price)
