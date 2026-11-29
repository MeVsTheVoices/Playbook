import json
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


class AlloyRenderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rendered = subprocess.run(
            ["kubectl", "kustomize", "deployments/alloy", "--enable-helm"],
            cwd=ROOT, check=True, capture_output=True, text=True,
        )
        result = subprocess.run(
            ["kubectl", "create", "--dry-run=client", "-f", "-", "-o", "json"],
            input=rendered.stdout, cwd=ROOT, check=True, capture_output=True, text=True,
        )
        decoder = json.JSONDecoder()
        objects = []
        output = result.stdout
        while output.strip():
            obj, end = decoder.raw_decode(output.lstrip())
            objects.append(obj)
            output = output.lstrip()[end:]

        cls.objects = objects

    def test_isolated_baseline(self):
        objects = self.objects
        self.assertEqual(
            {obj["kind"] for obj in objects},
            {"Namespace", "ServiceAccount", "ConfigMap", "Deployment", "Service",
             "PersistentVolumeClaim", "NetworkPolicy"},
        )
        by_name = {(obj["kind"], obj["metadata"]["name"]): obj for obj in objects}
        self.assertEqual(by_name["Namespace", "observability"]["metadata"]["annotations"]["k8status.stenic.io/include"], "true")
        for obj in objects:
            if obj["kind"] != "Namespace":
                self.assertEqual(obj["metadata"]["namespace"], "observability")
        self.assertFalse(by_name["ServiceAccount", "alloy"]["automountServiceAccountToken"])

        spec = by_name["Deployment", "alloy"]["spec"]
        self.assertEqual(spec["replicas"], 1)
        self.assertEqual(spec["strategy"]["type"], "Recreate")
        pod = spec["template"]["spec"]
        self.assertFalse(pod.get("hostNetwork", False))
        self.assertFalse(pod.get("hostPID", False))
        self.assertEqual(pod["serviceAccountName"], "alloy")
        self.assertTrue(all("hostPath" not in volume for volume in pod["volumes"]))
        container = pod["containers"][0]
        self.assertEqual(len(pod["containers"]), 1)
        self.assertEqual(container["image"], "docker.io/grafana/alloy:v1.22.0")
        self.assertTrue(container["securityContext"]["readOnlyRootFilesystem"])
        self.assertTrue(container["securityContext"]["runAsNonRoot"])
        mount = next(m for m in container["volumeMounts"] if m["mountPath"] == "/tmp/alloy")
        volume = next(v for v in pod["volumes"] if v["name"] == mount["name"])
        self.assertIn("emptyDir", volume)
        self.assertEqual(pod["securityContext"]["fsGroup"], 10001)
        config_mount = next(m for m in container["volumeMounts"] if m["mountPath"] == "/etc/alloy")
        config_volume = next(v for v in pod["volumes"] if v["name"] == config_mount["name"])
        self.assertEqual(config_volume["configMap"]["name"], "alloy")
        self.assertIn("/etc/alloy/config.alloy", container["args"])
        self.assertIn("--storage.path=/tmp/alloy", container["args"])
        self.assertIn("--disable-reporting", container["args"])
        self.assertEqual(container["readinessProbe"]["httpGet"]["path"], "/-/ready")
        self.assertEqual(container["readinessProbe"]["httpGet"]["port"], 12345)

    def test_local_metrics_pipeline_and_storage(self):
        by_name = {(obj["kind"], obj["metadata"]["name"]): obj for obj in self.objects}
        config = by_name["ConfigMap", "alloy"]["data"]["config.alloy"]
        self.assertIn("prometheus.exporter.self.alloy.targets", config)
        self.assertIn("prometheus.remote_write.local.receiver", config)
        self.assertIn("http://alloy-prometheus:9090/api/v1/write", config)

        deployment = by_name["Deployment", "alloy-prometheus"]["spec"]
        self.assertEqual(deployment["strategy"]["type"], "Recreate")
        pod = deployment["template"]["spec"]
        self.assertFalse(pod["automountServiceAccountToken"])
        self.assertIn("--web.enable-remote-write-receiver", pod["containers"][0]["args"])
        self.assertIn("--storage.tsdb.retention.time=7d", pod["containers"][0]["args"])
        self.assertTrue(any(v.get("persistentVolumeClaim", {}).get("claimName") == "alloy-prometheus"
                            for v in pod["volumes"]))
        config_name = next(v["configMap"]["name"] for v in pod["volumes"] if "configMap" in v)
        self.assertIn(("ConfigMap", config_name), by_name)
        claim = by_name["PersistentVolumeClaim", "alloy-prometheus"]["spec"]
        self.assertEqual(claim["storageClassName"], "longhorn")
        self.assertEqual(claim["resources"]["requests"]["storage"], "2Gi")
        self.assertEqual(by_name["Service", "alloy-prometheus"]["spec"]["type"], "ClusterIP")
        self.assertFalse(by_name["NetworkPolicy", "alloy-prometheus-deny-ingress"]["spec"].get("ingress"))
        allowed = by_name["NetworkPolicy", "alloy-prometheus-allow-alloy"]["spec"]["ingress"]
        self.assertEqual(len(allowed), 1)
        self.assertEqual(allowed[0]["ports"], [{"protocol": "TCP", "port": 9090}])
        self.assertEqual(len(allowed[0]["from"]), 1)
        self.assertEqual(allowed[0]["from"][0]["podSelector"]["matchLabels"], {
            "app.kubernetes.io/name": "alloy", "app.kubernetes.io/instance": "alloy",
        })


if __name__ == "__main__":
    unittest.main()
