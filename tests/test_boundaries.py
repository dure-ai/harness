"""What the harness must not import: the scenario repository's package, and the modules that moved there."""

import ast
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
# The scenario repository's top-level module; the harness must run without it.
SCENARIOS_PACKAGE = "dure_scenarios"
# Every directory of this repository that holds Python code.
SOURCE_DIRS = ("src", "tests", "tools", "experiments", "scripts")


def _imported_names(path: Path) -> set[str]:
    """Every dotted name a file imports: `a.b` for `import a.b`, `a.b` and `a.b.c` for `from a.b import c`."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
            names |= {f"{node.module}.{alias.name}" for alias in node.names}
    return names


def _imports_of(packages: tuple[str, ...]) -> list[str]:
    """`<file>: <name>` for each import, in any source directory, of one of `packages` or below it."""
    return [
        f"{path.relative_to(REPO)}: {name}"
        for top in SOURCE_DIRS
        if (REPO / top).is_dir()
        for path in sorted((REPO / top).rglob("*.py"))
        for name in sorted(_imported_names(path))
        if any(name == m or name.startswith(m + ".") for m in packages)
    ]


def test_nothing_imports_the_scenario_package():
    assert _imports_of((SCENARIOS_PACKAGE,)) == []


# Modules that moved to the scenario repository: generation, review, migration and the stress
# variant builder. Only the naming contract (`harness.stress.groups`) stays.
MOVED = ("harness.generate", "harness.review", "harness.scenario.migrate", "harness.stress.build",
         "harness.stress.noise", "harness.stress.variant")


def test_nothing_imports_the_moved_modules():
    assert _imports_of(MOVED) == []
    for module in MOVED:
        where = REPO / "src" / Path(*module.split("."))
        # Source files only: git leaves an ignored __pycache__/ behind in an existing checkout.
        assert not where.with_suffix(".py").exists() and not any(where.rglob("*.py")), module
