import argparse
import json
import sys
from pathlib import Path
from .service import scan

def print_report(result):
    print(f"CloudGuardian | {result['source'].upper()} | {result['window_hours']:g}h")
    for warning in result["warnings"]:
        print(f"  NOTE: {warning}")
    s = result["summary"]
    print(f"\n{ s['deployments']} deployments | {s['opportunities']} with opportunities")
    print(f"Requested capacity reduction: {s['cpu_savings_cores']} CPU cores / {s['memory_savings_gib']} GiB\n")
    for d in result["deployments"]:
        print(f"{d['namespace']}/{d['name']} ({d['replicas']} replicas)")
        for c in d["containers"]:
            for r in c["resources"]:
                units = "m" if r["resource"] == "cpu" else "Mi"
                req = "unset" if r["request"] is None else f"{r['request']:g}{units}"
                peak = "unknown" if r["peak"] is None else f"{r['peak']:.1f}{units}"
                change = f" -> {r['proposed']}{units}" if r["proposed"] is not None else ""
                print(f"  {c['container']} {r['resource']}: {req}{change} | peak {peak} | {r['status']}")
                print("    " + " ".join(r["reasons"]))
    if "illustrative_monthly_capacity_value_usd" in s:
        print(f"\nIllustrative monthly capacity value: USD {s['illustrative_monthly_capacity_value_usd']:.2f} (not invoice savings)")

def export(result, directory):
    path = Path(directory)
    path.mkdir(parents=True, exist_ok=True)
    (path / "report.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    # Store drafts in a fresh per-run subdirectory to avoid stale patch suggestions.
    from datetime import datetime, timezone
    folder = path / ("patches-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"))
    folder.mkdir()
    for d in result["deployments"]:
        if d["patch"]:
            filename = f"{d['namespace']}__{d['name']}.yaml"
            if "/" in filename or "\\" in filename or ".." in filename:
                raise ValueError("Unexpected Kubernetes name in patch filename.")
            (folder / filename).write_text(d["patch"], encoding="utf-8")
    print(f"\nSaved report and draft patches to {path.resolve()}", file=sys.stderr)

def main(argv=None):
    parser = argparse.ArgumentParser(prog="cloudguardian", description="Read-only Kubernetes rightsizing advisor")
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("scan", help="Analyze synthetic or actual cluster metrics")
    s.add_argument("--source", choices=["demo", "live"], default="demo")
    s.add_argument("--namespace")
    s.add_argument("--context")
    s.add_argument("--window-hours", type=float)
    s.add_argument("--output", help="Export JSON report and draft YAML patches into a directory")
    s.add_argument("--json", action="store_true")
    s.add_argument("--cpu-core-hour-price", type=float)
    s.add_argument("--memory-gib-hour-price", type=float)
    a = sub.add_parser("ask", help="Ask an optional local Ollama model to use CloudGuardian tools")
    a.add_argument("question")
    a.add_argument("--source", choices=["demo", "live"], default="demo")
    a.add_argument("--model")
    i = sub.add_parser("investigate", help="Run an autonomous LangGraph investigation")
    i.add_argument("goal")
    i.add_argument("--source", choices=["demo", "live"], default="demo")
    i.add_argument("--planner", choices=["ollama", "scripted"], default="ollama")
    i.add_argument("--model")
    i.add_argument("--transport", choices=["mcp", "direct"], default="mcp")
    i.add_argument("--output", help="Write full investigation JSON (a file path)")
    e = sub.add_parser("eval", help="Evaluate the agent against synthetic ground truth")
    e.add_argument("--planner", choices=["scripted", "ollama"], default="scripted")
    e.add_argument("--model")
    e.add_argument("--transport", choices=["mcp", "direct"], default="mcp")
    e.add_argument("--case", action="append", help="Run only this scenario; repeat for multiple")
    e.add_argument("--output", help="Write evaluation JSON (a file path)")
    w = sub.add_parser("serve", help="Run local API and dashboard (install web extra)")
    w.add_argument("--port", type=int, default=8000)

    args = parser.parse_args(argv)
    try:
        if args.command == "scan":
            result = scan(args.source, args.cpu_core_hour_price, args.memory_gib_hour_price,
                          namespace=args.namespace, context=args.context, window_hours=args.window_hours)
            if args.json:
                print(json.dumps(result, indent=2))
            else:
                print_report(result)
            if args.output:
                export(result, args.output)
        elif args.command == "ask":
            from .agent import ask
            answer = ask(args.question, args.source, args.model)
            print(json.dumps(answer, indent=2))
        elif args.command in ("investigate", "eval"):
            if args.command == "investigate":
                from .agent import investigate
                result = investigate(args.goal, source=args.source, planner_kind=args.planner,
                                     model=args.model, transport=args.transport)
            else:
                from .evaluation import evaluate
                result = evaluate(planner=args.planner, model=args.model, transport=args.transport, cases=args.case)
            output = json.dumps(result, indent=2)
            print(output)
            if args.output:
                path = Path(args.output)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(output, encoding="utf-8")
            if args.command == "eval" and result["passed"] != result["total"]:
                return 1
            if args.command == "investigate" and result["status"] != "model_finished":
                return 1
        else:
            try:
                import uvicorn
            except ImportError:
                parser.error('Web dependency missing. Run python -m pip install -e ".[web]"')
            uvicorn.run("cloudguardian.api:app", host="127.0.0.1", port=args.port)
        return 0
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"CloudGuardian: {exc}", file=sys.stderr)
        return 1
