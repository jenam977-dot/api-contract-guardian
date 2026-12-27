"""Direction-aware OpenAPI contract diff.

The core idea most naive diff tools miss: requests and responses have
opposite compatibility rules (contravariance vs covariance).

* Tightening what a client may *send* (new required field, smaller enum,
  stricter maxLength) breaks existing clients.
* Loosening what a server may *return* (field removed, new enum value,
  wider type) breaks existing clients.
* The mirror-image changes are safe.

Every finding carries a severity, a stable rule code and a migration hint.
"""
from __future__ import annotations

import difflib
import math
import re
from dataclasses import dataclass, field

from .loader import resolve_ref

BREAKING, WARNING, INFO = "breaking", "warning", "info"
METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")


@dataclass
class Finding:
    code: str
    severity: str
    location: str
    message: str
    hint: str = ""
    operation: str = ""


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)
    old_title: str = ""
    new_title: str = ""
    old_version: str = ""
    new_version: str = ""
    operations_old: int = 0
    operations_new: int = 0

    def counts(self) -> dict[str, int]:
        c = {BREAKING: 0, WARNING: 0, INFO: 0}
        for f in self.findings:
            c[f.severity] += 1
        return c

    @property
    def verdict(self) -> str:
        c = self.counts()
        if c[BREAKING]:
            return "BREAKING"
        if c[WARNING]:
            return "CAUTION"
        return "SAFE"

    @property
    def risk_score(self) -> int:
        """0 (no risk) .. 100 (certain breakage), diminishing per finding."""
        weights = {BREAKING: 20.0, WARNING: 6.0, INFO: 1.0}
        total = sum(weights[f.severity] for f in self.findings)
        affected = {f.operation for f in self.findings
                    if f.operation and f.severity == BREAKING}
        if self.operations_old:
            total += 15.0 * len(affected) / self.operations_old
        return min(100, round(100 * (1 - math.exp(-total / 50.0))))

    @property
    def grade(self) -> str:
        s = self.risk_score
        return "A" if s == 0 else "B" if s < 20 else "C" if s < 45 else \
            "D" if s < 70 else "F"

    @property
    def suggested_bump(self) -> str:
        c = self.counts()
        if c[BREAKING]:
            return "major"
        if c[WARNING] or any(f.code.endswith("-added") or "added" in f.code
                             for f in self.findings):
            return "minor"
        return "patch" if self.findings else "none"


