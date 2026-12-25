#!/usr/bin/env python3
"""Build and check the Arabic catalogues without starting Odoo.

    python3 tools/i18n_build.py            write addons/*/i18n/ar.po
    python3 tools/i18n_build.py --check    fail if a catalogue is missing or outdated
    python3 tools/i18n_build.py --missing  list source terms that have no Arabic text

The extraction follows the rules of odoo/tools/translate.py for the constructs this
project uses. It was compared once with Odoo's own export: only labels that Odoo
translates itself, module names and the name of the scheduled job differ.
"""
import argparse
import ast
import csv
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent.parent
MODULES = ("miqdar_core", "miqdar_billing", "miqdar_portal", "miqdar_cost")
TERMS = ROOT / "tools" / "ar_terms.csv"
INLINE = {"abbr", "b", "bdi", "bdo", "br", "cite", "code", "data", "del", "dfn", "em", "font", "i", "ins", "kbd", "mark",
          "math", "meter", "output", "progress", "q", "ruby", "s", "samp", "small", "span", "strong", "sub", "sup",
          "time", "u", "var", "wbr", "text"}
VIEW_ATTRS = {"string", "add-label", "help", "sum", "avg", "confirm", "placeholder", "alt", "title", "aria-label",
              "value_label", "data-tooltip", "label", "confirm-label", "cancel-label", "confirm-title"}
OWL_ATTRS = {"alt", "aria-label", "aria-placeholder", "aria-roledescription", "aria-valuetext", "data-tooltip",
             "label", "placeholder", "title"}
RECORD_FIELDS = {
    "res.groups": ("name", "comment"), "res.groups.privilege": ("name",), "ir.actions.act_window": ("name", "help"),
    "ir.actions.report": ("name",), "portal.entry": ("name", "description")}
RELATIONAL = {"Many2one", "One2many", "Many2many"}


class Catalogue(dict):
    """Source text to the set of places that use it."""

    def add(self, text, kind, place):
        text = (text or "").strip()
        if text and re.search(r"[^\W\d_]", text):
            self.setdefault(text, set()).add((kind, place))


