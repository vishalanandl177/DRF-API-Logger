"""Discover native setting reads instead of treating arbitrary strings as reads."""

import ast
import re

NAME = re.compile(r"DRF_(?:API_LOGGER|LOGGER)_[A-Z_]+\Z")


def discover_settings(folder):
    reads, dynamic = {}, []
    for path in sorted(folder.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        parents = {
            child: parent
            for parent in ast.walk(tree)
            for child in ast.iter_child_nodes(parent)
        }
        for node in ast.walk(tree):
            name = None
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "settings"
            ):
                name = node.attr
            elif isinstance(node, ast.Call):
                func = node.func.id if isinstance(node.func, ast.Name) else ""
                if (
                    func in ("getattr", "hasattr")
                    and len(node.args) >= 2
                    and isinstance(node.args[0], ast.Name)
                    and node.args[0].id == "settings"
                ):
                    arg = node.args[1]
                    if isinstance(arg, ast.Constant):
                        name = arg.value
                    else:
                        parent = node
                        while parent in parents and not isinstance(
                            parent, (ast.FunctionDef, ast.AsyncFunctionDef)
                        ):
                            parent = parents[parent]
                        dynamic.append(
                            (
                                path.relative_to(folder).as_posix(),
                                getattr(parent, "name", "<module>"),
                            )
                        )
                elif (
                    func in ("_setting", "_as_bool", "_configured_list")
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                ):
                    name = node.args[0].value
            if isinstance(name, str) and NAME.fullmatch(name):
                reads.setdefault(name, []).append(
                    f"{path.relative_to(folder).as_posix()}:{node.lineno}"
                )
    return reads, sorted(set(dynamic))
