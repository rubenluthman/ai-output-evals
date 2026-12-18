import ast
import sys
from pathlib import Path

import ai_output_evals.pytest_reviews as plugin
import ai_output_evals.reviews as reviews


def imported(module):
    tree = ast.parse(Path(module.__file__).read_text())
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            modules.add(node.module.split(".")[0])
    return modules


def test_the_module_imports_only_the_standard_library_and_the_package():
    modules = imported(reviews)
    assert modules
    assert modules <= set(sys.stdlib_module_names) | {"ai_output_evals"}, modules


def test_the_plugin_imports_only_the_standard_library_the_package_and_pytest():
    modules = imported(plugin)
    assert "pytest" in modules
    assert modules <= set(sys.stdlib_module_names) | {"ai_output_evals", "pytest"}, modules
