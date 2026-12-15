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

    def test_single_pod_is_pinned_to_tainted_callback_node(self):
        deployment = self.resources["Deployment"]
        spec = deployment["spec"]
        pod = spec["template"]["spec"]
        self.assertEqual(spec["replicas"], 1)
        self.assertEqual(spec["strategy"]["type"], "Recreate")
        self.assertEqual(pod["nodeSelector"], {"playbook.dedicated/callback-site": "true"})
        self.assertEqual(pod["tolerations"], [{
            "key": "rack/dedicated",
            "operator": "Equal",
            "value": "true",
            "effect": "NoSchedule",
        }])

    def test_only_the_loopback_callback_listener_is_exposed(self):
        pod = self.resources["Deployment"]["spec"]["template"]["spec"]
        container = pod["containers"][0]
        args = container["args"]
        binds = [args[index + 1] for index, value in enumerate(args[:-1]) if value == "--bind"]
        self.assertEqual(container["ports"], [{
            "name": "node-callback",
            "containerPort": 8088,
            "hostPort": 18088,
            "hostIP": "127.0.0.1",
            "protocol": "TCP",
        }])
        self.assertEqual(binds, ["0.0.0.0:8088"])
        self.assertFalse(pod["automountServiceAccountToken"])

    def test_callback_state_is_persisted_on_local_path(self):
        container = self.resources["Deployment"]["spec"]["template"]["spec"]["containers"][0]
        env = {item["name"]: item["value"] for item in container["env"]}
        self.assertEqual(env["CALLBACK_APPDATA_DIR"], "/data")
        self.assertEqual(env["CALLBACK_NODE_ONLY_PORT"], "8088")
        self.assertEqual(container["volumeMounts"], [{"name": "data", "mountPath": "/data"}])
        self.assertEqual(
            self.resources["Deployment"]["spec"]["template"]["spec"]["volumes"],
            [{"name": "data", "persistentVolumeClaim": {"claimName": "callback-secondary-data"}}],
        )
        claim = self.resources["PersistentVolumeClaim"]["spec"]
        self.assertEqual(claim["storageClassName"], "local-path")
        self.assertEqual(claim["accessModes"], ["ReadWriteOnce"])
        self.assertEqual(claim["resources"]["requests"]["storage"], "5Gi")

    def test_dashboard_listener_is_not_started_or_exposed(self):
        deployment = self.resources["Deployment"]
        pod = deployment["spec"]["template"]["spec"]
        container = pod["containers"][0]
        self.assertNotIn("Service", self.resources)
        self.assertNotIn("Ingress", self.resources)
        self.assertNotIn("8091", container["args"])
        self.assertEqual(
            self.resources["Namespace"]["metadata"]["name"],
            "callback-secondary",
        )


if __name__ == "__main__":
    unittest.main()
