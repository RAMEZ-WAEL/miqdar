"""Consistency of the add-on sources that needs no Odoo. It replaces no runtime test."""
import ast
import csv
import filecmp
import json
from pathlib import Path
import re
import unittest
import xml.etree.ElementTree as ET

from tests.support import ADDONS, ROOT
from tools import i18n_build, render_verification

MODULES = sorted(path.parent.name for path in ADDONS.glob("*/__manifest__.py"))
COMMON = {"id", "display_name", "create_uid", "create_date", "write_uid", "write_date"}
MAIL = {"activity_ids", "message_ids", "message_follower_ids", "activity_state"}
EXTERNAL = {"base", "uom", "account", "project", "purchase", "sales_team", "portal", "mail", "web", "sale"}


def manifest(module):
    return ast.literal_eval((ADDONS / module / "__manifest__.py").read_text("utf-8"))


def source_models():
    """Fields and methods of every Miqdar model, merged over ``_inherit``."""
    models = {}
    for path in ADDONS.rglob("*.py"):
        if "tests" in path.parts:
            continue
        for owner in ast.parse(path.read_text("utf-8")).body:
            if not isinstance(owner, ast.ClassDef):
                continue
            names, fields, methods = {}, {}, set()
            for node in owner.body:
                if isinstance(node, ast.FunctionDef):
                    methods.add(node.name)
                if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                    target, value = node.targets[0].id, node.value
                    if target in ("_name", "_inherit"):
                        names[target] = ast.literal_eval(value)
                    elif isinstance(value, ast.Call) and getattr(getattr(value.func, "value", None), "id", "") == "fields":
                        comodel = value.args[0].value if value.args and isinstance(value.args[0], ast.Constant) else None
                        fields[target] = comodel if value.func.attr in i18n_build.RELATIONAL else None
            name = names.get("_name") or names.get("_inherit")
            if isinstance(name, str) and name.startswith("miqdar."):
                entry = models.setdefault(name, {"fields": {}, "methods": set(), "mail": False})
                entry["fields"].update(fields)
                entry["methods"] |= methods
                entry["mail"] |= "mail.thread" in str(names.get("_inherit"))
    return models


