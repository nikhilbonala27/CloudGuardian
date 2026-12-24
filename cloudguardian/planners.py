"""Local Ollama model and a transparent scripted fixture for offline evaluation."""
import asyncio
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from .investigation import EVIDENCE_TOOLS

class TransientModelError(RuntimeError):
    pass

class OllamaPlanner:
    kind = "ollama"

    def __init__(self, model=None):
        self.retries = 0
        self.model = model or os.getenv("CG_OLLAMA_MODEL", "qwen2.5:7b")
        self.url = os.getenv("CG_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
        parsed = urllib.parse.urlparse(self.url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("CG_OLLAMA_URL must be a valid HTTP(S) URL.")

    def _chat(self, messages, schemas):
        body = {"model": self.model, "messages": messages, "stream": False,
                "options": {"temperature": 0, "num_predict": 1500}}
        if schemas:
            body["tools"] = schemas
        request = urllib.request.Request(self.url + "/api/chat", data=json.dumps(body).encode(),
                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=180) as result:
                message = json.load(result)["message"]
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 502, 503, 504):
                raise TransientModelError(f"Ollama temporarily unavailable (HTTP {exc.code}).") from exc
            # Local model may not be installed or support tools.
            raise RuntimeError(f"Ollama returned HTTP {exc.code}. Check ollama list and use a tool-capable model.") from exc
        except (TimeoutError, urllib.error.URLError) as exc:
            raise TransientModelError("Ollama connection failed or timed out.") from exc
        except (OSError, KeyError, ValueError) as exc:
            raise RuntimeError("Could not read the Ollama response. Start Ollama and check the configured model/URL.") from exc
        if not isinstance(message, dict):
            raise ValueError("Invalid model message.")
        return message

    async def respond(self, messages, schemas):
        for attempt in range(2):
            try:
                return await asyncio.to_thread(self._chat, messages, schemas)
            except TransientModelError:
                if attempt == 1:
                    raise
                self.retries += 1
                await asyncio.sleep(.35)

def _call(name, deployment=None):
    return {"function": {"name": name, "arguments": {} if deployment is None else {"deployment": deployment}}}

class ScriptedPlanner:
    """NOT an LLM. Predictable tool-call fixture for demos and regression tests.

    It only reads the observations returned in the messages, never the provider
    or the expected result. Exact named deployment or namespace in goal narrows
    scope; otherwise it investigates the complete available inventory.
    """
    kind = "scripted"
    model = "scripted-fixture"

    def __init__(self, goal):
        self.goal = goal.lower()

    async def respond(self, messages, schemas):
        if not schemas:
            return {"role": "assistant", "content": "Discover workloads; inspect CPU, memory, HPA and health; calculate and validate each proposal; request available drafts."}
        observations = {}
        inventory = None
        for message in messages:
            if message.get("role") != "tool":
                continue
            try:
                result = json.loads(message["content"])
            except (KeyError, ValueError):
                continue
            if "error" in result:
                continue
            name = message.get("tool_name")
            if name == "list_deployments":
                inventory = result
            elif "deployment" in result:
                observations[(name, result["deployment"])] = result
        if inventory is None:
            calls = [_call("list_deployments")]
        else:
            all_keys = [d["deployment"] for d in inventory["deployments"]]
            exact = [k for k in all_keys if k.lower() in self.goal or re.search(
                r"(?<![\w-])" + re.escape(k.split("/", 1)[1].lower()) + r"(?![\w-])", self.goal)]
            namespaces = [k for k in all_keys if re.search(
                r"(?<![\w-])" + re.escape(k.split("/", 1)[0].lower()) + r"(?![\w-])", self.goal)]
            keys = exact or namespaces or all_keys
            calls = [_call(name, k) for k in keys for name in EVIDENCE_TOOLS
                     if (name, k) not in observations]
            if not calls:
                calls = [_call("calculate_recommendation", k) for k in keys
                         if ("calculate_recommendation", k) not in observations]
            if not calls:
                calls = [_call("validate_recommendation", k) for k in keys
                         if ("validate_recommendation", k) not in observations]
            if not calls:
                calls = [_call("generate_yaml_patch", k) for k in keys
                         if observations[("validate_recommendation", k)]["patch_available"]
                         and ("generate_yaml_patch", k) not in observations]
            if not calls:
                findings = [observations[("validate_recommendation", k)] for k in keys]
                eligible = sum(f["patch_available"] for f in findings)
                cpu = sum(f["finding"]["cpu_savings_m"] for f in findings)
                memory = sum(f["finding"]["memory_savings_mib"] for f in findings)
                return {"role": "assistant", "content":
                        f"Scripted workflow demo: investigated {len(keys)} deployment(s), "
                        f"validated {eligible} workload(s) with request reductions. "
                        f"Total requested capacity reduction: {cpu / 1000:.3f} CPU cores and "
                        f"{memory / 1024:.3f} GiB. See the evidence and validated drafts below. "
                        "No cluster changes were made."}
        return {"role": "assistant", "content": "", "tool_calls": calls[:12]}
