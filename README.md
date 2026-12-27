# GrantDelta

**What access changes if we merge this YAML?** GrantDelta is an offline Python CLI that compares Kubernetes RBAC snapshots and traces changed permissions to the bindings behind them.

In the [example change](examples/after.yaml), a service account gains permission to patch deployments. The smaller edit is easy to miss. Removing a single `resourceNames` line widens access from [one named ConfigMap](examples/before.yaml) to every ConfigMap in staging.

```diff
2 added, 1 removed
+ ServiceAccount:ci:reporter  get configmaps  namespace=staging
    via RoleBinding/release-check -> ClusterRole/release-reader
+ ServiceAccount:ci:reporter  patch deployments.apps  namespace=staging
    via RoleBinding/release-check -> ClusterRole/release-reader
- ServiceAccount:ci:reporter  list deployments.apps  namespace=staging
    via RoleBinding/release-check -> ClusterRole/release-reader
```

## Try it

Use Python 3.11 or newer in a virtual environment. No cluster credentials or network access are needed after installation.

```sh
git clone https://github.com/zynthose/grantdelta.git
cd grantdelta
python -m pip install .
grantdelta examples/before.yaml examples/after.yaml
```

For a CI review step, compare two rendered snapshots and preserve the machine-readable report.

```sh
grantdelta examples/before.yaml examples/after.yaml --format json --fail-on-add > changes.json
```

This example intentionally exits **1**. Replace the two files with snapshots from your base and proposed revisions. Treat an input error as a failed review.

| Exit | Meaning |
| --- | --- |
| 0 | Comparison succeeded. The optional gate passed or was disabled. |
| 1 | At least one addition with `--fail-on-add` enabled. |
| 2 | Input, usage or unsupported manifest error. Diagnostics go to stderr. |

## How the comparison works

1. [Load](grantdelta/loader.py) each multi-document YAML stream using a restricted PyYAML safe loader. Index roles by kind, namespace and name before resolving any references. Document order does not matter.
2. Expand a bound rule into tuples of subject, binding scope, verb, API group, resource and optional resource name. Each tuple retains all bindings that grant it.
3. [Compare](grantdelta/model.py) in both directions. Exact matches drop out first. For each remaining tuple, look up possible covering patterns in a hash table. At most 48 combinations cover a single tuple, even when the snapshot contains thousands of rules.
4. Suppress redundant entries. If a binding is renamed or a second binding grants identical access, the report stays empty. Widening from a named resource to unrestricted access shows one addition. Reversing that change shows one removal.

The JSON format uses `"*"` for cluster binding scope, `""` for the core API group and `null` for an unrestricted resource name. The arrays are sorted for reproducible CI output.

## Scope and limits

- Supply **complete, prevalidated** `rbac.authorization.k8s.io/v1` resource manifests, separated by `---`. Include every referenced Role and ClusterRole, even built-ins. Specify namespaces on Roles and RoleBindings, and explicit lists for rules and subjects. Use `subjects: []` to represent an empty binding.
- Supports direct User, Group and ServiceAccount subjects, RoleBindings, ClusterRoleBindings, resource rules, wildcards and subresources. A RoleBinding to a ClusterRole retains the binding namespace. See the [Kubernetes RBAC reference](https://kubernetes.io/docs/reference/access-authn-authz/rbac/).
- The report compares **declared grant patterns**. It cannot establish what a running API server will authorize. It does not discover cluster-scoped resources, expand group memberships, model admission decisions, validate Kubernetes schemas or evaluate verb-specific request restrictions.
- Missing references, aggregated roles, non-resource URL rules, duplicate keys, YAML aliases, mixed non-RBAC objects and empty files raise input errors. Each file is limited to 2 MB and 100,000 expanded tuples before deduplication.
- Run on trusted, rendered manifests. In CI, install a reviewed copy of the tool and supply policy files as data. Reports include subject and resource names.

## Development

```sh
python -m pip install -e .
python -m unittest discover -s tests -v
```

[The tests](tests/test_grantdelta.py) exercise scope changes, redundant bindings, wildcard coverage, invalid snapshots, deterministic comparisons and CLI exit codes. [GitHub Actions](.github/workflows/tests.yml) installs the package and runs the sample on Python 3.11 and 3.13.
