"""AD-1 as an allowlist: the core imports only the standard library and itself.

The import-linter forbidden contract names packages the core must not use; this test catches any other one.
"""

import ast
import sys
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parent.parent / 'assistant' / 'core'


def _absolute_imports(path):
    tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            yield node.module


def _allowed(module):
    top = module.split('.')[0]
    if top == 'assistant':
        return module == 'assistant.core' or module.startswith('assistant.core.')
    return top in sys.stdlib_module_names


@pytest.mark.parametrize('path', sorted(CORE.rglob('*.py')), ids=lambda p: p.relative_to(CORE).as_posix())
def test_core_imports_only_the_standard_library_and_itself(path):
    outside = [module for module in _absolute_imports(path) if not _allowed(module)]
    assert not outside, f'{path.name} imports {outside}, outside the standard library and assistant.core (AD-1)'
