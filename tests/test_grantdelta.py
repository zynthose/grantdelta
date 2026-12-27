import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from grantdelta.cli import main
from grantdelta.loader import parse_snapshot
from grantdelta.model import Grant, compare

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
BEFORE = (EXAMPLES / "before.yaml").read_text()
AFTER = (EXAMPLES / "after.yaml").read_text()
ROLE, BINDING = BEFORE.split("---\n")
EMPTY = {"added": [], "removed": []}


class TestSnapshots(unittest.TestCase):
    def diff(self, after, before=BEFORE):
        return compare(parse_snapshot(before), parse_snapshot(after))

    def test_widen_and_remove(self):
        result = self.diff(AFTER)
        self.assertEqual([item["verb"] for item in result["added"]], ["get", "patch"])
        self.assertIsNone(result["added"][0]["resourceName"])
        self.assertEqual([item["verb"] for item in result["removed"]], ["list"])
        self.assertEqual(result["removed"][0]["subject"], "ServiceAccount:ci:reporter")
        self.assertEqual(result["added"][1]["via"], [
            "RoleBinding/release-check -> ClusterRole/release-reader"
        ])

    def test_narrow_name_without_new_access(self):
        old = BEFORE.replace("    resourceNames: [release-settings]\n", "")
        report = self.diff(BEFORE, old)
        self.assertFalse(report["added"])
        self.assertEqual(len(report["removed"]), 1)

    def test_order_and_renames_are_irrelevant(self):
        swapped = BINDING + "---\n" + ROLE
        self.assertEqual(self.diff(swapped.replace("release-reader", "renamed")), EMPTY)
        self.assertEqual(self.diff(BEFORE.replace("get, list", "list, get, get")), EMPTY)

    def test_independent_binding_still_grants_access(self):
        extra = BINDING.replace("release-check", "second")
        self.assertEqual(self.diff(BEFORE + "---\n" + extra), EMPTY)

    def test_cluster_widening(self):
        new = BEFORE.replace("kind: RoleBinding", "kind: ClusterRoleBinding").replace(
            "  namespace: staging\n", ""
        )
        report = self.diff(new)
        self.assertEqual({item["scope"] for item in report["added"]}, {"*"})
        self.assertEqual(report["removed"], [])

    def test_role_resolves_only_in_its_namespace(self):
        local = BEFORE.replace("ClusterRole", "Role").replace(
            "metadata:\n  name: release-reader", "metadata:\n  namespace: staging\n  name: release-reader"
        )
        self.assertEqual(self.diff(local), EMPTY)
        with self.assertRaisesRegex(ValueError, "missing role"):
            parse_snapshot(local.replace("namespace: staging", "namespace: test", 1))

    def test_default_service_account_namespace(self):
        report = self.diff(BEFORE.replace("    namespace: ci\n", ""))
        self.assertEqual(report["added"][0]["subject"], "ServiceAccount:staging:reporter")

    def test_unbound_roles_grant_nothing(self):
        self.assertEqual(self.diff(ROLE, ROLE.replace("get, list", "delete")), EMPTY)

    def test_bad_snapshots_rejected(self):
        for invalid in [
            "", BINDING, BEFORE + "---\n" + ROLE,
            BEFORE.replace("  namespace: staging", "  namespace: staging\n  namespace: prod"),
            BEFORE.replace("rules:", "aggregationRule: {}\nrules:"),
            BEFORE.replace("resources: [deployments]", "nonResourceURLs: [/healthz]"),
            BEFORE.replace("verbs: [get, list]", "verbs: get"),
            BEFORE.replace("apiGroups: [apps]", "apiGroups: [false]"),
            BEFORE.replace("  namespace: staging", ""),
            BEFORE.replace("kind: RoleBinding", "kind: Deployment"),
        ]:
            with self.subTest(text=invalid), self.assertRaises(ValueError):
                parse_snapshot(invalid)

    def test_expansion_budget(self):
        with patch("grantdelta.loader.MAX_EXPANSIONS", 2), self.assertRaisesRegex(ValueError, "exceeds"):
            parse_snapshot(BEFORE)


class TestPatterns(unittest.TestCase):
    def test_subresource_wildcard_and_scope(self):
        concrete = Grant("User:k", "dev", "get", "", "pods/log", "pod-1")
        matches = set(concrete.covering_patterns())
        self.assertIn(Grant("User:k", "*", "*", "*", "*/log", ""), matches)
        self.assertNotIn(Grant("User:k", "dev", "get", "", "pods", ""), matches)
        self.assertNotIn(Grant("User:k", "dev", "get", "", "pods/log", "*"), matches)

    def test_redundant_grant_suppressed(self):
        narrow = Grant("Group:x", "qa", "get", "", "pods", "")
        broad = Grant("Group:x", "qa", "*", "", "pods", "")
        self.assertEqual(len(compare({}, {broad: {"a"}, narrow: {"b"}})["added"]), 1)


class TestCli(unittest.TestCase):
    def invoke(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = main(list(args))
        return status, out.getvalue(), err.getvalue()

    def test_ci_exit_and_json(self):
        args = [str(EXAMPLES / filename) for filename in ("before.yaml", "after.yaml")]
        status, out, err = self.invoke(*args, "--fail-on-add", "--format", "json")
        self.assertEqual((status, err), (1, ""))
        self.assertEqual(len(json.loads(out)["added"]), 2)
        self.assertEqual(self.invoke(*args)[0], 0)
        self.assertEqual(self.invoke(args[0], args[0], "--fail-on-add")[0], 0)

    def test_invalid_input_never_passes_gate(self):
        status, out, err = self.invoke("missing.yaml", "other.yaml")
        self.assertEqual((status, out), (2, ""))
        self.assertIn("missing.yaml", err)
