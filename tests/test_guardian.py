import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from api_contract_guardian.cli import main  # noqa: E402
from api_contract_guardian.diff import diff_specs  # noqa: E402
from api_contract_guardian.loader import SpecError, load_spec, parse_yaml_subset  # noqa: E402
from api_contract_guardian.render import to_html, to_json, to_markdown, to_table  # noqa: E402

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def spec(paths=None, schemas=None, version="1.0.0", **extra):
    s = {"openapi": "3.0.3", "info": {"title": "T", "version": version},
         "paths": paths or {}}
    if schemas:
        s["components"] = {"schemas": schemas}
    s.update(extra)
    return s


def op_with_response(schema):
    return {"/x": {"get": {"responses": {"200": {"description": "ok", "content": {
        "application/json": {"schema": schema}}}}}}}


def op_with_request(schema):
    return {"/x": {"post": {"requestBody": {"content": {
        "application/json": {"schema": schema}}},
        "responses": {"200": {"description": "ok"}}}}}


def codes(report, severity=None):
    return [f.code for f in report.findings
            if severity is None or f.severity == severity]


class TestOperations(unittest.TestCase):
    def test_identical_specs_safe(self):
        s = spec(op_with_response({"type": "object"}))
        r = diff_specs(s, copy.deepcopy(s))
        self.assertEqual(r.findings, [])
        self.assertEqual((r.verdict, r.risk_score, r.grade), ("SAFE", 0, "A"))

    def test_removed_operation_breaking_added_info(self):
        old = spec({"/a": {"get": {"responses": {}}}, "/b": {"get": {"responses": {}}}})
        new = spec({"/a": {"get": {"responses": {}}}, "/c": {"get": {"responses": {}}}})
        r = diff_specs(old, new)
        self.assertIn("AG001", codes(r, "breaking"))
        self.assertIn("AG002", codes(r, "info"))
        self.assertEqual(r.verdict, "BREAKING")

    def test_path_rename_hint(self):
        old = spec({"/users": {"get": {"responses": {}}}})
        new = spec({"/user": {"get": {"responses": {}}}})
        r = diff_specs(old, new)
        self.assertTrue(any("renamed" in f.hint for f in r.findings))

    def test_operation_id_and_deprecation(self):
        old = spec({"/a": {"get": {"operationId": "getA", "responses": {}}}})
        new = spec({"/a": {"get": {"operationId": "fetchA", "deprecated": True,
                                   "responses": {}}}})
        r = diff_specs(old, new)
        self.assertIn("AG010", codes(r, "warning"))
        self.assertIn("AG011", codes(r, "warning"))


class TestParameters(unittest.TestCase):
    def _spec(self, params):
        return spec({"/x": {"get": {"parameters": params,
                                    "responses": {"200": {"description": "ok"}}}}})

    def test_required_param_added_breaking_optional_info(self):
        old = self._spec([])
        new = self._spec([
            {"name": "a", "in": "query", "required": True, "schema": {"type": "string"}},
            {"name": "b", "in": "query", "schema": {"type": "string"}}])
        r = diff_specs(old, new)
        self.assertEqual(codes(r).count("AG021"), 2)
        self.assertEqual(len(codes(r, "breaking")), 1)

    def test_param_became_required(self):
        p = {"name": "a", "in": "query", "schema": {"type": "string"}}
        r = diff_specs(self._spec([p]), self._spec([{**p, "required": True}]))
        self.assertIn("AG022", codes(r, "breaking"))


