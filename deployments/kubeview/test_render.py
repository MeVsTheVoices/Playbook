import json
import subprocess
import unittest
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

    def test_isolated_access(self):
        service = self.resources["Service", "kubeview"]
        deployment = self.resources["Deployment", "kubeview"]
        policy = self.resources["NetworkPolicy", "kubeview-deny-ingress"]["spec"]
        self.assertEqual(service["spec"]["type"], "ClusterIP")
        self.assertNotIn(("Ingress", "kubeview"), self.resources)
        self.assertEqual(policy["policyTypes"], ["Ingress"])
        self.assertFalse(policy.get("ingress"))
        self.assertEqual(
            policy["podSelector"]["matchLabels"],
            deployment["spec"]["selector"]["matchLabels"],
        )
        for kind in ("Service", "Deployment", "ServiceAccount", "NetworkPolicy"):
            name = "kubeview-deny-ingress" if kind == "NetworkPolicy" else "kubeview"
            self.assertEqual(self.resources[kind, name]["metadata"]["namespace"], "kubeview")

    def test_access_and_security_context(self):
        rules = self.resources["ClusterRole", "kubeview"]["rules"]
        core = next(rule for rule in rules if rule.get("apiGroups") == [""])
        self.assertIn("secrets", core["resources"])
        self.assertNotIn("pods/log", core["resources"])
        for rule in rules:
            self.assertTrue(set(rule["verbs"]).issubset({"get", "list", "watch"}))
            self.assertNotIn("*", rule.get("nonResourceURLs", []))
        pod = self.resources["Deployment", "kubeview"]["spec"]["template"]["spec"]
        self.assertEqual(pod["serviceAccountName"], "kubeview")
        self.assertTrue(pod["securityContext"]["runAsNonRoot"])
        container = pod["containers"][0]
        self.assertEqual(container["image"], "ghcr.io/benc-uk/kubeview:2.2.1")
        self.assertIn({"name": "DISABLE_POD_LOGS", "value": "true"}, container["env"])
        self.assertTrue(container["securityContext"]["readOnlyRootFilesystem"])
        self.assertFalse(container["securityContext"]["allowPrivilegeEscalation"])


if __name__ == "__main__":
    unittest.main()
