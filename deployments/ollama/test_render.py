import json
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


class OllamaRenderTest(unittest.TestCase):
    def test_tailnet_limits_access_to_the_ingress_proxy(self):
        rendered = subprocess.run(
            ["kubectl", "kustomize", "deployments/ollama/tailnet"],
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
            output = output.lstrip()
            obj, end = decoder.raw_decode(output)
            objects.append(obj)
            output = output[end:]
        self.assertEqual(len(objects), 2)
        by_kind = {obj["kind"]: obj for obj in objects}
        ingress = by_kind["Ingress"]
        self.assertEqual(ingress["spec"]["ingressClassName"], "tailscale")
        self.assertEqual(ingress["spec"]["defaultBackend"]["service"], {
            "name": "ollama", "port": {"number": 11434},
        })
        policy = by_kind["NetworkPolicy"]["spec"]
        self.assertEqual(policy["podSelector"]["matchLabels"], {
            "app.kubernetes.io/name": "ollama", "app.kubernetes.io/instance": "ollama",
        })
        self.assertEqual(policy["policyTypes"], ["Ingress"])
        self.assertEqual(policy["ingress"], [{
            "from": [{
                "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "tailscale"}},
                "podSelector": {"matchLabels": {
                    "tailscale.com/parent-resource": ingress["metadata"]["name"],
                    "tailscale.com/parent-resource-ns": "ollama",
                    "tailscale.com/parent-resource-type": "ingress",
                }},
            }],
            "ports": [{"protocol": "TCP", "port": 11434}],
        }])

    def test_isolated_cpu_only_baseline(self):
        rendered = subprocess.run(
            ["kubectl", "kustomize", "deployments/ollama", "--enable-helm"],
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
            output = output.lstrip()
            obj, end = decoder.raw_decode(output)
            objects.append(obj)
            output = output[end:]

        by_kind = {obj["kind"]: obj for obj in objects}
        self.assertEqual(len(objects), 6)
        self.assertEqual(
            set(by_kind),
            {"Namespace", "ServiceAccount", "Service", "PersistentVolumeClaim",
             "Deployment", "NetworkPolicy"},
        )
        self.assertEqual(by_kind["Namespace"]["metadata"]["name"], "ollama")
        for obj in objects:
            if obj["kind"] != "Namespace":
                self.assertEqual(obj["metadata"]["namespace"], "ollama")
        self.assertFalse(by_kind["ServiceAccount"]["automountServiceAccountToken"])
        self.assertEqual(by_kind["Service"]["spec"]["type"], "ClusterIP")
        claim = by_kind["PersistentVolumeClaim"]["spec"]
        self.assertEqual(claim["storageClassName"], "longhorn")
        self.assertEqual(claim["accessModes"], ["ReadWriteOnce"])
        self.assertEqual(claim["resources"]["requests"]["storage"], "20Gi")

        spec = by_kind["Deployment"]["spec"]
        self.assertEqual(spec["replicas"], 1)
        self.assertEqual(spec["strategy"]["type"], "Recreate")
        pod = spec["template"]["spec"]
        self.assertEqual(len(pod["containers"]), 1)
        self.assertTrue(all("hostPath" not in v for v in pod["volumes"]))
        terms = pod["affinity"]["nodeAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"]["nodeSelectorTerms"]
        self.assertEqual(terms[0]["matchExpressions"][0]["key"], "kubernetes.io/hostname")
        self.assertEqual(set(terms[0]["matchExpressions"][0]["values"]), {
            "jd-shorty-rack-charlie-06aa7736",
            "jd-shorty-rack-delta-9a5d3922",
            "jdizzle-nucboxg5",
        })
        container = pod["containers"][0]
        self.assertTrue(container["securityContext"]["runAsNonRoot"])
        self.assertFalse(container["securityContext"]["allowPrivilegeEscalation"])
        self.assertEqual(container["resources"]["requests"]["memory"], "3Gi")
        self.assertEqual(container["resources"]["limits"]["memory"], "4Gi")
        self.assertNotIn("nvidia.com/gpu", container["resources"].get("limits", {}))
        env = {item["name"]: item.get("value") for item in container["env"]}
        self.assertEqual(env["OLLAMA_NO_CLOUD"], "1")
        self.assertEqual(env["OLLAMA_NUM_PARALLEL"], "1")
        self.assertEqual(env["OLLAMA_MAX_LOADED_MODELS"], "1")
        self.assertNotIn("lifecycle", container)
        self.assertEqual(
            pod["volumes"][0]["persistentVolumeClaim"]["claimName"], "ollama"
        )
        self.assertEqual(
            container["volumeMounts"][0]["mountPath"], env["HOME"] + "/.ollama"
        )
        self.assertEqual(pod["securityContext"]["fsGroup"], 10001)
        policy = by_kind["NetworkPolicy"]["spec"]
        self.assertEqual(policy["podSelector"]["matchLabels"], spec["selector"]["matchLabels"])
        self.assertEqual(policy["policyTypes"], ["Ingress"])
        self.assertFalse(policy.get("ingress"))


if __name__ == "__main__":
    unittest.main()
