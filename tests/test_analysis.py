import math
import unittest
from cloudguardian.analysis import analyze, report
from cloudguardian.demo import get_demo_snapshot, sample
from cloudguardian.models import Deployment, Snapshot, Metric
from cloudguardian.quantities import cpu_m, memory_mib

class AnalysisTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = get_demo_snapshot()
        self.findings = {f.key: f for f in analyze(self.snapshot)}

    def test_obvious_overprovisioning(self):
        f = self.findings["checkout/payment-api"]
        cpu, mem = f.containers[0].resources
        self.assertEqual(cpu.proposed, 270)
        self.assertEqual(mem.proposed, 208)
        self.assertEqual(f.cpu_savings_m, 2190)
        self.assertEqual(f.memory_savings_mib, 912)
        self.assertIn('cpu: "270m"', f.patch)
        self.assertNotIn("limits:", f.patch)
        self.assertNotIn("replicas:", f.patch)

    def test_hpa_cpu_preserved(self):
        f = self.findings["checkout/cart-api"]
        self.assertIsNone(f.containers[0].resources[0].proposed)
        self.assertIn("HPA", " ".join(f.containers[0].resources[0].reasons))
        self.assertIsNotNone(f.patch)
        self.assertNotIn('cpu:', f.patch)

    def test_spike_blocks_reduction(self):
        f = self.findings["search/search-api"]
        self.assertIsNone(f.containers[0].resources[0].proposed)
        self.assertIsNone(f.patch)

    def test_partial_history_and_restart_block(self):
        f = self.findings["platform/reporting-api"]
        self.assertIsNone(f.patch)
        self.assertIn("telemetry", " ".join(f.containers[0].resources[0].reasons))
        self.assertIn("restarted", " ".join(f.containers[0].resources[0].reasons))

    def test_healthy_service_not_reduced(self):
        self.assertIsNone(self.findings["checkout/order-api"].patch)

    def test_multicontainer_patch(self):
        f = self.findings["platform/catalog-api"]
        self.assertIn('name: "api"', f.patch)
        self.assertIn('name: "proxy"', f.patch)
        self.assertEqual(len(f.containers), 2)

    def test_no_metrics_blocks(self):
        c = sample("c", 1000, 512, 50, 40, 80, 20)
        c.cpu = Metric()
        c.memory = Metric()
        snap = Snapshot("test", 24, [Deployment("x", "y", 1, [c], ready_replicas=1)])
        self.assertIsNone(analyze(snap)[0].patch)

    def test_higher_throttle_blocks_cpu_only(self):
        c = sample("c", 1000, 512, 50, 40, 80, 20, throttling=.09)
        snap = Snapshot("test", 24, [Deployment("x", "y", 1, [c], ready_replicas=1)])
        f = analyze(snap)[0].containers[0].resources
        self.assertIsNone(f[0].proposed)
        self.assertIsNotNone(f[1].proposed)

    def test_rollout_and_short_window_block(self):
        c = sample("c", 1000, 512, 50, 40, 80, 20)
        d = Deployment("x", "y", 2, [c], ready_replicas=1)
        self.assertIsNone(analyze(Snapshot("test", 24, [d]))[0].patch)
        d.ready_replicas = 2
        self.assertIsNone(analyze(Snapshot("test", 1, [d]))[0].patch)

    def test_hpa_memory_preserved(self):
        c = sample("c", 1000, 512, 50, 40, 80, 20)
        d = Deployment("x", "y", 1, [c], {"memory"}, True, ready_replicas=1)
        f = analyze(Snapshot("test", 24, [d]))[0]
        self.assertIsNotNone(f.containers[0].resources[0].proposed)
        self.assertIsNone(f.containers[0].resources[1].proposed)

    def test_cost_estimate_and_bad_rates(self):
        r = report(self.snapshot, cpu_core_hour_price=.04, memory_gib_hour_price=.004)
        self.assertGreater(r["summary"]["illustrative_monthly_capacity_value_usd"], 0)
        with self.assertRaises(ValueError):
            report(self.snapshot, cpu_core_hour_price=math.nan)

class QuantityTests(unittest.TestCase):
    def test_quantity_variants(self):
        self.assertAlmostEqual(cpu_m("0.5"), 500)
        self.assertAlmostEqual(cpu_m("250m"), 250)
        self.assertAlmostEqual(cpu_m("1e-3"), 1)
        self.assertAlmostEqual(memory_mib("1Gi"), 1024)
        self.assertAlmostEqual(memory_mib("256Mi"), 256)
        self.assertIsNone(cpu_m(None))
        with self.assertRaises(ValueError):
            cpu_m("-500m")
        with self.assertRaises(ValueError):
            memory_mib("NaN")
