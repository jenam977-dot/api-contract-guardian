"""Load OpenAPI specs (JSON natively; YAML via PyYAML if present, else a
built-in subset parser covering the constructs real-world specs use)."""
from __future__ import annotations

import json
import re
from pathlib import Path


class SpecError(Exception):
    pass


def load_spec(path: str | Path) -> dict:
    p = Path(path)
    if not p.exists():
        raise SpecError(f"file not found: {p}")
    text = p.read_text(encoding="utf-8")
    spec = parse_spec(text, p.suffix.lower())
    if not isinstance(spec, dict):
        raise SpecError(f"{p}: top level must be a mapping")
    version = str(spec.get("openapi") or spec.get("swagger") or "")
    if not version:
        raise SpecError(f"{p}: missing 'openapi' (or 'swagger') version field")
    if "paths" not in spec and "webhooks" not in spec:
        raise SpecError(f"{p}: no 'paths' section — is this an OpenAPI spec?")
    spec.setdefault("paths", {})
    return spec


def parse_spec(text: str, suffix: str = "") -> object:
    stripped = text.lstrip()
    if suffix == ".json" or stripped.startswith("{"):
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            raise SpecError(f"invalid JSON: {e}") from e
    try:
        import yaml  # type: ignore

        return yaml.safe_load(text)
    except ImportError:
        return parse_yaml_subset(text)
    except Exception as e:  # yaml.YAMLError without importing yaml types
        raise SpecError(f"invalid YAML: {e}") from e


# --------------------------------------------------------------------------
# Minimal YAML subset parser: nested mappings, sequences (incl. "- key: v"
# inline-map items), flow JSON values, quoted/plain scalars, block scalars,
# comments. Anchors/aliases are not supported (install PyYAML for those).
# --------------------------------------------------------------------------

def _strip_comment(line: str) -> str:
    in_s = in_d = False
    for i, ch in enumerate(line):
        if ch == "'" and not in_d:
            in_s = not in_s
        elif ch == '"' and not in_s:
            in_d = not in_d
        elif ch == "#" and not in_s and not in_d and (i == 0 or line[i - 1] in " \t"):
            return line[:i].rstrip()
    return line.rstrip()


def _scalar(raw: str):
    raw = raw.strip()
    if raw == "" or raw in ("~", "null", "Null", "NULL"):
        return None
    if raw in ("true", "True", "TRUE"):
        return True
    if raw in ("false", "False", "FALSE"):
        return False
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        if raw[0] == '"':
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                return raw[1:-1]
        return raw[1:-1].replace("''", "'")
    if raw[0] in "[{":
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            pass
        if raw.startswith("[") and raw.endswith("]"):
            inner = raw[1:-1].strip()
            return [_scalar(x) for x in inner.split(",")] if inner else []
        return raw
    try:
        return int(raw)
    except ValueError:
        pass
    try:
        return float(raw)
    except ValueError:
        return raw


_KEY_RE = re.compile(r"^([^:\s][^:]*?):(?:\s+(.*))?$")


def parse_yaml_subset(text: str):
    lines: list[tuple[int, str]] = []
    raw_lines = text.splitlines()
    i = 0
    while i < len(raw_lines):
        raw = raw_lines[i]
        i += 1
        if "\t" in raw[: len(raw) - len(raw.lstrip())]:
            raise SpecError("YAML with tab indentation is not supported by the "
                            "built-in parser; install PyYAML")
        line = _strip_comment(raw)
        if not line.strip() or line.strip() in ("---", "..."):
            continue
        indent = len(line) - len(line.lstrip(" "))
        lines.append((indent, line.strip()))
    if not lines:
        return None
    pos = [0]

    def peek():
        return lines[pos[0]] if pos[0] < len(lines) else None

    def parse_block(indent: int):
        first = peek()
        if first is None or first[0] < indent:
            return None
        if first[1].startswith("- ") or first[1] == "-":
            return parse_seq(first[0])
        if _KEY_RE.match(first[1]):
            return parse_map(first[0])
        pos[0] += 1
        return _scalar(first[1])

    def parse_seq(indent: int):
        out = []
        while True:
            cur = peek()
            if cur is None or cur[0] != indent or not (
                cur[1].startswith("- ") or cur[1] == "-"
            ):
                return out
            rest = cur[1][1:].strip()
            pos[0] += 1
            if not rest:
                nxt = peek()
                out.append(parse_block(nxt[0]) if nxt and nxt[0] > indent else None)
            elif _KEY_RE.match(rest):
                # "- key: value" opens a mapping whose indent is indent+2
                item_indent = indent + 2
                lines.insert(pos[0], (item_indent, rest))
                out.append(parse_map(item_indent))
            else:
                out.append(_scalar(rest))

    def parse_map(indent: int):
        out: dict = {}
        while True:
            cur = peek()
            if cur is None or cur[0] != indent:
                return out
            m = _KEY_RE.match(cur[1])
            if not m:
                return out
            key = str(_scalar(m.group(1).strip()))
            value = m.group(2)
            pos[0] += 1
            if value is None or value.strip() == "":
                nxt = peek()
                if nxt is not None and nxt[0] > indent:
                    out[key] = parse_block(nxt[0])
                elif nxt is not None and nxt[0] == indent and (
                    nxt[1].startswith("- ") or nxt[1] == "-"
                ):
                    out[key] = parse_seq(indent)  # YAML allows seq at key indent
                else:
                    out[key] = None
            elif value.strip() in ("|", ">", "|-", ">-", "|+", ">+"):
                parts = []
                while True:
                    nxt = peek()
                    if nxt is None or nxt[0] <= indent:
                        break
                    parts.append(nxt[1])
                    pos[0] += 1
                sep = "\n" if value.strip().startswith("|") else " "
                out[key] = sep.join(parts)
            else:
                out[key] = _scalar(value)
        return out

    result = parse_block(lines[0][0])
    return result


def resolve_ref(node, root: dict):
    """Return (resolved_node, ref_name_or_None) for a local $ref node."""
    seen = 0
    name = None
    while isinstance(node, dict) and "$ref" in node and seen < 20:
        ref = str(node["$ref"])
        if not ref.startswith("#/"):
            return node, ref  # external ref: compare by name only
        name = ref.rsplit("/", 1)[-1]
        cur: object = root
        for part in ref[2:].split("/"):
            part = part.replace("~1", "/").replace("~0", "~")
            if not isinstance(cur, dict) or part not in cur:
                return {}, name
            cur = cur[part]
        # sibling keys (OpenAPI 3.1) override the referenced object
        siblings = {k: v for k, v in node.items() if k != "$ref"}
        node = {**cur, **siblings} if isinstance(cur, dict) and siblings else cur
        seen += 1
    return node, name
