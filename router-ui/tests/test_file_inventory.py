"""File inventory sync guard: FILE-INVENTORY.md must match the code tree.

Contract (mirrored in the FILE-INVENTORY.md header):
  - scope dirs (every file under them must be documented):
      router-ui/, scripts/, router-config/,
      packages/ui/components/scheduler/,
      packages/ui/composables/scheduler/
  - explicit scope files (the rest of the self-developed files):
      see SCOPE_FILES below;
  - a documented directory prefix covers the files below it, EXCEPT the
    scope root dirs themselves and generic ancestors (packages,
    packages/ui, packages/ui/pages, ...): those appear in the scope
    declaration / fallback clause and must not pass for a per-file
    registration;
  - every backtick span containing '/' must resolve to an existing file
    or directory under the repo root; in the dev workspace (marked by
    router-env.md at the workspace root) it may also resolve there.
    Workspace-only paths (WORKSPACE_ONLY_PREFIXES, e.g. router-data/...)
    are skipped in a clean repo checkout such as CI, where the dev
    workspace does not exist;
  - local-only files ignored by .gitignore (dev-config.json,
    dev-recommend.json, *.log, dev-data/, DEPLOYED, *.tar.gz) are not part
    of the inventory scope and are skipped by the walker.

Run (from router-ui/):  python -m unittest discover -s tests
CI: .github/workflows/unit-tests.yml, job router-ui-python (Python 3.9).
"""

import io
import os
import re
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TESTS_DIR)  # router-ui/
REPO = os.path.dirname(ROOT)  # metacubexd-src/
WORKSPACE = os.path.dirname(REPO)  # dev workspace root
DOC_PATH = os.path.join(REPO, "FILE-INVENTORY.md")

# posix literals on purpose: doc spans use '/' and Windows os.path.join
# would produce backslashes that never match them.
SCOPE_DIRS = [
    "router-ui",
    "scripts",
    "router-config",
    "packages/ui/components/scheduler",
    "packages/ui/composables/scheduler",
]
SCOPE_FILES = [
    "FILE-INVENTORY.md",
    ".gitignore",
    ".github/workflows/unit-tests.yml",
    "packages/ui/pages/scheduler.vue",
    "packages/ui/pages/proxies.vue",
    "packages/ui/composables/useSchedulerApi.ts",
    "packages/ui/composables/useProxyNode.ts",
    "packages/ui/composables/useEffectiveNodeData.ts",
    "packages/ui/components/Sidebar.vue",
    "packages/ui/components/MobileBottomNav.vue",
    "packages/ui/components/Latency.vue",
    "packages/ui/components/ProxyNodeCard.vue",
    "packages/ui/components/ProxiesSortSelect.vue",
    "packages/ui/stores/backendNodes.ts",
    "packages/ui/utils/nodeScoring.ts",
    "packages/ui/utils/index.ts",
    "packages/ui/utils/__tests__/nodeScoring.spec.ts",
    "packages/ui/i18n/locales/ar.json",
    "packages/ui/i18n/locales/en.json",
    "packages/ui/i18n/locales/fa.json",
    "packages/ui/i18n/locales/fr.json",
    "packages/ui/i18n/locales/ja.json",
    "packages/ui/i18n/locales/ko.json",
    "packages/ui/i18n/locales/ru.json",
    "packages/ui/i18n/locales/zh.json",
]
# Ancestors that may appear in the scope declaration / fallback clause
# without counting as a per-file registration for the files below them.
GENERIC_ANCESTORS = set(SCOPE_DIRS) | {"metacubexd-src", "packages"}
for _f in SCOPE_FILES:
    _parts = _f.split("/")
    GENERIC_ANCESTORS.update("/".join(_parts[:i]) for i in range(1, len(_parts)))
