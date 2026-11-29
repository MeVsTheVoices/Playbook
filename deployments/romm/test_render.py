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
            check=True, capture_output=True, text=True,
        ).stdout
        output = subprocess.run(
            ["ruby", "-ryaml", "-rjson", "-e",
             r"puts JSON.generate(STDIN.read.split(/^---\s*$/).map { |d| YAML.safe_load(d) }.compact)"],
            input=manifest, check=True, capture_output=True, text=True,
        ).stdout
        cls.resources = {
            (item["kind"], item["metadata"]["name"]): item
            for item in json.loads(output)
        }

    def test_persistence_and_single_writer(self):
        sizes = {
            "romm-library": "32Gi", "romm-config": "1Gi",
            "romm-resources": "2Gi", "romm-assets": "2Gi",
            "romm-db": "4Gi", "romm-redis": "1Gi",
        }
        claims = {name: obj for (kind, name), obj in self.resources.items()
                  if kind == "PersistentVolumeClaim"}
        self.assertEqual(set(claims), set(sizes))
        for name, size in sizes.items():
            spec = claims[name]["spec"]
            self.assertEqual(spec["storageClassName"], "longhorn")
            self.assertEqual(spec["accessModes"], ["ReadWriteOnce"])
            self.assertEqual(spec["resources"]["requests"]["storage"], size)
        for name in ("romm", "romm-db", "romm-redis"):
            spec = self.resources["Deployment", name]["spec"]
            self.assertEqual(spec["replicas"], 1)
            self.assertEqual(spec["strategy"]["type"], "Recreate")
            self.assertFalse(spec["template"]["spec"]["automountServiceAccountToken"])
            for volume in spec["template"]["spec"]["volumes"]:
                if "persistentVolumeClaim" in volume:
                    self.assertIn(volume["persistentVolumeClaim"]["claimName"], claims)
        pod = self.resources["Deployment", "romm"]["spec"]["template"]["spec"]
        self.assertEqual(self.resources["Deployment", "romm"]["spec"]["progressDeadlineSeconds"],
                         1800)
        self.assertEqual(pod["securityContext"]["runAsUser"], 1000)
        self.assertEqual(pod["securityContext"]["fsGroup"], 1000)
        db_pod = self.resources["Deployment", "romm-db"]["spec"]["template"]["spec"]
        self.assertEqual(db_pod["securityContext"]["runAsUser"], 999)
        self.assertEqual(db_pod["securityContext"]["fsGroup"], 999)
        self.assertEqual(db_pod["nodeSelector"]["kubernetes.io/arch"], "arm64")
        mounts = {mount["mountPath"]: mount["name"]
                  for mount in pod["containers"][0]["volumeMounts"]}
        volumes = {volume["name"]: volume["persistentVolumeClaim"]["claimName"]
                   for volume in pod["volumes"] if "persistentVolumeClaim" in volume}
        for path, claim in (("/romm/library", "romm-library"),
                            ("/romm/config", "romm-config"),
                            ("/romm/resources", "romm-resources"),
                            ("/romm/assets", "romm-assets")):
            self.assertEqual(volumes[mounts[path]], claim)

    def test_credentials_and_dependencies(self):
        self.assertFalse(any(kind == "Secret" for kind, _ in self.resources))
        containers = {
            name: self.resources["Deployment", name]["spec"]["template"]["spec"]["containers"][0]
            for name in ("romm", "romm-db", "romm-redis")
        }
        app_env = {env["name"]: env for env in containers["romm"]["env"]}
        db_env = {env["name"]: env for env in containers["romm-db"]["env"]}
        self.assertEqual(app_env["DB_HOST"]["value"], "romm-db")
        self.assertEqual(app_env["REDIS_HOST"]["value"], "romm-redis")
        self.assertEqual(app_env["ROMM_BASE_URL"]["valueFrom"]["configMapKeyRef"],
                         {"name": "romm-site", "key": "base-url"})
        self.assertEqual(app_env["ROMM_SESSION_SECURE_COOKIE"]["value"], "true")
        pod = self.resources["Deployment", "romm"]["spec"]["template"]["spec"]
        wait = pod["initContainers"][0]
        self.assertIn("romm-db:3306 romm-redis:6379", wait["command"][-1])
        self.assertEqual(containers["romm-db"]["readinessProbe"]["exec"]["command"],
                         ["healthcheck.sh", "--connect", "--innodb_initialized"])
        self.assertEqual(containers["romm-redis"]["readinessProbe"]["exec"]["command"],
                         ["valkey-cli", "ping"])
        for env, key in (
            (app_env["DB_PASSWD"], "database-password"),
            (app_env["ROMM_AUTH_SECRET_KEY"], "auth-secret-key"),
            (db_env["MARIADB_PASSWORD"], "database-password"),
            (db_env["MARIADB_ROOT_PASSWORD"], "database-root-password"),
        ):
            self.assertEqual(env["valueFrom"]["secretKeyRef"],
                             {"name": "romm-credentials", "key": key})
        self.assertIn("--save", containers["romm-redis"]["command"])

    def test_tailscale_ingress_and_isolation(self):
        ingress = self.resources["Ingress", "romm"]["spec"]
        self.assertEqual(ingress["ingressClassName"], "tailscale")
        self.assertEqual(ingress["tls"][0]["hosts"], ["romm"])
        self.assertEqual(ingress["defaultBackend"]["service"],
                         {"name": "romm", "port": {"number": 8080}})
        app_policy = self.resources["NetworkPolicy", "romm-ingress"]["spec"]
        source = app_policy["ingress"][0]["from"][0]
        self.assertEqual(source["namespaceSelector"]["matchLabels"]["kubernetes.io/metadata.name"],
                         "tailscale")
        self.assertEqual(source["podSelector"]["matchLabels"], {
            "tailscale.com/parent-resource": "romm",
            "tailscale.com/parent-resource-ns": "romm",
            "tailscale.com/parent-resource-type": "ingress",
        })
        self.assertEqual(app_policy["ingress"][0]["ports"][0]["port"], 8080)
        database_policy = self.resources["NetworkPolicy", "romm-databases-ingress"]["spec"]
        self.assertEqual(set(database_policy["podSelector"]["matchExpressions"][0]["values"]),
                         {"mariadb", "redis"})
        self.assertEqual(database_policy["ingress"][0]["from"][0]["podSelector"]["matchLabels"]
                         ["app.kubernetes.io/component"], "romm")
        for (kind, _), resource in self.resources.items():
            if kind != "Namespace":
                self.assertEqual(resource["metadata"]["namespace"], "romm")


if __name__ == "__main__":
    unittest.main()