class Sources(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.models = source_models()
        cls.xmlids = set()
        for path in cls.data_files():
            module = path.relative_to(ADDONS).parts[0]
            for node in ET.parse(path).iter():
                if node.tag in ("record", "template", "menuitem") and node.get("id"):
                    cls.xmlids.add(f"{module}.{node.get('id')}")
        cls.xmlids |= {f"miqdar_core.model_{name.replace('.', '_')}" for name in cls.models}

    @staticmethod
    def data_files():
        return [ADDONS / module / name for module in MODULES for name in manifest(module)["data"] if name.endswith(".xml")]

    def test_manifests_list_every_data_file(self):
        for module in MODULES:
            folder, listed = ADDONS / module, set(manifest(module)["data"])
            for name in listed:
                self.assertTrue((folder / name).is_file(), f"{module}/{name}")
            present = {path.relative_to(folder).as_posix() for path in folder.rglob("*")
                       if path.suffix in (".xml", ".csv") and not {"static", "tests"} & set(path.parts)
                       and module != "miqdar_demo"}
            self.assertEqual(present - listed, set(), module)

    def test_dependencies_point_one_way(self):
        order = ["miqdar_core", "miqdar_billing", "miqdar_portal", "miqdar_cost", "miqdar_demo"]
        self.assertEqual(sorted(order), MODULES)
        for module in MODULES:
            for dependency in manifest(module)["depends"]:
                if dependency in order:
                    self.assertLess(order.index(dependency), order.index(module))

    def test_every_model_has_access_rows(self):
        restricted, granted = set(), set()
        for module in MODULES:
            path = ADDONS / module / "security" / "ir.access.csv"
            if not path.exists():
                continue
            with path.open(encoding="utf-8", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len({row["id"] for row in rows}), len(rows))
            for row in rows:
                self.assertIn(row["model_id"], self.models, row["id"])
                self.assertLessEqual(set(row["operation"]), set("crud"))
                if row["domain"]:
                    ast.parse(row["domain"], mode="eval")
                if row["group_id/id"]:
                    self.assertIn(row["group_id/id"], self.xmlids)
                    granted.add(row["model_id"])
                else:
                    restricted.add(row["model_id"])
        concrete = {name for name in self.models if name != "miqdar.guarded.mixin"}
        self.assertEqual(granted, concrete)
        self.assertEqual(restricted, concrete)

    def test_references_exist(self):
        pattern = re.compile(r"""(?:ref\('|ref="|action="|parent="|inherit_id="|t-call="|%\()((?:\w+\.)?\w+)""")
        for path in self.data_files():
            module = path.relative_to(ADDONS).parts[0]
            for name in pattern.findall(path.read_text("utf-8")):
                full = name if "." in name else f"{module}.{name}"
                if full.split(".")[0] not in EXTERNAL:
                    self.assertIn(full, self.xmlids, path.name)

    def test_views_use_known_fields_and_methods(self):
        for path in self.data_files():
            for record in ET.parse(path).iter("record"):
                if record.get("model") != "ir.ui.view":
                    continue
                values = {field.get("name"): field for field in record.findall("field")}
                self.check_view(values["arch"], values["model"].text, record.get("id"))

    def check_view(self, node, model, view):
        if model not in self.models:
            return
        info = self.models[model]
        known = set(info["fields"]) | COMMON | (MAIL if info["mail"] else set())
        for child in node:
            inner = model
            if child.tag == "field" and child.get("name"):
                self.assertIn(child.get("name"), known, f"{view}: {model}")
                inner = info["fields"].get(child.get("name")) or model
            if child.tag == "button" and child.get("type") == "object":
                self.assertIn(child.get("name"), info["methods"], f"{view}: {model}")
            for attribute in ("invisible", "readonly", "required", "decoration-danger", "decoration-warning",
                              "decoration-muted", "decoration-success"):
                if child.get(attribute):
                    names = {item.id for item in ast.walk(ast.parse(child.get(attribute).strip(), mode="eval"))
                             if isinstance(item, ast.Name)}
                    self.assertLessEqual(names, known | {"parent", "context", "context_today", "uid"}, f"{view}: {attribute}")
            self.check_view(child, inner, view)

    def test_oracle_copies_are_identical(self):
        packaged = ADDONS / "miqdar_demo" / "tests" / "oracle"
        for path in (ROOT / "tests" / "oracle").rglob("*"):
            if path.is_file() and path.name != "__init__.py" and "__pycache__" not in path.parts:
                other = packaged / path.relative_to(ROOT / "tests" / "oracle")
                self.assertTrue(filecmp.cmp(path, other, shallow=False), path.name)

    def test_the_engine_does_not_import_the_oracle_or_odoo(self):
        for path in (ADDONS / "miqdar_core" / "engine").glob("*.py"):
            self.assertNotRegex(path.read_text("utf-8"), r"(?m)^\s*(from|import)\s+(odoo|tests|reference)")

    def test_no_published_amount_in_the_product(self):
        """The certified figures of the story may exist in tests and documents only."""
        pattern = re.compile(r"\b(?:170_?000|140_?000|130_?000|470_?000|580_?000|300_?000|240_?000|210_?000)\b")
        for module in MODULES:
            for path in (ADDONS / module).rglob("*.py"):
                if "tests" not in path.parts:
                    self.assertIsNone(pattern.search(path.read_text("utf-8")), path.name)

    def test_no_wording_comes_from_a_style_sheet(self):
        """Regression: phone labels taken from data attributes stayed English in Arabic."""
        for path in ADDONS.glob("*/static/src/**/*.scss"):
            self.assertNotIn("attr(", path.read_text("utf-8"), path.name)

    def test_arabic_catalogues_are_complete(self):
        self.assertEqual(i18n_build.main(["--check"]), 0)

    def test_verification_page_matches_its_evidence(self):
        evidence = json.loads((ROOT / "docs" / "evidence.json").read_text("utf-8"))
        self.assertEqual((ROOT / "docs" / "verification.md").read_text("utf-8"), render_verification.render(evidence))


if __name__ == "__main__":
    unittest.main()