SKIP_DIR_NAMES = {
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    "node_modules",
    ".git",
    ".nuxt",
    ".output",
    "dist",
    "coverage",
    "dev-data",
}
# local-only files from the repo .gitignore: never part of the inventory
SKIP_FILE_NAMES = {"DEPLOYED", "dev-config.json", "dev-recommend.json"}
SKIP_FILE_SUFFIXES = (".log", ".tar.gz", ".pyc", ".pyo")
# global paths that only exist in the dev workspace, never in the repo
WORKSPACE_ONLY_PREFIXES = ("router-data",)
DEV_WORKSPACE_MARKER = "router-env.md"
# spans containing any of these are treated as globs / commands / URLs
SKIP_CHARS = set("*?{}<>|=\\ \t")


def _norm(span):
    """Normalize a doc span to a repo-relative posix path when possible."""
    span = span.strip()
    if span.startswith("./"):
        span = span[2:]
    if span.startswith("metacubexd-src/"):
        span = span[len("metacubexd-src/"):]
    return span.rstrip("/")


def _span_covers(span, rel, generics=GENERIC_ANCESTORS):
    if span == rel:
        return True
    if not rel.startswith(span + "/"):
        return False
    return span not in generics


def _path_like(span):
    if "/" not in span:
        return False
    if span.startswith("/") or "://" in span:
        return False
    if any(c in span for c in SKIP_CHARS):
        return False
    return True


def _doc_spans(text):
    return [m.group(1) for m in re.finditer(r"`([^`\n]+)`", text)]


def _workspace_only(span):
    return any(
        span == p or span.startswith(p + "/") for p in WORKSPACE_ONLY_PREFIXES
    )


def _skip_file(name):
    return name in SKIP_FILE_NAMES or name.endswith(SKIP_FILE_SUFFIXES)


def _skipped_path(span):
    """True for local-only paths that are documented as skipped, not present."""
    parts = span.split("/")
    return bool(parts) and (
        any(p in SKIP_DIR_NAMES for p in parts) or _skip_file(parts[-1])
    )


def _walk_scope(rel_dir):
    base = os.path.join(REPO, rel_dir.replace("/", os.sep))
    out = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIR_NAMES]
        for name in filenames:
            if _skip_file(name):
                continue
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, REPO).replace(os.sep, "/")
            out.append(rel)
    return out


def _dead_entries(spans, repo=REPO, workspace=WORKSPACE, dev_workspace=None):
    """Return path-like spans that resolve nowhere.

    dev_workspace=None auto-detects the dev workspace by its marker file.
    With dev_workspace=False (a clean repo checkout such as CI),
    workspace-only paths are unverifiable and are skipped; repo paths are
    still checked.
    """
    if dev_workspace is None:
        dev_workspace = os.path.isfile(os.path.join(workspace, DEV_WORKSPACE_MARKER))
    dead = []
    for s in sorted(set(spans)):
        if not _path_like(s):
            continue
        if _skipped_path(s):
            continue  # local-only ignored artifacts: documented, not committed
        if os.path.exists(os.path.join(repo, s.replace("/", os.sep))):
            continue
        if _workspace_only(s):
            if not dev_workspace:
                continue
            if os.path.exists(os.path.join(workspace, s.replace("/", os.sep))):
                continue
        dead.append(s)
    return dead


