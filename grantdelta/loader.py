"""Load explicit RBAC resource rules from small, rendered YAML snapshots."""

from itertools import product
from pathlib import Path

import yaml

from .model import Grant, Snapshot

API = "rbac.authorization.k8s.io"
ROLES = {"Role", "ClusterRole"}
BINDINGS = {"RoleBinding", "ClusterRoleBinding"}
MAX_EXPANSIONS = 100_000


class SnapshotLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        keys = [self.construct_object(k) for k, _ in node.value]
        if any(not isinstance(key, str) for key in keys):
            raise ValueError("expected string mapping keys")
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate YAML key")
        return super().construct_mapping(node, deep)

    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise ValueError("expand YAML aliases before comparing")
        return super().compose_node(parent, index)


def mapping(value, field):
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be a mapping")
    return value


def string(obj, key):
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise ValueError(f"expected a nonempty printable string for {key}")
    return value


def strings(rule, field, allow_empty=False):
    values = rule.get(field)
    if not isinstance(values, list) or not values:
        raise ValueError(f"{field} must be a nonempty list")
    for item in values:
        if not isinstance(item, str) or not item.isprintable() or (not item and not allow_empty):
            raise ValueError(f"invalid entry in {field}")
    return sorted(set(values))


def parse_rule(rule):
    mapping(rule, "rule")
    if "nonResourceURLs" in rule:
        raise ValueError("nonResourceURLs are outside the resource comparison model")
    if set(rule) - {"apiGroups", "resources", "verbs", "resourceNames"}:
        raise ValueError("unsupported rule field")
    names = rule.get("resourceNames", [])
    if names != []:
        names = strings(rule, "resourceNames")
    return (
        strings(rule, "verbs"), strings(rule, "apiGroups", allow_empty=True),
        strings(rule, "resources"), names or [""],
    )


def identity(subject, namespace):
    mapping(subject, "subject")
    kind, name = string(subject, "kind"), string(subject, "name")
    if kind == "ServiceAccount":
        ns = string(subject, "namespace") if "namespace" in subject else namespace
        if not ns:
            raise ValueError("cluster binding requires a ServiceAccount namespace")
        return f"{kind}:{ns}:{name}"
    if kind not in {"User", "Group"}:
        raise ValueError(f"unsupported subject kind {kind}")
    return f"{kind}:{name}"


def parse_snapshot(text: str) -> Snapshot:
    roles, bindings, seen = {}, [], set()
    for index, obj in enumerate(yaml.load_all(text, Loader=SnapshotLoader), 1):
        if obj is None:
            continue
        mapping(obj, f"document {index}")
        kind = string(obj, "kind")
        if kind not in ROLES | BINDINGS or obj.get("apiVersion") != API + "/v1":
            raise ValueError(f"document {index}: expected a v1 RBAC object, got {kind}")
        meta = mapping(obj.get("metadata"), "metadata")
        name = string(meta, "name")
        namespace = "" if kind.startswith("Cluster") else string(meta, "namespace")
        if namespace == "*" or (not namespace and "namespace" in meta):
            raise ValueError(f"invalid namespace for {kind}/{name}")
        key = kind, namespace, name
        if key in seen:
            raise ValueError(f"duplicate object {key}")
        seen.add(key)
        if kind in ROLES:
            if "aggregationRule" in obj:
                raise ValueError("resolve aggregated roles before comparing")
            if not isinstance(obj.get("rules"), list):
                raise ValueError(f"{kind}/{name} requires an explicit rules list")
            roles[key] = [parse_rule(rule) for rule in obj["rules"]]
        else:
            bindings.append((key, obj))
    if not seen:
        raise ValueError("empty snapshot")
    return resolve(roles, bindings)


def resolve(roles, bindings) -> Snapshot:
    grants = {}
    budget = MAX_EXPANSIONS
    for (kind, ns, name), binding in bindings:
        ref = mapping(binding.get("roleRef"), "roleRef")
        role_kind, role = string(ref, "kind"), string(ref, "name")
        if ref.get("apiGroup") != API or role_kind not in ROLES:
            raise ValueError(f"invalid roleRef in {name}")
        if not ns and role_kind == "Role":
            raise ValueError("ClusterRoleBinding cannot reference a Role")
        key = role_kind, ns if role_kind == "Role" else "", role
        if key not in roles:
            raise ValueError(f"{name} references missing role {key}")
        subjects = binding.get("subjects")
        if not isinstance(subjects, list):
            raise ValueError(f"{name} needs an explicit subjects list")
        via = f"{kind}/{name} -> {role_kind}/{role}"
        principals = {identity(subject, ns) for subject in subjects}
        for rule in roles[key]:
            size = len(principals)
            for field in rule:
                size *= len(field)
            budget -= size
            if budget < 0:
                raise ValueError(f"snapshot exceeds {MAX_EXPANSIONS} expanded grants")
            for subject, verb, group, resource, resource_name in product(principals, *rule):
                grant = Grant(subject, ns or "*", verb, group, resource, resource_name)
                grants.setdefault(grant, set()).add(via)
    return grants


def load(path: Path) -> Snapshot:
    try:
        with path.open("rb") as stream:
            data = stream.read(2_000_001)
        if len(data) > 2_000_000:
            raise ValueError("snapshot exceeds 2 MB")
        return parse_snapshot(data.decode("utf-8-sig"))
    except (ValueError, OSError, yaml.YAMLError, RecursionError) as error:
        raise ValueError(f"{path}: {error}") from error