class Differ:
    def __init__(self, old: dict, new: dict):
        self.old, self.new = old, new
        self.report = Report(
            old_title=str((old.get("info") or {}).get("title", "")),
            new_title=str((new.get("info") or {}).get("title", "")),
            old_version=str((old.get("info") or {}).get("version", "")),
            new_version=str((new.get("info") or {}).get("version", "")),
        )
        self._op = ""

    # -- plumbing ---------------------------------------------------------
    def add(self, code, severity, location, message, hint=""):
        self.report.findings.append(
            Finding(code, severity, location, message, hint, self._op))

    def run(self) -> Report:
        self._servers()
        self._security_schemes()
        self._paths()
        self._version_check()
        order = {BREAKING: 0, WARNING: 1, INFO: 2}
        self.report.findings.sort(key=lambda f: (order[f.severity], f.location, f.code))
        return self.report

    # -- top level --------------------------------------------------------
    def _servers(self):
        old = {str(s.get("url")) for s in self.old.get("servers") or [] if isinstance(s, dict)}
        new = {str(s.get("url")) for s in self.new.get("servers") or [] if isinstance(s, dict)}
        for url in sorted(old - new):
            self.add("AG080", WARNING, "servers", f"server URL removed: {url}",
                     "Clients hard-coding this base URL will fail; keep it or "
                     "announce the move and redirect.")
        for url in sorted(new - old):
            self.add("AG081", INFO, "servers", f"server URL added: {url}")

    def _security_schemes(self):
        def schemes(spec):
            return ((spec.get("components") or {}).get("securitySchemes") or {})
        old, new = schemes(self.old), schemes(self.new)
        for name in sorted(set(old) - set(new)):
            self.add("AG070", BREAKING, f"components.securitySchemes.{name}",
                     f"security scheme '{name}' removed",
                     "Clients authenticating this way can no longer call the API; "
                     "support the old scheme during a transition window.")
        for name in sorted(set(old) & set(new)):
            o, n = old[name] or {}, new[name] or {}
            if o.get("type") != n.get("type") or o.get("scheme") != n.get("scheme") \
                    or o.get("in") != n.get("in") or o.get("name") != n.get("name"):
                self.add("AG071", BREAKING, f"components.securitySchemes.{name}",
                         f"security scheme '{name}' changed "
                         f"({o.get('type')}/{o.get('scheme') or o.get('name')} -> "
                         f"{n.get('type')}/{n.get('scheme') or n.get('name')})",
                         "Update client auth code and re-issue credentials if needed.")
        if not self.old.get("security") and self.new.get("security"):
            self.add("AG072", BREAKING, "security",
                     "global security requirement added where none existed",
                     "Previously anonymous clients now get 401; document how to "
                     "obtain credentials before shipping.")

    def _version_check(self):
        def parse(v):
            m = re.match(r"v?(\d+)\.(\d+)\.(\d+)", v or "")
            return tuple(int(x) for x in m.groups()) if m else None
        o, n = parse(self.report.old_version), parse(self.report.new_version)
        bump = self.report.suggested_bump
        if o and n and bump == "major" and n[0] <= o[0]:
            self.add("AG090", WARNING, "info.version",
                     f"breaking changes but major version not bumped "
                     f"({self.report.old_version} -> {self.report.new_version})",
                     f"Bump to {o[0] + 1}.0.0 so clients can pin safely.")
        elif o and n and self.report.findings and n <= o:
            self.add("AG091", WARNING, "info.version",
                     f"spec changed but version did not increase "
                     f"({self.report.old_version} -> {self.report.new_version})",
                     f"Suggested bump: {bump}.")

    # -- paths & operations ----------------------------------------------
    @staticmethod
    def _ops(spec) -> dict[tuple[str, str], dict]:
        out = {}
        for path, item in (spec.get("paths") or {}).items():
            if not isinstance(item, dict):
                continue
            for method in METHODS:
                if isinstance(item.get(method), dict):
                    out[(path, method)] = item[method]
        return out

    def _paths(self):
        old_ops, new_ops = self._ops(self.old), self._ops(self.new)
        self.report.operations_old = len(old_ops)
        self.report.operations_new = len(new_ops)
        removed = sorted(set(old_ops) - set(new_ops))
        added = sorted(set(new_ops) - set(old_ops))
        added_paths = {p for p, _ in added}
        for path, method in removed:
            self._op = f"{method.upper()} {path}"
            hint = "Clients calling this operation get 404/405. Deprecate first, " \
                   "remove in a major version."
            near = difflib.get_close_matches(path, added_paths, n=1, cutoff=0.6)
            if near:
                hint = f"Looks renamed to {near[0]} — update client URLs " \
                       f"(and keep a redirect/alias if possible)."
            self.add("AG001", BREAKING, f"{method.upper()} {path}",
                     "operation removed", hint)
        for path, method in added:
            self._op = f"{method.upper()} {path}"
            self.add("AG002", INFO, f"{method.upper()} {path}", "operation added")
        for key in sorted(set(old_ops) & set(new_ops)):
            path, method = key
            self._op = f"{method.upper()} {path}"
            self._operation(path, method, old_ops[key], new_ops[key])
        self._op = ""

    def _params(self, spec, path, op) -> dict[tuple[str, str], dict]:
        item = (spec.get("paths") or {}).get(path) or {}
        merged: dict[tuple[str, str], dict] = {}
        for raw in list(item.get("parameters") or []) + list(op.get("parameters") or []):
            p, _ = resolve_ref(raw, spec)
            if isinstance(p, dict) and p.get("name"):
                merged[(str(p["name"]), str(p.get("in", "query")))] = p
        return merged

    def _operation(self, path, method, old, new):
        loc = f"{method.upper()} {path}"
        if old.get("operationId") and new.get("operationId") \
                and old["operationId"] != new["operationId"]:
            self.add("AG010", WARNING, loc,
                     f"operationId changed: {old['operationId']} -> {new['operationId']}",
                     "Generated SDKs rename the method; regenerate clients or "
                     "keep the old operationId.")
        if not old.get("deprecated") and new.get("deprecated"):
            self.add("AG011", WARNING, loc, "operation newly deprecated",
                     "Plan migration off this operation before it is removed.")
        if not old.get("security") and new.get("security"):
            self.add("AG072", BREAKING, loc,
                     "security requirement added to this operation",
                     "Previously anonymous callers now get 401.")
        self._parameters(path, old, new, loc)
        self._request_body(old, new, loc)
        self._responses(old, new, loc)

    def _parameters(self, path, old, new, loc):
        old_p = self._params(self.old, path, old)
        new_p = self._params(self.new, path, new)
        for (name, where) in sorted(set(old_p) - set(new_p)):
            sev = BREAKING if where in ("path", "header") else WARNING
            self.add("AG020", sev, f"{loc} parameter {name} ({where})",
                     "parameter removed",
                     "Clients still sending it may be rejected or silently "
                     "ignored; accept-and-ignore during transition.")
        for (name, where) in sorted(set(new_p) - set(old_p)):
            required = bool(new_p[(name, where)].get("required")) or where == "path"
            self.add("AG021", BREAKING if required else INFO,
                     f"{loc} parameter {name} ({where})",
                     f"{'required' if required else 'optional'} parameter added",
                     "Existing clients do not send it and will get 400; give it "
                     "a server-side default or make it optional." if required else "")
        for key in sorted(set(old_p) & set(new_p)):
            name, where = key
            o, n = old_p[key], new_p[key]
            ploc = f"{loc} parameter {name} ({where})"
            if not o.get("required") and n.get("required"):
                self.add("AG022", BREAKING, ploc, "parameter became required",
                         "Clients omitting it now get 400; add a default instead.")
            elif o.get("required") and not n.get("required"):
                self.add("AG023", INFO, ploc, "parameter became optional")
            self._schema(o.get("schema") or {}, n.get("schema") or {},
                         ploc, "request", set())

    def _content(self, old_c, new_c, loc, direction):
        old_c, new_c = old_c or {}, new_c or {}
        for media in sorted(set(old_c) - set(new_c)):
            self.add("AG030", BREAKING, loc, f"media type removed: {media}",
                     "Clients using this Content-Type/Accept now get 406/415.")
        for media in sorted(set(new_c) - set(old_c)):
            self.add("AG031", INFO, loc, f"media type added: {media}")
        for media in sorted(set(old_c) & set(new_c)):
            o = (old_c[media] or {}).get("schema") or {}
            n = (new_c[media] or {}).get("schema") or {}
            self._schema(o, n, f"{loc} [{media}]", direction, set())

    def _request_body(self, old, new, loc):
        o, _ = resolve_ref(old.get("requestBody") or {}, self.old)
        n, _ = resolve_ref(new.get("requestBody") or {}, self.new)
        if old.get("requestBody") and not new.get("requestBody"):
            self.add("AG032", WARNING, f"{loc} requestBody", "request body removed",
                     "Clients sending a body may now be rejected.")
            return
        if not old.get("requestBody") and new.get("requestBody"):
            req = bool(n.get("required"))
            self.add("AG033", BREAKING if req else INFO, f"{loc} requestBody",
                     f"{'required' if req else 'optional'} request body added",
                     "Existing clients send no body and will get 400." if req else "")
            return
        if not old.get("requestBody"):
            return
        if not o.get("required") and n.get("required"):
            self.add("AG034", BREAKING, f"{loc} requestBody",
                     "request body became required",
                     "Clients sending no body now get 400.")
        self._content(o.get("content"), n.get("content"),
                      f"{loc} requestBody", "request")

    def _responses(self, old, new, loc):
        old_r, new_r = old.get("responses") or {}, new.get("responses") or {}
        for code in sorted(set(old_r) - set(new_r)):
            sev = BREAKING if str(code).startswith("2") else WARNING
            self.add("AG040", sev, f"{loc} response {code}", "response removed",
                     "Clients handling this status code lose that code path.")
        for code in sorted(set(new_r) - set(old_r)):
            sev = WARNING if str(code).startswith(("4", "5")) else INFO
            self.add("AG041", sev, f"{loc} response {code}", "response added",
                     "Clients may now receive an unhandled status; make sure "
                     "error handling covers it." if sev == WARNING else "")
        for code in sorted(set(old_r) & set(new_r)):
            o, _ = resolve_ref(old_r[code] or {}, self.old)
            n, _ = resolve_ref(new_r[code] or {}, self.new)
            self._content(o.get("content"), n.get("content"),
                          f"{loc} response {code}", "response")

    # -- schemas ----------------------------------------------------------
    @staticmethod
    def _types(schema: dict) -> set[str]:
        t = schema.get("type")
        types = {str(x) for x in t} if isinstance(t, list) else {str(t)} if t else set()
        if schema.get("nullable"):
            types.add("null")
        return types

    def _schema(self, old, new, loc, direction, stack: set):
        if not isinstance(old, dict) or not isinstance(new, dict):
            return
        o, o_ref = resolve_ref(old, self.old)
        n, n_ref = resolve_ref(new, self.new)
        if not isinstance(o, dict) or not isinstance(n, dict):
            return
        pair = (o_ref, n_ref)
        if o_ref and n_ref:
            if pair in stack:
                return  # recursive schema already being compared on this path
            stack = stack | {pair}
        req = direction == "request"
        self._schema_type(o, n, loc, req)
        self._schema_enum(o, n, loc, req)
        self._schema_constraints(o, n, loc, req)
        if o.get("format") != n.get("format") and (o.get("format") or n.get("format")):
            self.add("AG055", WARNING, loc,
                     f"format changed: {o.get('format')} -> {n.get('format')}",
                     "Parsers/validators generated from the old format may "
                     "reject or misread values.")
        if o.get("default") != n.get("default") and "default" in o and "default" in n:
            self.add("AG056", INFO, loc,
                     f"default changed: {o.get('default')!r} -> {n.get('default')!r}")
        for flag in ("readOnly", "writeOnly"):
            if bool(o.get(flag)) != bool(n.get(flag)):
                self.add("AG057", WARNING, loc,
                         f"{flag} changed: {bool(o.get(flag))} -> {bool(n.get(flag))}",
                         "Generated models move this field between request and "
                         "response shapes.")
        # composition
        for kw in ("oneOf", "anyOf"):
            ov, nv = o.get(kw) or [], n.get(kw) or []
            if ov and nv and len(ov) != len(nv):
                grew = len(nv) > len(ov)
                sev = (INFO if grew else BREAKING) if req else \
                    (WARNING if grew else INFO)
                self.add("AG058", sev, loc,
                         f"{kw} variants {len(ov)} -> {len(nv)}",
                         "Exhaustive client-side handling of variants may break."
                         if sev != INFO else "")
            for i in range(min(len(ov), len(nv))):
                self._schema(ov[i], nv[i], f"{loc} {kw}[{i}]", direction, stack)
        for i, (ov, nv) in enumerate(zip(o.get("allOf") or [], n.get("allOf") or [])):
            self._schema(ov, nv, f"{loc} allOf[{i}]", direction, stack)
        if isinstance(o.get("items"), dict) and isinstance(n.get("items"), dict):
            self._schema(o["items"], n["items"], f"{loc}[]", direction, stack)
        if isinstance(o.get("additionalProperties"), dict) and \
                isinstance(n.get("additionalProperties"), dict):
            self._schema(o["additionalProperties"], n["additionalProperties"],
                         f"{loc}{{*}}", direction, stack)
        self._properties(o, n, loc, direction, stack)

    def _schema_type(self, o, n, loc, req):
        ot, nt = self._types(o), self._types(n)
        if not ot or not nt or ot == nt:
            return
        # integer <-> number is a widening/narrowing, not a disjoint change
        if ot == {"integer"} and nt == {"number"}:
            self.add("AG050", INFO if req else WARNING, loc,
                     "type widened: integer -> number",
                     "" if req else "Clients typed as int may now receive "
                     "fractional values.")
            return
        if ot == {"number"} and nt == {"integer"}:
            self.add("AG050", BREAKING if req else INFO, loc,
                     "type narrowed: number -> integer",
                     "Clients sending fractional values now get 400." if req else "")
            return
        removed, added = ot - nt, nt - ot
        if removed:
            sev = BREAKING if req else INFO
            self.add("AG050", sev, loc,
                     f"type(s) no longer {'accepted' if req else 'returned'}: "
                     f"{', '.join(sorted(removed))}",
                     "Clients sending this type now get 400." if req else "")
        if added:
            sev = INFO if req else BREAKING
            self.add("AG051", sev, loc,
                     f"new type(s) {'accepted' if req else 'returned'}: "
                     f"{', '.join(sorted(added))}",
                     "" if req else "Clients may receive a type they cannot parse.")

    def _schema_enum(self, o, n, loc, req):
        oe, ne = o.get("enum"), n.get("enum")
        if oe is None and ne is not None:
            self.add("AG052", BREAKING if req else INFO, loc,
                     f"enum constraint added: {ne}",
                     "Previously valid values outside this set now get 400."
                     if req else "")
            return
        if oe is not None and ne is None:
            self.add("AG053", INFO if req else WARNING, loc, "enum constraint removed",
                     "" if req else "Clients may receive values outside the "
                     "old known set.")
            return
        if oe is None or ne is None:
            return
        removed = [v for v in oe if v not in ne]
        added = [v for v in ne if v not in oe]
        if removed:
            self.add("AG052", BREAKING if req else INFO, loc,
                     f"enum value(s) removed: {removed}",
                     "Clients sending these values now get 400." if req else "")
        if added:
            self.add("AG053", INFO if req else WARNING, loc,
                     f"enum value(s) added: {added}",
                     "" if req else "Exhaustive switch/match in clients may "
                     "hit an unhandled value; add a default branch.")

    _TIGHTEN_UP = ("minLength", "minimum", "minItems", "minProperties")
    _TIGHTEN_DOWN = ("maxLength", "maximum", "maxItems", "maxProperties")

    def _schema_constraints(self, o, n, loc, req):
        def verdict(tightened: bool):
            if req:
                return BREAKING if tightened else INFO
            return INFO if tightened else WARNING

        for key in self._TIGHTEN_UP + self._TIGHTEN_DOWN:
            ov, nv = o.get(key), n.get(key)
            if ov == nv:
                continue
            if ov is None:
                tightened = True
            elif nv is None:
                tightened = False
            elif key in self._TIGHTEN_UP:
                tightened = nv > ov
            else:
                tightened = nv < ov
            self.add("AG054", verdict(tightened), loc,
                     f"constraint {key}: {ov} -> {nv} "
                     f"({'tightened' if tightened else 'loosened'})",
                     "Previously valid payloads may now be rejected."
                     if req and tightened else
                     "Clients may receive values beyond the old bound."
                     if not req and not tightened else "")
        if o.get("pattern") != n.get("pattern") and (o.get("pattern") or n.get("pattern")):
            tightened = bool(n.get("pattern"))
            self.add("AG054", verdict(tightened), loc,
                     f"pattern changed: {o.get('pattern')!r} -> {n.get('pattern')!r}",
                     "Validate existing client payloads against the new pattern."
                     if req else "")

    def _properties(self, o, n, loc, direction, stack):
        req = direction == "request"
        old_p = o.get("properties") or {}
        new_p = n.get("properties") or {}
        if not old_p and not new_p:
            return
        old_req = set(o.get("required") or [])
        new_req = set(n.get("required") or [])
        strict = n.get("additionalProperties") is False
        removed = sorted(set(old_p) - set(new_p))
        added = sorted(set(new_p) - set(old_p))
        for name in removed:
            if req:
                sev = BREAKING if strict else WARNING
                hint = ("Server now rejects unknown fields; clients sending "
                        f"'{name}' get 400." if strict else
                        f"Clients sending '{name}' are silently ignored — "
                        "data loss if they relied on it.")
            else:
                sev, hint = BREAKING, \
                    f"Clients reading '{name}' break; keep it (deprecated) " \
                    "for one major version or version the response."
            lowered = {a.lower(): a for a in added}
            near = [lowered[m] for m in difflib.get_close_matches(
                name.lower(), list(lowered), n=1, cutoff=0.5)]
            if not near:  # name -> fullName style containment renames
                near = [a for a in added
                        if name.lower() in a.lower() or a.lower() in name.lower()][:1]
            if near:
                hint = f"Looks renamed to '{near[0]}' — update client code " \
                       f"from '{name}' to '{near[0]}'."
            self.add("AG060", sev, f"{loc}.{name}", "property removed", hint)
        for name in added:
            if req and name in new_req:
                self.add("AG061", BREAKING, f"{loc}.{name}",
                         "required property added",
                         f"Existing clients do not send '{name}' and will get "
                         "400; give it a server default or make it optional.")
            else:
                self.add("AG061", INFO, f"{loc}.{name}",
                         f"{'required' if name in new_req else 'optional'} "
                         "property added")
        for name in sorted(set(old_p) & set(new_p)):
            ploc = f"{loc}.{name}"
            if name not in old_req and name in new_req:
                if req:
                    self.add("AG062", BREAKING, ploc, "property became required",
                             "Clients omitting it now get 400.")
                else:
                    self.add("AG062", INFO, ploc, "property now always present")
            elif name in old_req and name not in new_req:
                if req:
                    self.add("AG063", INFO, ploc, "property became optional")
                else:
                    self.add("AG063", WARNING, ploc,
                             "property no longer guaranteed present",
                             "Clients assuming it exists may crash on absence; "
                             "null-check it.")
            self._schema(old_p[name], new_p[name], ploc, direction, stack)
        oa, na = o.get("additionalProperties"), n.get("additionalProperties")
        if oa is not False and na is False:
            self.add("AG064", BREAKING if req else INFO, loc,
                     "additionalProperties tightened to false",
                     "Clients sending extra fields now get 400." if req else "")
        elif oa is False and na is not False:
            self.add("AG064", INFO if req else WARNING, loc,
                     "additionalProperties loosened",
                     "" if req else "Responses may contain unexpected fields.")


def diff_specs(old: dict, new: dict) -> Report:
    return Differ(old, new).run()
