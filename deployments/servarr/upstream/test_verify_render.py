import copy
import re
import subprocess
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

import yaml

from verify_render import APPS, PVC_ACCESS_MODES, PVC_SIZES, verify


HERE = Path(__file__).resolve().parent


def example():
    guard = yaml.safe_load((HERE / "qbittorrent-vpn.patch.yaml").read_text())
    sidecar = yaml.safe_load((HERE / "qbittorrent-sidecar.yaml").read_text())
    pod = guard["spec"]["template"]["spec"]
    tailscale = sidecar["spec"]["template"]["spec"]["containers"][0]
    tailscale.update(pod["containers"][0])
    pod["containers"] = [
        tailscale,
        {"name": "servarr", "env": [{"name": "PUID", "value": "1000"}]},
        pod["containers"][1],
    ]
    pod["volumes"] = [
        {"name": "config", "persistentVolumeClaim": {"claimName": "servarr-qbittorrent"}},
        {"name": "media", "persistentVolumeClaim": {"claimName": "servarr-jellyfin-media"}},
    ]
    pod["nodeSelector"] = {"kubernetes.io/arch": "arm64"}
    qb = guard
    qb["spec"]["strategy"] = {"type": "Recreate"}
    objects = [qb]
    claims = {
        "bazarr": ["servarr-bazarr", "servarr-jellyfin-media"],
        "cleanuparr": ["servarr-cleanuparr", "servarr-jellyfin-media"],
        "jellyfin": ["servarr-jellyfin-config", "servarr-jellyfin-media"],
        "lidarr": ["servarr-lidarr", "servarr-jellyfin-media"],
        "prowlarr": ["servarr-prowlarr"],
        "radarr": ["servarr-radarr", "servarr-jellyfin-media"],
        "seerr": ["servarr-seerr"],
        "sonarr": ["servarr-sonarr", "servarr-jellyfin-media"],
    }
    for app in APPS - {"qbittorrent"}:
        volumes = [{"name": str(i), "persistentVolumeClaim": {"claimName": claim}}
                   for i, claim in enumerate(claims.get(app, []))]
        pod_spec = {"volumes": volumes}
        if app in ("jellyfin", "sonarr", "prowlarr"):
            pod_spec["nodeSelector"] = {"kubernetes.io/arch": "arm64"}
        elif app == "seerr":
            pod_spec["securityContext"] = {"runAsUser": 1000, "fsGroup": 1000, "runAsNonRoot": True}
            pod_spec["containers"] = [{"name": "servarr", "securityContext": {"capabilities": {"drop": ["ALL"]}}}]
        elif app == "radarr":
            pod_spec["nodeSelector"] = {"kubernetes.io/arch": "arm64"}
            pod_spec["containers"] = [{
                "name": "servarr",
                "env": [{"name": "TZ", "value": "America/Los_Angeles"}],
                "livenessProbe": {
                    "httpGet": {"path": "/ping", "port": "http"},
                    "initialDelaySeconds": 60,
                    "periodSeconds": 30,
                    "timeoutSeconds": 5,
                    "failureThreshold": 3,
                },
            }]
        elif app == "lidarr":
            pod_spec["containers"] = [{
                "name": "servarr",
                "env": [{"name": "TZ", "value": "America/Los_Angeles"}],
                "livenessProbe": {
                    "httpGet": {"path": "/ping", "port": "http"},
                    "initialDelaySeconds": 60,
                    "periodSeconds": 30,
                    "timeoutSeconds": 5,
                    "failureThreshold": 3,
                },
                "readinessProbe": {
                    "httpGet": {"path": "/ping", "port": "http"},
                    "periodSeconds": 15,
                    "timeoutSeconds": 3,
                },
            }]
        elif app == "cleanuparr":
            pod_spec["containers"] = [{
                "name": "servarr",
                "env": [{"name": "TZ", "value": "America/Los_Angeles"}],
                "livenessProbe": {
                    "tcpSocket": {"port": "http"},
                    "initialDelaySeconds": 60,
                    "periodSeconds": 30,
                    "timeoutSeconds": 5,
                    "failureThreshold": 3,
                },
                "readinessProbe": {
                    "tcpSocket": {"port": "http"},
                    "periodSeconds": 15,
                    "timeoutSeconds": 3,
                },
            }]
        objects.append({
            "kind": "Deployment",
            "metadata": {"name": f"servarr-{app}", "namespace": "servarr"},
            "spec": {
                **({"strategy": {"type": "Recreate"}} if app in ("jellyfin", "radarr", "sonarr", "prowlarr") else {}),
                "template": {"spec": pod_spec},
            },
        })
    for app in ("jellyfin", "sonarr", "radarr", "prowlarr", "qbittorrent", "bazarr", "seerr", "lidarr", "cleanuparr"):
        ingress = {"kind": "Ingress", "metadata": {"name": f"servarr-{app}", "namespace": "servarr"}}
        if app in ("bazarr", "lidarr", "cleanuparr"):
            ingress["spec"] = {
                "ingressClassName": "tailscale",
                "tls": [{"hosts": [app], "secretName": f"{app}-tls"}],
                "rules": [{
                    "host": app,
                    "http": {"paths": [{
                        "path": "/",
                        "pathType": "Prefix",
                        "backend": {"service": {
                            "name": f"servarr-{app}",
                            "port": {"number": {"bazarr": 6767, "lidarr": 8686, "cleanuparr": 11011}[app]},
                        }},
                    }]},
                }],
            }
        objects.append(ingress)
    for name, size in PVC_SIZES.items():
        objects.append({
            "kind": "PersistentVolumeClaim",
            "metadata": {"name": name, "namespace": "servarr"},
            "spec": {
                "storageClassName": "longhorn",
                "accessModes": PVC_ACCESS_MODES[name],
                "resources": {"requests": {"storage": size}},
            },
        })
    return objects


