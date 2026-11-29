import json
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


class AlloyRenderTest(unittest.TestCase):
    def test_isolated_baseline(self):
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

        self.assertEqual(
            {obj["kind"] for obj in objects},
            {"Namespace", "ServiceAccount", "ConfigMap", "Deployment"},
        )
        by_kind = {obj["kind"]: obj for obj in objects}
        self.assertEqual(by_kind["Namespace"]["metadata"]["name"], "observability")
        for obj in objects:
            if obj["kind"] != "Namespace":
                self.assertEqual(obj["metadata"]["namespace"], "observability")
        self.assertFalse(by_kind["ServiceAccount"]["automountServiceAccountToken"])
        self.assertNotIn("forward_to", by_kind["ConfigMap"]["data"]["config.alloy"])

        spec = by_kind["Deployment"]["spec"]
        self.assertEqual(spec["replicas"], 1)
        self.assertEqual(spec["strategy"]["type"], "Recreate")
        pod = spec["template"]["spec"]
        self.assertFalse(pod.get("hostNetwork", False))
        self.assertFalse(pod.get("hostPID", False))
        self.assertEqual(pod["serviceAccountName"], by_kind["ServiceAccount"]["metadata"]["name"])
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
        self.assertEqual(config_volume["configMap"]["name"], by_kind["ConfigMap"]["metadata"]["name"])
        self.assertIn("/etc/alloy/config.alloy", container["args"])
        self.assertIn("--storage.path=/tmp/alloy", container["args"])
        self.assertIn("--disable-reporting", container["args"])
        self.assertEqual(container["readinessProbe"]["httpGet"]["path"], "/-/ready")
        self.assertEqual(container["readinessProbe"]["httpGet"]["port"], 12345)


if __name__ == "__main__":
    unittest.main()
