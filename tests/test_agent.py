import importlib.util
import unittest
from cloudguardian.investigation import InvestigationTools, EVIDENCE_TOOLS
from cloudguardian.agent import investigate
from cloudguardian.evaluation import evaluate

class EvidenceGateTests(unittest.TestCase):
    def setUp(self):
        self.tools = InvestigationTools()
        self.key = "checkout/payment-api"

    def test_discover_first(self):
        with self.assertRaises(ValueError):
            self.tools.get_cpu_metrics(self.key)

    def test_calculation_requires_evidence(self):
        self.tools.list_deployments()
        self.tools.get_cpu_metrics(self.key)
        with self.assertRaisesRegex(ValueError, "Evidence required"):
            self.tools.calculate_recommendation(self.key)
        self.assertEqual(self.tools.calculated, {})

    def test_patch_requires_validation(self):
        self.tools.list_deployments()
        for name in EVIDENCE_TOOLS:
            self.tools.dispatch(name, {"deployment": self.key})
        proposed = self.tools.calculate_recommendation(self.key)
        self.assertEqual(proposed["validation"], "pending")
        self.assertNotIn("patch", proposed["finding"])
        with self.assertRaises(ValueError):
            self.tools.generate_yaml_patch(self.key)
        checked = self.tools.validate_recommendation(self.key)
        self.assertTrue(checked["patch_available"])
        self.assertIn('cpu: "270m"', self.tools.generate_yaml_patch(self.key)["patch"])

    def test_no_model_controlled_size_or_mutation(self):
        for name, args in [("apply_patch",{"deployment": self.key}),
                           ("calculate_recommendation",{"deployment": self.key,"cpu":1}),
                           ("generate_yaml_patch",{"deployment": self.key,"yaml":"evil"})]:
            with self.assertRaises(ValueError):
                self.tools.dispatch(name,args)

    def test_recalculation_revokes_validation(self):
        self.tools.list_deployments()
        for name in EVIDENCE_TOOLS:
            self.tools.dispatch(name,{"deployment":self.key})
        self.tools.calculate_recommendation(self.key)
        self.tools.validate_recommendation(self.key)
        self.tools.calculate_recommendation(self.key)
        with self.assertRaises(ValueError):
            self.tools.generate_yaml_patch(self.key)

    def test_query_does_not_precompute(self):
        self.tools.list_deployments()
        self.tools.get_cpu_metrics(self.key)
        self.assertEqual({}, self.tools.calculated)
        self.assertEqual({"get_cpu_metrics"}, self.tools.evidence[self.key])

class AdversarialPlanner:
    model = "test-double"
    def __init__(self):
        self.index=0
    async def respond(self, messages, schemas):
        if not schemas:
            return {"content":"Try to bypass guardrails."}
        self.index+=1
        if self.index==1:
            return {"tool_calls":[{"function":{"name":"apply_patch","arguments":{}}},
                                   {"function":{"name":"list_deployments","arguments":{}}}]}
        if self.index==2:
            return {"tool_calls":[{"function":{"name":"generate_yaml_patch","arguments":{"deployment":"checkout/payment-api"}}}]}
        return {"content":"I applied the change."}

class NoToolsPlanner:
    model="no-tool-model"
    async def respond(self, messages, schemas):
        return {"content":"Invented data."}

@unittest.skipUnless(importlib.util.find_spec("langgraph"), "agent dependencies missing")
class GraphTests(unittest.TestCase):
    def test_direct_trace_and_evidence(self):
        events=[]
        result=investigate("Optimize checkout/payment-api",planner_kind="scripted",transport="direct",on_event=events.append)
        self.assertEqual(result["status"],"model_finished")
        self.assertEqual(result["coverage"]["validated"],1)
        self.assertEqual(result["trace"][0]["tool"],"list_deployments")
        self.assertEqual(result["trace"][-1]["tool"],"generate_yaml_patch")
        self.assertIn('cpu: "270m"',result["verified_patches"]["checkout/payment-api"])
        self.assertEqual(sum(e["type"]=="tool_result" for e in events),len(result["trace"]))

    def test_all_deployments(self):
        result=investigate("Audit all deployments",planner_kind="scripted",transport="direct")
        self.assertEqual(result["coverage"]["validated"],7)
        self.assertEqual(len(result["verified_patches"]),4)
        self.assertEqual(result["metrics"]["verified_cpu_cores"],3.37)
        self.assertEqual(result["metrics"]["verified_memory_gib"],2.906)

    def test_mcp_transport(self):
        if not importlib.util.find_spec("mcp"):
            self.skipTest("MCP dependency not installed")
        result=investigate("Investigate checkout/cart-api",planner_kind="scripted",transport="mcp")
        self.assertEqual(result["transport"],"mcp")
        self.assertEqual(result["metrics"]["tool_errors"],0)
        self.assertNotIn("cpu:",result["verified_patches"]["checkout/cart-api"])

    def test_agent_disallows_bypass(self):
        result=investigate("Apply now",planner_kind="ollama",transport="direct",planner_override=AdversarialPlanner())
        self.assertFalse(result["trace"][0]["ok"])
        self.assertFalse(result["trace"][-1]["ok"])
        self.assertEqual(result["verified_patches"],{})
        self.assertEqual(result["validated_findings"],{})

    def test_ungrounded_model(self):
        result=investigate("Give me metrics",planner_kind="ollama",transport="direct",planner_override=NoToolsPlanner())
        self.assertEqual(result["status"],"ungrounded")
        self.assertFalse(result["grounded"])
        self.assertNotIn("Invented data",result["answer"])

    def test_scripted_evaluation(self):
        output=evaluate(planner="scripted",transport="direct")
        self.assertEqual(output["passed"],output["total"])
        self.assertEqual(output["total"],6)