class VerifyRenderTests(unittest.TestCase):
    def test_fallback_keeps_vpn_check_and_safe_placement(self):
        rendered = subprocess.check_output(
            ["kubectl", "kustomize", str(HERE.parent)], text=True
        )
        deployment = yaml.safe_load(rendered)
        pod = deployment["spec"]["template"]["spec"]
        guard = yaml.safe_load((HERE / "qbittorrent-vpn.patch.yaml").read_text())
        expected = guard["spec"]["template"]["spec"]
        self.assertEqual(pod["nodeSelector"]["kubernetes.io/arch"], "arm64")
        self.assertEqual(deployment["spec"]["strategy"]["type"], "Recreate")
        self.assertEqual(pod["initContainers"], expected["initContainers"])
        checker = next(c for c in pod["containers"] if c["name"] == "mullvad-check")
        self.assertEqual(checker, expected["containers"][1])

    def test_accepts_required_resources(self):
        verify(example())

    def test_theme_stylesheets_load_without_entering_the_arr_asset_mapper(self):
        class Stylesheets(HTMLParser):
            def __init__(self):
                super().__init__()
                self.urls = []

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if tag == "link" and attrs.get("rel") == "stylesheet":
                    self.urls.append(attrs["href"])

        with tempfile.TemporaryDirectory() as directory:
            page = Path(directory) / "login.html"
            page.write_text('<head><link rel="stylesheet" href="/local.css"></head>')
            command = [
                "bash", "-ec", 'source "$1"; inject_theme "$2" radarr', "test",
                str(HERE / "themepark-init.sh"), str(page),
            ]
            subprocess.run(command, check=True, capture_output=True)
            injected = page.read_text()
            subprocess.run(command, check=True, capture_output=True)
            self.assertEqual(page.read_text(), injected)

        browser = Stylesheets()
        browser.feed(injected)
        base = "https://themepark.tail00c2ce.ts.net/css"
        self.assertEqual(browser.urls, [
            "/local.css", f"{base}/base/radarr/radarr-base.css", f"{base}/theme-options/current.css",
        ])
        self.assertEqual(re.findall(r'(?:href|src)="(.*?css)"', injected), ["/local.css"])

    def test_rejects_affected_app_placement_or_rollout_changes(self):
        for app in ("jellyfin", "radarr", "sonarr", "prowlarr", "qbittorrent"):
            for change in ("node", "strategy"):
                objects = example()
                deployment = next(obj for obj in objects if obj["kind"] == "Deployment" and obj["metadata"]["name"] == f"servarr-{app}")
                if change == "node":
                    deployment["spec"]["template"]["spec"]["nodeSelector"] = {}
                else:
                    deployment["spec"]["strategy"] = {"type": "RollingUpdate"}
                with self.subTest(app=app, change=change), self.assertRaises(ValueError):
                    verify(objects)

    def test_rejects_missing_or_misconfigured_new_ingresses(self):
        for app in ("bazarr", "lidarr", "cleanuparr"):
            for change in ("missing", "class", "host", "tls", "backend", "port"):
                objects = example()
                ingress = next(obj for obj in objects if obj["kind"] == "Ingress" and obj["metadata"]["name"] == f"servarr-{app}")
                if change == "missing":
                    objects.remove(ingress)
                elif change == "class":
                    ingress["spec"]["ingressClassName"] = "other"
                elif change == "host":
                    ingress["spec"]["rules"][0]["host"] = "other"
                elif change == "tls":
                    ingress["spec"]["tls"] = []
                elif change == "backend":
                    ingress["spec"]["rules"][0]["http"]["paths"][0]["backend"]["service"]["name"] = "other"
                else:
                    ingress["spec"]["rules"][0]["http"]["paths"][0]["backend"]["service"]["port"]["number"] = 1
                with self.subTest(app=app, change=change), self.assertRaises(ValueError):
                    verify(objects)

    def test_rejects_missing_or_weakened_guard(self):
        for change in ("missing", "changed", "service_route", "service_firewall"):
            objects = example()
            init = objects[0]["spec"]["template"]["spec"]["initContainers"]
            if change == "missing":
                init.clear()
            elif change == "changed":
                init[0]["command"][-1] = "true"
            elif change == "service_route":
                init[0]["command"][-1] = init[0]["command"][-1].replace(
                    "ip rule add priority 5262 to 10.43.0.0/16 lookup main\n", ""
                )
            else:
                init[0]["command"][-1] = init[0]["command"][-1].replace(
                    "iptables -A OUTPUT -d 10.43.0.0/16 -j ACCEPT\n", ""
                )
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify(objects)

    def test_rejects_missing_or_changed_mullvad_check(self):
        for change in ("missing", "user", "command"):
            objects = example()
            containers = objects[0]["spec"]["template"]["spec"]["containers"]
            check = next(item for item in containers if item["name"] == "mullvad-check")
            if change == "missing":
                containers.remove(check)
            elif change == "user":
                check["securityContext"]["runAsUser"] = 0
            else:
                check["command"][-1] = "sleep 43200"
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify(objects)

    def test_rejects_missing_or_changed_application_probes(self):
        for app, probe_name in (
            ("radarr", "livenessProbe"),
            ("lidarr", "livenessProbe"),
            ("lidarr", "readinessProbe"),
            ("cleanuparr", "livenessProbe"),
            ("cleanuparr", "readinessProbe"),
        ):
            for change in ("missing", "changed"):
                objects = copy.deepcopy(example())
                deployment = next(obj for obj in objects if obj["metadata"]["name"] == f"servarr-{app}")
                container = deployment["spec"]["template"]["spec"]["containers"][0]
                probe = container[probe_name]
                if change == "missing":
                    del container[probe_name]
                elif "httpGet" in probe:
                    probe["httpGet"]["path"] = "/"
                else:
                    probe["tcpSocket"]["port"] = 1
                with self.subTest(app=app, probe=probe_name, change=change), self.assertRaises(ValueError):
                    verify(objects)

    def test_rejects_missing_or_changed_new_app_timezone(self):
        for app in ("lidarr", "cleanuparr"):
            for change in ("missing", "changed"):
                objects = copy.deepcopy(example())
                deployment = next(obj for obj in objects if obj["metadata"]["name"] == f"servarr-{app}")
                env = deployment["spec"]["template"]["spec"]["containers"][0]["env"]
                if change == "missing":
                    env.clear()
                else:
                    env[0]["value"] = "Europe/London"
                with self.subTest(app=app, change=change), self.assertRaises(ValueError):
                    verify(objects)

    def test_rejects_missing_new_configuration_claim(self):
        objects = example()
        objects = [
            obj for obj in objects
            if not (
                obj["kind"] == "PersistentVolumeClaim"
                and obj["metadata"]["name"] == "servarr-jellyfin-media"
            )
        ]
        with self.assertRaises(ValueError):
            verify(objects)

    def test_rejects_pvc_outside_configured_storage(self):
        objects = copy.deepcopy(example())
        pvc = next(
            obj for obj in objects
            if obj["kind"] == "PersistentVolumeClaim"
            and obj["metadata"]["name"] == "servarr-jellyfin-media"
        )
        pvc["spec"]["resources"]["requests"]["storage"] = "10Gi"
        with self.assertRaises(ValueError):
            verify(objects)

    def test_rejects_changed_media_access_mode(self):
        objects = copy.deepcopy(example())
        pvc = next(
            obj for obj in objects
            if obj["kind"] == "PersistentVolumeClaim"
            and obj["metadata"]["name"] == "servarr-jellyfin-media"
        )
        pvc["spec"]["accessModes"] = ["ReadWriteOnce"]
        with self.assertRaises(ValueError):
            verify(objects)

    def test_rejects_changed_identity_storage_or_namespace(self):
        for change in ("uid", "claim", "namespace", "extra", "ingress", "seerr"):
            objects = copy.deepcopy(example())
            pod = objects[0]["spec"]["template"]["spec"]
            if change == "uid":
                pod["containers"][1]["env"][0]["value"] = "0"
            elif change == "claim":
                pod["volumes"][1]["persistentVolumeClaim"]["claimName"] = "other"
            elif change == "namespace":
                objects[0]["metadata"]["namespace"] = "default"
            elif change == "extra":
                objects.append({"kind": "Secret", "metadata": {"namespace": "servarr"}})
            elif change == "ingress":
                objects = [obj for obj in objects if obj["metadata"]["name"] != "servarr-seerr" or obj["kind"] != "Ingress"]
            else:
                seerr = next(obj for obj in objects if obj["metadata"]["name"] == "servarr-seerr")
                seerr["spec"]["template"]["spec"]["securityContext"]["runAsUser"] = 0
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify(objects)


if __name__ == "__main__":
    unittest.main()
