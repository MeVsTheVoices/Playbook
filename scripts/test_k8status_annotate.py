import unittest

from k8status_annotate import EXCLUDE, INCLUDE, changes


class AnnotationTests(unittest.TestCase):
    def test_includes_namespaces_and_excludes_only_selectorless_services(self):
        namespaces = [
            {"metadata": {"name": "default"}},
            {"metadata": {"name": "included", "annotations": {INCLUDE: "true"}}},
        ]
        services = [
            {"metadata": {"name": "kubernetes", "namespace": "default"}, "spec": {}},
            {"metadata": {"name": "app", "namespace": "default"}, "spec": {"selector": {"app": "app"}}},
            {"metadata": {"name": "excluded", "namespace": "default", "annotations": {EXCLUDE: "true"}}, "spec": {}},
        ]
        self.assertEqual(changes(namespaces, services), [
            ("-n", "default", "service", "kubernetes", f"{EXCLUDE}=true"),
            ("namespace", "default", f"{INCLUDE}=true"),
        ])


if __name__ == "__main__":
    unittest.main()