class FileInventorySyncTest(unittest.TestCase):
    def setUp(self):
        self.assertTrue(
            os.path.isfile(DOC_PATH),
            "FILE-INVENTORY.md missing at repo root (%s)" % REPO,
        )
        with io.open(DOC_PATH, encoding="utf-8") as f:
            self.doc = f.read()
        self.spans = [_norm(s) for s in _doc_spans(self.doc)]
        self.spans = [s for s in self.spans if s]

    # --- helper logic, proven without touching the tree ---
    def test_helpers(self):
        self.assertEqual(_norm("./router-ui/agent/"), "router-ui/agent")
        self.assertEqual(
            _norm("metacubexd-src/scripts/deploy-router-ui.py"),
            "scripts/deploy-router-ui.py",
        )
        self.assertTrue(
            _span_covers("router-ui/agent/vendor", "router-ui/agent/vendor/yaml/parser.py")
        )
        # scope roots and generic ancestors cover nothing
        self.assertFalse(_span_covers("router-ui", "router-ui/agent/web.py"))
        self.assertFalse(_span_covers("packages/ui", "packages/ui/pages/scheduler.vue"))
        self.assertFalse(
            _span_covers("packages/ui/pages", "packages/ui/pages/scheduler.vue")
        )
        # exact file mentions always count
        self.assertTrue(
            _span_covers("packages/ui/pages/scheduler.vue", "packages/ui/pages/scheduler.vue")
        )
        self.assertFalse(
            _span_covers("router-ui/agent/engine.py", "router-ui/agent/engine_rules.py")
        )
        self.assertTrue(_path_like("router-ui/agent/web.py"))
        self.assertTrue(_path_like("./router-data/"))
        self.assertFalse(_path_like("config.json"))
        self.assertFalse(_path_like("/opt/router-ui/config.json"))
        self.assertFalse(_path_like("https://example.com/x/y"))
        self.assertFalse(_path_like("packages/ui/*.vue"))
        self.assertFalse(_path_like("ruff check ."))
        self.assertTrue(_workspace_only("router-data/script-check"))
        self.assertTrue(_workspace_only("router-data"))
        self.assertFalse(_workspace_only("router-ui/agent/web.py"))
        self.assertTrue(_skip_file("DEPLOYED"))
        self.assertTrue(_skip_file("dev-config.json"))
        self.assertTrue(_skip_file("dev-recommend.json"))
        self.assertTrue(_skip_file("dev-server.log"))
        self.assertTrue(_skip_file("dummy.tar.gz"))
        self.assertFalse(_skip_file("web.py"))
        self.assertFalse(_skip_file("data.json"))
        self.assertTrue(_skipped_path("router-ui/dev-config.json"))
        self.assertTrue(_skipped_path("router-ui/DEPLOYED"))
        self.assertTrue(_skipped_path("router-ui/dev-data"))
        self.assertTrue(_skipped_path("router-ui/dev-data/config.json"))
        self.assertFalse(_skipped_path("router-ui/agent/web.py"))
        self.assertFalse(_skipped_path("router-ui/static/index.html"))

    def test_ci_checkout_skips_workspace_only_paths(self):
        spans = [
            "router-data/anything",  # workspace-only; unverifiable in CI
            "router-ui/agent/web.py",  # real repo path
            "router-ui/agent/no_such.py",  # repo typo must still be dead
        ]
        dead = _dead_entries(spans, dev_workspace=False)
        self.assertEqual(dead, ["router-ui/agent/no_such.py"])

    def test_dev_workspace_checks_workspace_only_paths(self):
        if not os.path.isfile(os.path.join(WORKSPACE, DEV_WORKSPACE_MARKER)):
            self.skipTest("not running inside the dev workspace")
        self.assertEqual(_dead_entries(["router-data/script-check"]), [])
        self.assertEqual(
            _dead_entries(["router-data/no_such_dir"]),
            ["router-data/no_such_dir"],
        )

    def test_every_scoped_file_is_documented(self):
        candidates = []
        for d in SCOPE_DIRS:
            candidates.extend(_walk_scope(d))
        candidates.extend(SCOPE_FILES)
        missing = [
            rel
            for rel in sorted(candidates)
            if not any(_span_covers(s, rel) for s in self.spans)
        ]
        self.assertEqual(
            missing,
            [],
            "files missing from FILE-INVENTORY.md (add an entry in the same "
            "commit that adds the file): %s" % missing,
        )

    def test_no_dead_entries(self):
        dead = _dead_entries(self.spans)
        self.assertEqual(
            dead,
            [],
            "FILE-INVENTORY.md references paths that do not exist under the "
            "repo root or the workspace root: %s" % dead,
        )


if __name__ == "__main__":
    unittest.main()
