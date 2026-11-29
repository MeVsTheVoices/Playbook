import copy
import subprocess
import unittest
from pathlib import Path

import yaml

from verify_render import verify


class RenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        overlay = Path(__file__).resolve().parent
        result = subprocess.run(["kubectl", "kustomize", str(overlay), "--enable-helm"],
                                check=True, capture_output=True, text=True)
        cls.objects = list(yaml.safe_load_all(result.stdout))

    def test_accepts_private_status_dashboard(self):
        verify(self.objects)

    def test_rejects_public_ingress_and_extra_resources(self):
        objects = copy.deepcopy(self.objects)
        next(obj for obj in objects if obj["kind"] == "Ingress")["spec"]["ingressClassName"] = "nginx"
        with self.assertRaises(ValueError):
            verify(objects)
        objects = copy.deepcopy(self.objects)
        objects.append({"kind": "Secret", "metadata": {"name": "extra", "namespace": "k8status"}})
        with self.assertRaises(ValueError):
            verify(objects)

    def test_rejects_unrestricted_network_access(self):
        objects = copy.deepcopy(self.objects)
        policy = next(obj for obj in objects if obj["metadata"]["name"] == "k8status-allow-tailnet-proxy")
        policy["spec"]["ingress"] = [{}]
        with self.assertRaises(ValueError):
            verify(objects)


if __name__ == "__main__":
    unittest.main()
