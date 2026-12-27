"""Command-line interface with stable JSON output and optional CI gating."""

import argparse
import json
import sys
from pathlib import Path

from .loader import load
from .model import compare


def render(report):
    lines = [f"{len(report['added'])} added, {len(report['removed'])} removed"]
    for collection, sign in (("added", "+"), ("removed", "-")):
        for item in report[collection]:
            resource = item["resource"]
            if item["group"]:
                resource += "." + item["group"]
            if item["resourceName"]:
                resource += " [name=" + item["resourceName"] + "]"
            scope = "cluster" if item["scope"] == "*" else "namespace=" + item["scope"]
            lines.append(f"{sign} {item['subject']}  {item['verb']} {resource}  {scope}")
            lines.extend(f"    via {route}" for route in item["via"])
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Compare two rendered Kubernetes RBAC snapshots.")
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--format", choices=["text", "json"], default="text")
    parser.add_argument("--fail-on-add", action="store_true", help="exit 1 for added grants")
    args = parser.parse_args(argv)
    try:
        report = compare(load(args.before), load(args.after))
    except ValueError as error:
        print(f"grantdelta: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2) if args.format == "json" else render(report))
    return int(args.fail_on_add and bool(report["added"]))