class TestDirectionAwareSchemas(unittest.TestCase):
    def test_response_property_removed_breaking_added_info(self):
        old = spec(op_with_response({"type": "object", "properties": {
            "id": {"type": "integer"}, "name": {"type": "string"}}}))
        new = spec(op_with_response({"type": "object", "properties": {
            "id": {"type": "integer"}, "extra": {"type": "string"}}}))
        r = diff_specs(old, new)
        self.assertIn("AG060", codes(r, "breaking"))
        self.assertIn("AG061", codes(r, "info"))

    def test_request_required_property_added_breaking(self):
        old = spec(op_with_request({"type": "object", "properties": {
            "name": {"type": "string"}}}))
        new = spec(op_with_request({"type": "object", "required": ["ownerId"],
            "properties": {"name": {"type": "string"},
                           "ownerId": {"type": "integer"}}}))
        r = diff_specs(old, new)
        self.assertIn("AG061", codes(r, "breaking"))

    def test_enum_direction(self):
        # request: value removed = breaking; response: value added = warning
        old_r = spec(op_with_request({"type": "string", "enum": ["a", "b"]}))
        new_r = spec(op_with_request({"type": "string", "enum": ["a"]}))
        self.assertIn("AG052", codes(diff_specs(old_r, new_r), "breaking"))
        old_s = spec(op_with_response({"type": "string", "enum": ["a"]}))
        new_s = spec(op_with_response({"type": "string", "enum": ["a", "b"]}))
        self.assertIn("AG053", codes(diff_specs(old_s, new_s), "warning"))
        # mirror images are safe
        self.assertNotIn("breaking", [f.severity for f in
                                      diff_specs(new_r, old_r).findings])
        self.assertNotIn("breaking", [f.severity for f in
                                      diff_specs(new_s, old_s).findings])

    def test_constraint_tightening_direction(self):
        old = spec(op_with_request({"type": "string", "maxLength": 100}))
        new = spec(op_with_request({"type": "string", "maxLength": 50}))
        self.assertIn("AG054", codes(diff_specs(old, new), "breaking"))
        old_s = spec(op_with_response({"type": "string", "maxLength": 100}))
        new_s = spec(op_with_response({"type": "string", "maxLength": 50}))
        self.assertNotIn("breaking",
                         [f.severity for f in diff_specs(old_s, new_s).findings])

    def test_type_changes(self):
        old = spec(op_with_response({"type": "integer"}))
        new = spec(op_with_response({"type": "string"}))
        self.assertIn("AG050", codes(diff_specs(old, new), "info"))
        self.assertIn("AG051", codes(diff_specs(old, new), "breaking"))
        widen = diff_specs(spec(op_with_request({"type": "integer"})),
                           spec(op_with_request({"type": "number"})))
        self.assertNotIn("breaking", [f.severity for f in widen.findings])

    def test_required_flip_direction(self):
        base = {"type": "object", "required": ["id"],
                "properties": {"id": {"type": "integer"}}}
        relaxed = {"type": "object", "properties": {"id": {"type": "integer"}}}
        r = diff_specs(spec(op_with_response(base)), spec(op_with_response(relaxed)))
        self.assertIn("AG063", codes(r, "warning"))
        r2 = diff_specs(spec(op_with_request(relaxed)), spec(op_with_request(base)))
        self.assertIn("AG062", codes(r2, "breaking"))

    def test_rename_detection(self):
        old = spec(op_with_response({"type": "object", "properties": {
            "full_name": {"type": "string"}}}))
        new = spec(op_with_response({"type": "object", "properties": {
            "fullName": {"type": "string"}}}))
        r = diff_specs(old, new)
        self.assertTrue(any("renamed to 'fullName'" in f.hint for f in r.findings))

    def test_ref_resolution_and_recursion(self):
        pet = {"type": "object", "properties": {
            "name": {"type": "string"},
            "friend": {"$ref": "#/components/schemas/Pet"}}}
        old = spec(op_with_response({"$ref": "#/components/schemas/Pet"}),
                   schemas={"Pet": pet})
        pet2 = copy.deepcopy(pet)
        del pet2["properties"]["name"]
        new = spec(op_with_response({"$ref": "#/components/schemas/Pet"}),
                   schemas={"Pet": pet2})
        r = diff_specs(old, new)  # must terminate despite recursive $ref
        self.assertIn("AG060", codes(r, "breaking"))


