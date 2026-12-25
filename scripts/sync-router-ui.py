#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Check / sync the two router-ui source copies.

The scheduler agent lives in two places:

  <workspace>/router-ui/            working copy (root of the dev workspace)
  <repo>/router-ui/                 copy tracked by git (this repository)

They are kept identical by hand today, which drifts easily. This script makes
the drift visible (``--check``, default) and fixable (``--sync``).

Usage:
  python scripts/sync-router-ui.py --check
  python scripts/sync-router-ui.py --sync --from workspace
  python scripts/sync-router-ui.py --sync --from repo

Exit codes: 0 = identical / synced, 1 = differences found (check mode).
"""

import argparse
import filecmp
import os
import shutil
import sys

IGNORE_DIRS = {"__pycache__", "dev-data", ".ruff_cache", ".pytest_cache"}
IGNORE_PREFIXES = ("dev-",)
IGNORE_SUFFIXES = (".pyc", ".pyo", ".log")
IGNORE_NAMES = {"DEPLOYED"}


def is_ignored(name, is_dir):
    if name in IGNORE_DIRS and is_dir:
        return True
    if name in IGNORE_NAMES:
        return True
    if name.startswith(IGNORE_PREFIXES):
        return True
    if name.endswith(IGNORE_SUFFIXES):
        return True
    return False


def walk(root):
    out = set()
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not is_ignored(d, True)]
        rel_base = os.path.relpath(base, root)
        for name in files:
            if is_ignored(name, False):
                continue
            rel = name if rel_base == "." else os.path.join(rel_base, name)
            out.add(rel.replace(os.sep, "/"))
    return out


def compare(a_root, b_root):
    a_files = walk(a_root)
    b_files = walk(b_root)
    only_a = sorted(a_files - b_files)
    only_b = sorted(b_files - a_files)
    changed = []
    for rel in sorted(a_files & b_files):
        pa = os.path.join(a_root, rel)
        pb = os.path.join(b_root, rel)
        if not filecmp.cmp(pa, pb, shallow=False):
            changed.append(rel)
    return only_a, only_b, changed


def copy_tree(src_root, dst_root, rels):
    for rel in rels:
        src = os.path.join(src_root, rel)
        dst = os.path.join(dst_root, rel)
        os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
        shutil.copyfile(src, dst)


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.dirname(here)
    workspace = os.path.dirname(repo_root)

    parser = argparse.ArgumentParser(description="router-ui copy consistency check")
    parser.add_argument("--workspace", default=os.path.join(workspace, "router-ui"))
    parser.add_argument("--repo", default=os.path.join(repo_root, "router-ui"))
    parser.add_argument("--check", action="store_true", help="only report (default)")
    parser.add_argument("--sync", action="store_true", help="copy files across")
    parser.add_argument(
        "--from",
        dest="source",
        choices=("workspace", "repo"),
        default="workspace",
        help="which copy wins when --sync is used",
    )
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    a, b = os.path.abspath(args.workspace), os.path.abspath(args.repo)
    for label, path in (("workspace", a), ("repo", b)):
        if not os.path.isdir(path):
            print("missing %s copy: %s" % (label, path))
            return 2

    if os.path.samefile(a, b):
        if not args.quiet:
            print("single source: %s -> %s" % (a, os.path.realpath(a)))
        print("OK: single source (workspace router-ui is linked to the repo copy)")
        return 0

    only_a, only_b, changed = compare(a, b)
    if not args.quiet:
        print("workspace: %s" % a)
        print("repo     : %s" % b)
        if only_a:
            print("only in workspace (%d):" % len(only_a))
            for rel in only_a:
                print("  + " + rel)
        if only_b:
            print("only in repo (%d):" % len(only_b))
            for rel in only_b:
                print("  - " + rel)
        if changed:
            print("different content (%d):" % len(changed))
            for rel in changed:
                print("  ~ " + rel)

    identical = not only_a and not only_b and not changed
    if identical:
        print("OK: the two router-ui copies are identical")
        return 0

    if not args.sync:
        print("MISMATCH: %d file(s) differ; run with --sync to fix" % (
            len(only_a) + len(only_b) + len(changed)
        ))
        return 1

    if args.source == "workspace":
        src_root, dst_root = a, b
        rels = only_a + changed
    else:
        src_root, dst_root = b, a
        rels = only_b + changed
    copy_tree(src_root, dst_root, rels)
    print("synced %d file(s) from %s" % (len(rels), args.source))

    only_a, only_b, changed = compare(a, b)
    if only_a or only_b or changed:
        print("still different: %d/%d/%d" % (len(only_a), len(only_b), len(changed)))
        return 1
    print("OK: copies are now identical")
    return 0


if __name__ == "__main__":
    sys.exit(main())
