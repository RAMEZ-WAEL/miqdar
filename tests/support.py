"""Load the pure engine without importing Odoo or the add-on package."""
import importlib.util
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
ADDONS = ROOT / "addons"


def load_engine():
    name = "miqdar_engine"
    if name not in sys.modules:
        folder = ADDONS / "miqdar_core" / "engine"
        spec = importlib.util.spec_from_file_location(
            name, folder / "__init__.py", submodule_search_locations=[str(folder)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]