class TestTopLevel(unittest.TestCase):
    def test_security_and_servers(self):
        old = spec({}, servers=[{"url": "https://a.example.com"}])
        new = spec({}, servers=[{"url": "https://b.example.com"}],
                   security=[{"apiKey": []}])
        r = diff_specs(old, new)
        self.assertIn("AG080", codes(r, "warning"))
        self.assertIn("AG072", codes(r, "breaking"))

    def test_version_bump_advice(self):
        old = spec({"/a": {"get": {"responses": {}}}}, version="1.4.0")
        new = spec({}, version="1.5.0")
        r = diff_specs(old, new)
        self.assertEqual(r.suggested_bump, "major")
        self.assertIn("AG090", codes(r, "warning"))
        new2 = spec({}, version="2.0.0")
        self.assertNotIn("AG090", codes(diff_specs(old, new2)))

    def test_risk_score_monotonic(self):
        one = diff_specs(spec({"/a": {"get": {"responses": {}}}}), spec({}))
        many_paths = {f"/p{i}": {"get": {"responses": {}}} for i in range(6)}
        many = diff_specs(spec(many_paths), spec({}))
        self.assertGreater(many.risk_score, one.risk_score)
        self.assertLessEqual(many.risk_score, 100)


class TestLoaderAndRender(unittest.TestCase):
    def test_yaml_subset_parser(self):
        data = parse_yaml_subset((EXAMPLES / "petstore-v1.yaml").read_text())
        self.assertEqual(data["openapi"], "3.0.3")
        self.assertEqual(data["info"]["version"], "1.4.0")
        param = data["paths"]["/pets"]["get"]["parameters"][0]
        self.assertEqual(param["name"], "limit")
        self.assertEqual(param["schema"]["maximum"], 100)
        pet = data["components"]["schemas"]["Pet"]
        self.assertEqual(pet["required"], ["id", "name"])
        self.assertIn("200", data["paths"]["/pets"]["get"]["responses"])

    def test_load_examples_and_render_all_formats(self):
        old = load_spec(EXAMPLES / "petstore-v1.json")
        new = load_spec(EXAMPLES / "petstore-v2.json")
        r = diff_specs(old, new)
        self.assertEqual(r.verdict, "BREAKING")
        self.assertGreaterEqual(r.counts()["breaking"], 4)
        self.assertIn("BREAKING", to_table(r))
        self.assertIn("Migration guide", to_markdown(r))
        parsed = json.loads(to_json(r))
        self.assertEqual(parsed["verdict"], "BREAKING")
        self.assertTrue(parsed["migration_guide"])
        page = to_html(r)
        self.assertIn("<!DOCTYPE html>", page)
        self.assertIn("risk", page.lower())

    def test_html_escapes_spec_content(self):
        old = spec({"/<script>": {"get": {"responses": {}}}})
        page = to_html(diff_specs(old, spec({})))
        self.assertNotIn("/<script>", page)
        self.assertIn("&lt;script&gt;", page)

    def test_bad_spec_rejected(self):
        with self.assertRaises(SpecError):
            load_spec(EXAMPLES / "does-not-exist.json")


class TestCli(unittest.TestCase):
    def test_exit_codes(self):
        v1, v2 = str(EXAMPLES / "petstore-v1.json"), str(EXAMPLES / "petstore-v2.json")
        self.assertEqual(main([v1, v2]), 1)               # breaking -> fail
        self.assertEqual(main([v1, v1]), 0)               # identical -> pass
        self.assertEqual(main([v1, v2, "--fail-on", "never"]), 0)
        self.assertEqual(main([v1, "/nope.json"]), 2)     # load error

    def test_ignore_rules(self):
        v1, v2 = str(EXAMPLES / "petstore-v1.json"), str(EXAMPLES / "petstore-v2.json")
        self.assertEqual(main([v1, v2, "--ignore-path", "/pets"]), 0)


if __name__ == "__main__":
    unittest.main()
