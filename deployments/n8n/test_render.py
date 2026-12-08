import json
import subprocess
import unittest
from copy import deepcopy
from pathlib import Path


DIRECTORY = Path(__file__).resolve().parent


class RenderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        manifest = subprocess.run(
            ["kubectl", "kustomize", str(DIRECTORY), "--enable-helm"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        output = subprocess.run(
            ["kubectl", "create", "--dry-run=client", "--validate=false", "-f", "-", "-o", "json"],
            input=manifest,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        decoder = json.JSONDecoder()
        cls.resources = {}
        while output.strip():
            resource, end = decoder.raw_decode(output.lstrip())
            output = output.lstrip()[end:]
            cls.resources[(resource["kind"], resource["metadata"]["name"])] = resource

    def test_persistent_single_instance(self):
        claim = self.resources["PersistentVolumeClaim", "n8n"]["spec"]
        self.assertEqual(claim["storageClassName"], "longhorn")
        self.assertEqual(claim["accessModes"], ["ReadWriteOnce"])
        self.assertEqual(claim["resources"]["requests"]["storage"], "2Gi")
        deployment = self.resources["Deployment", "n8n"]["spec"]
        self.assertEqual(deployment["replicas"], 1)
        self.assertEqual(deployment["strategy"]["type"], "Recreate")
        pod = deployment["template"]["spec"]
        self.assertFalse(pod["automountServiceAccountToken"])
        self.assertEqual(pod["volumes"][0]["persistentVolumeClaim"]["claimName"], "n8n")
        self.assertEqual(pod["containers"][0]["volumeMounts"][0]["mountPath"], "/home/node/.n8n")
        self.assertFalse(any(kind == "Pod" for kind, _ in self.resources))

    def test_private_ingress_and_urls(self):
        ingress = self.resources["Ingress", "n8n"]["spec"]
        self.assertEqual(ingress["ingressClassName"], "tailscale")
        self.assertEqual(ingress["tls"][0]["hosts"], ["n8n"])
        self.assertEqual(ingress["rules"][0]["http"]["paths"][0]["backend"]["service"]["name"], "n8n")
        config = self.resources["ConfigMap", "n8n-app-config"]["data"]
        self.assertEqual(config["N8N_PROXY_HOPS"], "1")
        self.assertEqual(config["N8N_EDITOR_BASE_URL"], config["N8N_WEBHOOK_URL"])
        self.assertTrue(config["N8N_WEBHOOK_URL"].startswith("https://"))
        for (kind, _), resource in self.resources.items():
            if kind != "Namespace":
                self.assertEqual(resource["metadata"]["namespace"], "n8n")

    def test_optional_searxng_patch_keeps_the_assistant_model(self):
        deployment = deepcopy(self.resources["Deployment", "n8n"])
        model = {"name": "N8N_INSTANCE_AI_MODEL", "value": "auto"}
        api_key = {
            "name": "N8N_INSTANCE_AI_MODEL_API_KEY",
            "valueFrom": {"secretKeyRef": {"name": "assistant-model", "key": "api-key"}},
        }
        container = deployment["spec"]["template"]["spec"]["containers"][0]
        container.setdefault("env", []).extend([model, api_key])
        output = subprocess.run(
            [
                "kubectl", "patch", "--local", "--type=strategic", "-f", "-",
                "--patch-file", str(DIRECTORY / "assistant-searxng.patch.yaml"), "-o", "json",
            ],
            input=json.dumps(deployment),
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        env = json.loads(output)["spec"]["template"]["spec"]["containers"][0]["env"]
        self.assertCountEqual(env, [
            *container["env"],
            {
                "name": "N8N_INSTANCE_AI_SEARXNG_URL",
                "value": "http://searxng.searxng.svc.cluster.local:8080",
            },
        ])


if __name__ == "__main__":
    unittest.main()
