import ast
import pathlib
import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def cime_resubmit_stop_n():
    """Pull cime_resubmit_stop_n() out of model_ELM/main.py by source.
    Importing main.py would pull in netCDF4/xarray/geopy and CIME-oriented
    side effects (see tests/test_import_smoke.py), none of which this
    pure-arithmetic helper needs."""
    source = (REPO_ROOT / "model_ELM" / "main.py").read_text()
    tree = ast.parse(source)
    func = next(node for node in tree.body
                if isinstance(node, ast.FunctionDef) and node.name == "cime_resubmit_stop_n")
    namespace = {}
    exec(compile(ast.Module(body=[func], type_ignores=[]), "main.py", "exec"), namespace)
    return namespace["cime_resubmit_stop_n"]


@pytest.mark.parametrize("run_n, resubmit_years, expected", [
    (200, 0, 200),     # resubmission disabled
    (200, 200, 200),   # one segment covers the run
    (200, 500, 200),
    (200, 100, 100),   # evenly divisible
    (400, 100, 100),
    (164, 100, 82),    # 1850-2013 transient: largest divisor <= 100
    (164, 50, 41),
    (163, 100, 1),     # prime run length degenerates to 1-year segments
])
def test_cime_resubmit_stop_n(cime_resubmit_stop_n, run_n, resubmit_years, expected):
    stop_n = cime_resubmit_stop_n(run_n, resubmit_years)
    assert stop_n == expected
    assert run_n % stop_n == 0
