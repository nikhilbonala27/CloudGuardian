import unittest
from unittest.mock import patch
from cloudguardian.live import _metric, _inventory, _hpa_resources, get_live_snapshot

class FakeProm:
    def __init__(self, result):
        self.result=result
    def range(self, *args):
        return self.result

class LiveTests(unittest.TestCase):
    def test_per_replica_coverage(self):
        data=[{"metric":{"pod":"p1"},"values":[[0,"0.1"],[60,"0.2"],[120,"NaN"]]}]
        m=_metric(FakeProm(data),"test",["p1","p2"],0,120,60,1000)
        self.assertEqual(m.values,[100,200])
        self.assertEqual(m.expected,6)
        self.assertEqual(m.missing_replicas,2)

    def test_query_inventory_read_only(self):
        with patch("cloudguardian.live.subprocess.run") as run:
            run.return_value.stdout='{"items":[]}'
            self.assertEqual(_inventory("pods","my-namespace","my-context"),[])
            args=run.call_args.args[0]
            self.assertEqual(args[:4],["kubectl","--context","my-context","get"])
            self.assertIn("-n", args)

    def test_hpa_resource_and_container_metrics(self):
        hpa={"spec":{"metrics":[{"type":"Resource","resource":{"name":"cpu","target":{"type":"Utilization"}}},
              {"type":"ContainerResource","containerResource":{"name":"memory","target":{"type":"Utilization"}}},
              {"type":"Resource","resource":{"name":"memory","target":{"type":"AverageValue"}}}]}}
        self.assertEqual(_hpa_resources(hpa),{"cpu","memory"})

    def test_ownership_and_live_pipeline(self):
        container={"name":"app","resources":{"requests":{"cpu":"500m","memory":"256Mi"},"limits":{"cpu":"1","memory":"512Mi"}}}
        dep={"metadata":{"uid":"dep","namespace":"test","name":"app","generation":1},
             "spec":{"replicas":1,"template":{"spec":{"containers":[container]}}},
             "status":{"observedGeneration":1,"readyReplicas":1,"updatedReplicas":1}}
        rs={"metadata":{"uid":"rs","ownerReferences":[{"kind":"Deployment","uid":"dep","controller":True}]}}
        pod={"metadata":{"name":"app-123","ownerReferences":[{"kind":"ReplicaSet","uid":"rs","controller":True}]},
             "spec":{"containers":[container]},"status":{"phase":"Running","containerStatuses":[{"name":"app","restartCount":0}]}}
        def inventory(name,*args):
            return {"deployments":[dep],"replicasets":[rs],"pods":[pod],"horizontalpodautoscalers":[]}[name]
        def metric_range(self,query,start,end,step):
            value = "0.05" if "usage_seconds" in query else "33554432" if "working_set" in query else "0.01"
            return [{"metric":{"pod":"app-123"},"values":[[ts,value] for ts in range(start,end+1,step)]}]
        with patch("cloudguardian.live._inventory", side_effect=inventory), patch("cloudguardian.live.Prometheus.range",metric_range):
            snap=get_live_snapshot(window_hours=6)
        from cloudguardian.analysis import analyze
        f=analyze(snap)[0]
        self.assertIn('cpu: "80m"',f.patch)
        self.assertIn('memory: "64Mi"',f.patch)

    def test_live_provider_fetch_is_lazy_and_cached(self):
        from cloudguardian.live import LiveProvider
        from cloudguardian.models import Snapshot, Deployment, Container
        c=Container("api",500,256,None,None)
        dep=Deployment("test","svc",1,[c],ready_replicas=1)
        prom=FakeProm([{"metric":{"pod":"p1"},"values":[[0,"0.1"],[60,"0.2"],[120,"0.3"]]}])
        with patch.object(prom,"range",wraps=prom.range) as query:
            provider=LiveProvider(Snapshot("live",6,[dep]),{"test/svc":["p1"]},prom,0,120,60)
            self.assertEqual(query.call_count,0)
            provider.fetch("test/svc","cpu")
            self.assertEqual(query.call_count,1)
            self.assertEqual(c.cpu.values,[100,200,300])
            self.assertEqual(c.memory.values,[])
            provider.fetch("test/svc","cpu")
            self.assertEqual(query.call_count,1)
