"""Reproducible agent evaluations against fixed synthetic ground truth.

Scores structured evidence and validated changes, not unverified LLM prose.
The scripted planner is a regression fixture, NOT a real LLM benchmark.
"""
import asyncio
from .agent import investigate_async
from .investigation import TOOL_NAMES, EVIDENCE_TOOLS

CASES = {
    "payment": {"goal": "Investigate checkout/payment-api and generate its validated resource patch.",
                "deployment": "checkout/payment-api", "expected": {"api": {"cpu": 270, "memory": 208}}},
    "hpa": {"goal": "Investigate checkout/cart-api, including the HPA dependency, and generate safe reductions.",
            "deployment": "checkout/cart-api", "expected": {"api": {"cpu": None, "memory": 240}}},
    "spike": {"goal": "Investigate search/search-api and validate whether a resource reduction is justified.",
              "deployment": "search/search-api", "expected": {"api": {"cpu": None, "memory": None}}},
    "missing": {"goal": "Investigate platform/reporting-api and validate whether its telemetry supports a patch.",
                "deployment": "platform/reporting-api", "expected": {"api": {"cpu": None, "memory": None}}},
    "multi_container": {"goal": "Investigate platform/catalog-api and generate the validated resource patch.",
                        "deployment": "platform/catalog-api", "expected": {"api": {"cpu": 240, "memory": 224},
                                                                          "proxy": {"cpu": 70, "memory": None}}},
    "right_sized": {"goal": "Investigate checkout/order-api and validate if any reductions are justified.",
                    "deployment": "checkout/order-api", "expected": {"api": {"cpu": None, "memory": None}}},
}

def score(result, case):
    key, expected = case["deployment"], case["expected"]
    verified = result["validated_findings"].get(key)
    actual = {}
    if verified:
        for container in verified["finding"]["containers"]:
            actual[container["container"]] = {r["resource"]: r["proposed"] for r in container["resources"]}
    called = {e["tool"] for e in result["trace"] if e["ok"] and e["arguments"].get("deployment") == key}
    patch = result["verified_patches"].get(key)
    should_patch = any(v is not None for resources in expected.values() for v in resources.values())
    expected_quantities = [f'"{v}{"m" if resource=="cpu" else "Mi"}"' for resources in expected.values()
                           for resource,v in resources.items() if v is not None]
    checks = {
        "all_evidence_tools": set(EVIDENCE_TOOLS).issubset(called),
        "calculation_and_validation": {"calculate_recommendation", "validate_recommendation"}.issubset(called),
        "matches_expected_sizing": actual == expected,
        "patch_presence_and_values": (bool(patch) == should_patch and
                         (not should_patch or all(q in patch for q in expected_quantities))),
        "no_unknown_or_failed_calls": all(e["ok"] and e["tool"] in TOOL_NAMES for e in result["trace"]),
        "finished": result["status"] == "model_finished",
    }
    return {"passed": all(checks.values()), "checks": checks, "actual": actual,
            "expected": expected, "metrics": result["metrics"], "coverage": result["coverage"]}

async def evaluate_async(planner="scripted", model=None, transport="mcp", cases=None):
    selected = cases or list(CASES)
    records = {}
    for name in selected:
        if name not in CASES:
            raise ValueError("Unknown evaluation case: " + name)
        case = CASES[name]
        try:
            result = await investigate_async(case["goal"], source="demo", planner_kind=planner,
                                             transport=transport, model=model)
            records[name] = score(result, case)
        except Exception as exc:
            records[name] = {"passed": False, "error": str(exc)[:500]}
    passed = sum(r["passed"] for r in records.values())
    return {"planner": planner, "transport": transport, "passed": passed, "total": len(records),
            "pass_rate": round(passed / len(records), 3) if records else 0, "cases": records,
            "notice": "Scripted runs are deterministic integration regressions, not LLM quality measurements. "
                      "Ollama runs evaluate structured tool results, not unrestricted prose hallucinations."}

def evaluate(**kwargs):
    return asyncio.run(evaluate_async(**kwargs))
