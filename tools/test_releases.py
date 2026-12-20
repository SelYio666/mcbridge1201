"""Synthetic public metadata and a local desktop session. No network or game required."""
import json
import time
import unittest
from unittest.mock import Mock, patch

import desk
from migration import releases as api
from migration.files import Refused

P, Q, R = "aa12BB34", "cc34DE56", "ff56GH78"


def scan(*projects):
    files = [dict(id="demo", file=f"test{i}.jar", project=p, pack="verified", sha512="0"*128)
             for i, p in enumerate(projects)]
    return {"source": {"files": files},
            "plan": [dict(source=f["file"], status="gap", reason="no_local_match") for f in files]}


def version(**attrs):
    return dict({"project_id": P, "id": "ABcd1234", "loaders": ["fabric"], "game_versions": ["1.21.1"],
                 "status": "listed", "version_type": "release", "date_published": "2025-01-01T00:00:00Z",
                 "version_number": "2.0", "files": [{"primary": True, "filename": "example.jar",
                   "size": 202, "hashes": {"sha512": "a"*128}, "url": "https://cdn.modrinth.com/x.jar"}]},
                **attrs)


class Releases(unittest.TestCase):
    def setUp(self):
        self.cancel = Mock()
        self.cancel.wait.return_value = False

    def test_response_failures_are_not_absence(self):
        for code, payload, outcome in [(200, [], "empty"), (200, {"items": []}, "invalid"),
                                       (200, [version(), "oops"], "invalid"), (429, [], "rate_limit"),
                                       (503, [], "failed"), (404, [], "failed")]:
            with self.subTest(code=code, outcome=outcome):
                self.assertEqual(api.choose(P, code, payload), {"status": outcome})

    def test_match_exact_target_and_reject_untrusted_metadata(self):
        for attrs in [{"loaders": ["neoforge"]}, {"game_versions": ["1.21.10"]}, {"status": "archived"}]:
            self.assertEqual(api.choose(P, 200, [version(**attrs)])["status"], "empty")
        for attrs in [{"project_id": Q}, {"id": "../other"}, {"files": []}, {"files": [{}]},
                      {"date_published": "invalid"}, {"loaders": "fabric"}, {"game_versions": "1.21.1"}]:
            self.assertEqual(api.choose(P, 200, [version(**attrs)])["status"], "invalid")
        v = version()
        v["files"][0]["hashes"].clear()
        self.assertEqual(api.choose(P, 200, [v])["status"], "invalid")

    def test_prefer_newest_stable_then_beta(self):
        items = [version(version_type="alpha"), version(version_type="beta")]
        self.assertEqual(api.choose(P, 200, items)["candidate"]["type"], "beta")
        items.extend([version(id="V1234567", date_published="2024-01-01T00:00:00Z"),
                      version(id="V2345678", date_published="2024-06-01T00:00:00Z")])
        self.assertEqual(api.choose(P, 200, items)["candidate"]["id"], "V2345678")

    @patch.object(api, "fetch")
    def test_verified_gaps_only_and_distinct_project_calls(self, fetch):
        doc = scan(P, P, Q, "bad/path", R, None)
        doc["source"]["files"][2]["pack"] = "mismatch"
        doc["source"]["files"][1]["sha512"] = "a"*128
        doc["plan"][4]["status"] = "candidate"
        fetch.return_value = 200, [version()]
        result = api.query(api.gaps(doc), lambda m: None, self.cancel)
        self.assertEqual(result["totals"], {"release": 1, "same": 1, "unverified": 3})
        fetch.assert_called_once_with(P)

    @patch.object(api, "fetch")
    def test_stop_at_rate_limit_then_only_retry_incomplete_projects(self, fetch):
        fetch.side_effect = [(200, [version()]), (429, None), (200, []), (200, [])]
        rows = api.gaps(scan(P, Q, R))
        first = api.query(rows, lambda m: None, self.cancel)
        self.assertEqual(first["stop"], "rate_limit")
        self.assertEqual(first["incomplete"], 2)
        self.assertEqual(first["totals"], {"release": 1, "rate_limit": 1, "skipped": 1})
        second = api.query(rows, lambda m: None, self.cancel, first)
        self.assertEqual(second["totals"], {"release": 1, "empty": 2})
        self.assertEqual([c.args[0] for c in fetch.call_args_list], [P, Q, Q, R])

    @patch.object(api, "fetch")
    def test_timeout_and_cancel_preserve_completed_rows(self, fetch):
        fetch.side_effect = [TimeoutError(), (200, [])]
        self.cancel.wait.side_effect = [False, False, True]
        result = api.query(api.gaps(scan(P, Q, R)), lambda m: None, self.cancel)
        self.assertEqual(result["totals"], {"failed": 1, "empty": 1, "skipped": 1})
        self.assertEqual(result["stop"], "cancelled")

    @patch.object(api, "HTTPSConnection")
    def test_fixed_origin_bounded_body_and_no_redirect(self, conn):
        response = conn.return_value.getresponse.return_value
        response.status = 302
        self.assertEqual(api.fetch(P), (302, None))
        conn.assert_called_once_with("api.modrinth.com", timeout=8)
        args = conn.return_value.request.call_args.args
        self.assertEqual(args, ("GET", "/v2/project/"+P+"/version?"+api.FILTER))
        response.status = 200
        response.read.return_value = b"x"*(api.MAX_BYTES+1)
        self.assertEqual(api.fetch(P), (200, None))
        with self.assertRaises(ValueError):
            api.fetch("bad/path")

    @patch.object(api, "fetch")
    def test_html_escapes_external_text_and_source_names(self, fetch):
        doc = scan(P)
        doc["source"]["files"][0]["file"] = doc["plan"][0]["source"] = "<script>bad.jar"
        fetch.return_value = 200, [version(version_number="<img src=x>")]
        out = api.render(api.query(api.gaps(doc), lambda m: None, self.cancel))
        self.assertNotIn("<script>", out)
        self.assertNotIn("<img", out)
        self.assertIn("https://modrinth.com/mod/"+P+"/version/ABcd1234", out)

    def session(self):
        s = desk.Desk()
        s.documents = {"/saved": json.dumps(scan(P)), "/world": "original"}
        s.state = {"phase": "done", "links": {"mods.json": "/saved", "world.html": "/world"},
                   "result": {"mods": {"projects": 1}}}
        return s

    def wait_done(self, s):
        for _ in range(300):
            if s.handle("state", {})["phase"] == "done":
                return
            time.sleep(.01)
        self.fail("lookup timed out")

    @patch.object(api, "fetch")
    def test_explicit_consent_bound_to_report_and_no_repeated_query(self, fetch):
        s = self.session()
        for data in ({"report": "/saved"}, {"report": "/stale", "consent": True},
                     {"report": "/saved", "consent": 1}):
            with self.assertRaises(Refused):
                s.handle("lookup", data)
        fetch.assert_not_called()
        fetch.return_value = 200, [version()]
        data = {"report": "/saved", "consent": True, "project": Q}
        s.handle("lookup", data)
        self.wait_done(s)
        fetch.assert_called_once_with(P)
        self.assertEqual(s.documents["/world"], "original")
        self.assertEqual(json.loads(s.documents["/saved"]), scan(P))
        self.assertIn("releases.html", s.state["links"])
        with self.assertRaises(Refused):
            s.handle("lookup", data)

    @patch.object(api, "fetch", side_effect=RuntimeError("failure"))
    def test_exception_preserves_offline_reports(self, fetch):
        s = self.session()
        s.handle("lookup", {"report": "/saved", "consent": True})
        self.wait_done(s)
        self.assertIn("lookupError", s.state["result"])
        self.assertEqual(set(s.documents), {"/world", "/saved"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
