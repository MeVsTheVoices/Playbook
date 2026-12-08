import json
import subprocess
import unittest
from pathlib import Path


DIRECTORY = Path(__file__).resolve().parent


class RenderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        manifest = subprocess.check_output(["kubectl", "kustomize", str(DIRECTORY)], text=True)
        output = subprocess.check_output(
            ["kubectl", "create", "--dry-run=client", "--validate=false", "-f", "-", "-o", "json"],
            input=manifest,
            text=True,
        )
        decoder = json.JSONDecoder()
        cls.resources = {}
        while output.strip():
            resource, end = decoder.raw_decode(output.lstrip())
            output = output.lstrip()[end:]
            cls.resources[resource["kind"]] = resource

    def test_search_is_reachable_only_from_n8n(self):
        self.assertNotIn("Ingress", self.resources)
        service = self.resources["Service"]["spec"]
        self.assertEqual(service["type"], "ClusterIP")
        self.assertNotIn("externalIPs", service)
        template = self.resources["Deployment"]["spec"]["template"]
        policy = self.resources["NetworkPolicy"]["spec"]
        self.assertEqual(service["selector"], template["metadata"]["labels"])
        self.assertEqual(policy["podSelector"], {"matchLabels": service["selector"]})
        self.assertEqual(policy["policyTypes"], ["Ingress"])
        self.assertEqual(policy["ingress"], [{
            "from": [{
                "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "n8n"}},
                "podSelector": {
                    "matchLabels": {"app.kubernetes.io/instance": "n8n", "app.kubernetes.io/name": "n8n"},
                },
            }],
            "ports": [{"protocol": "TCP", "port": service["ports"][0]["port"]}],
        }])

    def test_pod_uses_generated_config_and_an_external_secret(self):
        self.assertNotIn("Secret", self.resources)
        pod = self.resources["Deployment"]["spec"]["template"]["spec"]
        config = self.resources["ConfigMap"]
        self.assertEqual(pod["volumes"][0]["configMap"]["name"], config["metadata"]["name"])
        self.assertIn("settings.yml", config["data"])
        env = {item["name"]: item for item in pod["containers"][0]["env"]}
        self.assertEqual(env["SEARXNG_SECRET"]["valueFrom"]["secretKeyRef"], {
            "name": "searxng",
            "key": "secret-key",
        })


if __name__ == "__main__":
    unittest.main()
