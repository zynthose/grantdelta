"""Compare symbolic grants while retaining the binding behind each finding."""

from dataclasses import dataclass
from itertools import product


@dataclass(frozen=True, order=True)
class Grant:
    subject: str
    scope: str  # "*" means a ClusterRoleBinding.
    verb: str
    group: str  # The core API group is the empty string.
    resource: str
    name: str  # Empty means unrestricted. A literal "*" here is a name.

    def covering_patterns(self):
        """Generate possible supersets for indexed lookup, independent of policy size."""
        resources = {self.resource, "*"}
        if "/" in self.resource:
            resources.add("*/" + self.resource.split("/", 1)[1])
        for fields in product(
            {self.scope, "*"}, {self.verb, "*"}, {self.group, "*"},
            resources, {self.name, ""},
        ):
            yield Grant(self.subject, *fields)


Snapshot = dict[Grant, set[str]]


def uncovered(source: Snapshot, target: Snapshot) -> list[dict]:
    """Return target grants that lack a covering source grant."""
    changes = []
    for grant in sorted(target.keys() - source.keys()):
        if any(pattern in source for pattern in grant.covering_patterns()):
            continue
        # Show only the broadest new pattern when a snapshot has redundant grants.
        if any(p != grant and p in target for p in grant.covering_patterns()):
            continue
        changes.append({
            "subject": grant.subject,
            "scope": grant.scope,
            "verb": grant.verb,
            "group": grant.group,
            "resource": grant.resource,
            "resourceName": grant.name or None,
            "via": sorted(target[grant]),
        })
    return changes


def compare(before: Snapshot, after: Snapshot) -> dict:
    return {"added": uncovered(before, after), "removed": uncovered(after, before)}
