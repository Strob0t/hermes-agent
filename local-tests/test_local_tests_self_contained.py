"""The image does not ship the tests package, so no module in local-tests may import it."""
import ast
from pathlib import Path


def _is_tests(name):
    return name == "tests" or name.startswith("tests.")


def test_local_tests_do_not_import_the_tests_package():
    offenders = []
    for path in sorted(Path(__file__).parent.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
            if (isinstance(node, ast.Import) and any(_is_tests(alias.name) for alias in node.names)) or (
                    isinstance(node, ast.ImportFrom) and node.level == 0 and _is_tests(node.module or "")):
                offenders.append(f"{path.name}:{node.lineno}")
    assert not offenders, f"local-tests import the tests package: {offenders}"
