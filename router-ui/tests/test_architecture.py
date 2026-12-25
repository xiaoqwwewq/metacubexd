"""Hard modularity guard: no module or class may grow back into a monolith.

These limits are intentionally generous (the current largest module is
configcenter.py at ~2.9k lines, engine.py at ~3.1k lines), but they fail the
build before a file becomes unmaintainable again.
"""

import ast
import io
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGENT_DIR = os.path.join(ROOT, "agent")

MAX_MODULE_LINES = 3400
MAX_CLASS_METHODS = 120


class ArchitectureGuardTest(unittest.TestCase):
    def _python_files(self):
        return sorted(
            p
            for p in os.listdir(AGENT_DIR)
            if p.endswith(".py") and os.path.join(AGENT_DIR, p) != AGENT_DIR
        )

    def test_no_module_is_a_giant_file(self):
        offenders = []
        for name in self._python_files():
            path = os.path.join(AGENT_DIR, name)
            with io.open(path, encoding="utf-8") as f:
                lines = len(f.read().splitlines())
            if lines > MAX_MODULE_LINES:
                offenders.append("%s: %d lines" % (name, lines))
        self.assertEqual(
            offenders,
            [],
            "modules exceed %d lines; split them into mixins / helpers "
            "(see ARCHITECTURE.md): %s" % (MAX_MODULE_LINES, offenders),
        )

    def test_no_class_is_a_giant_class(self):
        offenders = []
        for name in self._python_files():
            path = os.path.join(AGENT_DIR, name)
            with io.open(path, encoding="utf-8") as f:
                tree = ast.parse(f.read(), filename=path)
            for cls in [n for n in tree.body if isinstance(n, ast.ClassDef)]:
                count = sum(
                    1 for n in cls.body if isinstance(n, ast.FunctionDef)
                )
                if count > MAX_CLASS_METHODS:
                    offenders.append(
                        "%s: %s has %d methods" % (name, cls.name, count)
                    )
        self.assertEqual(
            offenders,
            [],
            "classes exceed %d methods; move a coherent group into a mixin "
            "(see ARCHITECTURE.md): %s" % (MAX_CLASS_METHODS, offenders),
        )


if __name__ == "__main__":
    unittest.main()