def constant(node):
    """The value of a literal string, including adjacent and concatenated pieces."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = constant(node.left), constant(node.right)
        return left + right if left is not None and right is not None else None
    return None


def default_label(name):
    for suffix in ("_ids", "_id"):
        if name.endswith(suffix):
            name = name[:-len(suffix)]
            break
    return name.replace("_", " ").title()


def python_terms(module, path, found):
    tree = ast.parse(path.read_text("utf-8"))
    constants = {}
    place = f"code:addons/{path.relative_to(ROOT / 'addons').as_posix()}:0"
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "_" and node.args:
            text = constant(node.args[0])
            if text is None:
                raise SystemExit(f"{path}: the text of a translated message must be literal (line {node.lineno})")
            found.add(text, "python", place)
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.List):
            constants[node.targets[0].id] = node.value
    for owner in (node for node in tree.body if isinstance(node, ast.ClassDef)):
        model_terms(module, owner, constants, found)


def model_terms(module, owner, constants, found):
    values = {node.targets[0].id: node.value for node in owner.body
              if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)}
    model = constant(values.get("_name")) or constant(values.get("_inherit"))
    if not model:
        return
    slug = model.replace(".", "_")
    if "_name" in values:
        found.add(constant(values.get("_description")), None, f"model:ir.model,name:{module}.model_{slug}")
    for name, value in values.items():
        if not isinstance(value, ast.Call) or not isinstance(value.func, ast.Attribute):
            continue
        base, kind = getattr(value.func.value, "id", ""), value.func.attr
        options = {item.arg: item.value for item in value.keywords}
        if base == "models" and kind in ("Constraint", "UniqueIndex") and len(value.args) > 1:
            found.add(constant(value.args[1]), None,
                      f"model:ir.model.constraint,message:{module}.constraint_{slug}{name}")
        if base != "fields":
            continue
        position = 1 if kind in RELATIONAL or kind == "Selection" else 0
        if kind == "One2many":
            position = 2
        label = constant(options.get("string")) or (
            constant(value.args[position]) if len(value.args) > position else None) or default_label(name)
        found.add(label, None, f"model:ir.model.fields,field_description:{module}.field_{slug}__{name}")
        found.add(constant(options.get("help")), None, f"model:ir.model.fields,help:{module}.field_{slug}__{name}")
        choices = value.args[0] if kind == "Selection" and value.args else options.get("selection")
        if isinstance(choices, ast.Name):
            choices = constants.get(choices.id)
        for choice in getattr(choices, "elts", []):
            key, text = (constant(item) for item in choice.elts)
            found.add(text, None, f"model:ir.model.fields.selection,name:{module}.selection__{slug}__{name}__{key}")


def is_whole(node):
    """An inline element without directives is translated together with its sentence."""
    return node.tag in INLINE and not any(key.startswith("t-") or key == "groups" for key in node.attrib) \
        and all(map(is_whole, node))


def markup(node):
    tail, node.tail = node.tail, None
    text = ET.tostring(node, encoding="unicode")
    node.tail = tail
    return text


def view_terms(node, emit):
    if node.get("t-translation") == "off" or node.tag == "attribute" and node.get("name") not in VIEW_ATTRS:
        return
    children, position = list(node), 0
    while True:
        run = [children[position - 1].tail if position else node.text]
        words = bool((run[0] or "").strip())
        while position < len(children) and is_whole(children[position]):
            child = children[position]
            run += [markup(child), child.tail]
            words = words or bool("".join(child.itertext()).strip() or (child.tail or "").strip())
            position += 1
        if words:
            emit("".join(part or "" for part in run))
        if position >= len(children):
            break
        view_terms(children[position], emit)
        position += 1
    for key, value in node.attrib.items():
        if key in VIEW_ATTRS:
            emit(value)


def owl_terms(node, emit):
    if node.get("t-translation") == "off":
        return
    emit(node.text)
    for key, value in node.attrib.items():
        if key in OWL_ATTRS:
            emit(value)
    for child in node:
        owl_terms(child, emit)
        emit(child.tail)


def xml_terms(module, path, found):
    tree = ET.parse(path)
    if "static" in path.parts:
        place = f"code:addons/{path.relative_to(ROOT / 'addons').as_posix()}:0"
        owl_terms(tree.getroot(), lambda text: found.add(text, "javascript", place))
        return
    for record in tree.iter("record"):
        model, xmlid = record.get("model"), f"{module}.{record.get('id')}"
        for field in record.findall("field"):
            if model == "ir.ui.view" and field.get("name") == "arch":
                place = f"model_terms:ir.ui.view,arch_db:{xmlid}"
                for child in field:
                    view_terms(child, lambda text, place=place: found.add(text, None, place))
            elif field.get("name") in RECORD_FIELDS.get(model, ()):
                kind = "model_terms" if field.get("type") == "html" else "model"
                if kind == "model":
                    found.add(field.text, None, f"model:{model},{field.get('name')}:{xmlid}")
                else:
                    place = f"model_terms:{model},{field.get('name')}:{xmlid}"
                    view_terms(field, lambda text, place=place: found.add(text, None, place))
    for template in tree.iter("template"):
        place = f"model_terms:ir.ui.view,arch_db:{module}.{template.get('id')}"
        for child in template:
            view_terms(child, lambda text, place=place: found.add(text, None, place))
        view_text = (template.text or "").strip()
        found.add(view_text, None, place)
    for menu in tree.iter("menuitem"):
        found.add(menu.get("name"), None, f"model:ir.ui.menu,name:{module}.{menu.get('id')}")


def collect(module):
    found = Catalogue()
    folder = ROOT / "addons" / module
    for path in sorted(folder.rglob("*.py")):
        if "tests" not in path.parts:
            python_terms(module, path, found)
    for path in sorted(folder.rglob("*.xml")):
        xml_terms(module, path, found)
    for path in sorted(folder.rglob("static/src/**/*.js")):
        place = f"code:addons/{path.relative_to(ROOT / 'addons').as_posix()}:0"
        for match in re.finditer(r'\b_t\(\s*"((?:[^"\\]|\\.)*)"', path.read_text("utf-8")):
            found.add(match[1], "javascript", place)
    return found


def quoted(text):
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("\t", "\\t")
    if "\n" not in escaped:
        return f'"{escaped}"'
    return '""\n' + "\n".join(f'"{part}"' for part in escaped.replace("\n", "\\n\n").split("\n") if part)


def render(module, found, terms):
    lines = [
        "# Arabic translation of Odoo module", "# This file contains the translation of the following modules:",
        f"# \t* {module}", "msgid \"\"", "msgstr \"\"", '"Project-Id-Version: Odoo Server 20.0\\n"',
        '"Language: ar\\n"', '"MIME-Version: 1.0\\n"', '"Content-Type: text/plain; charset=UTF-8\\n"',
        '"Content-Transfer-Encoding: 8bit\\n"',
        '"Plural-Forms: nplurals=6; plural=n==0 ? 0 : n==1 ? 1 : n==2 ? 2 : n%100>=3 && n%100<=10 ? 3 : n%100>=11 ? 4 : 5;\\n"',
        ""]
    for text, places in sorted(found.items()):
        lines.append(f"#. module: {module}")
        lines += [f"#. odoo-{kind}" for kind in sorted({kind for kind, _ in places if kind})]
        lines += [f"#: {place}" for place in sorted({place for _, place in places})]
        if any(kind == "python" for kind, _ in places) and re.search(r"%[(s]", text):
            lines.append("#, python-format")
        lines += [f"msgid {quoted(text)}", f"msgstr {quoted(terms.get(text, ''))}", ""]
    return "\n".join(lines)


def read_terms():
    if not TERMS.exists():
        return {}
    with TERMS.open(encoding="utf-8", newline="") as stream:
        return {row["en"]: row["ar"] for row in csv.DictReader(stream)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--missing", action="store_true")
    options = parser.parse_args(argv)
    terms, used, status = read_terms(), set(), 0
    for module in MODULES:
        found = collect(module)
        used |= set(found)
        missing = sorted(set(found) - set(terms))
        if options.missing:
            print("\n".join(missing))
            continue
        content, target = render(module, found, terms), ROOT / "addons" / module / "i18n" / "ar.po"
        if missing:
            print(f"{module}: {len(missing)} terms have no Arabic text", file=sys.stderr)
            status = 1
        if options.check:
            if not target.exists() or target.read_text("utf-8") != content:
                print(f"{module}: ar.po is outdated, run tools/i18n_build.py", file=sys.stderr)
                status = 1
        else:
            target.parent.mkdir(exist_ok=True)
            target.write_text(content, "utf-8")
    if unused := set(terms) - used:
        print(f"{len(unused)} Arabic terms are no longer used: {sorted(unused)[:5]}", file=sys.stderr)
        status = 0 if options.missing else 1
    return status


if __name__ == "__main__":
    raise SystemExit(main())
