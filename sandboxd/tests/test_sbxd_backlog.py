import importlib.machinery
import importlib.util
import io
import json
import unittest
import urllib.error
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_loader = importlib.machinery.SourceFileLoader("sbxd_backlog", str(REPO / "sandboxd" / "shims" / "sbxd-backlog"))
_spec = importlib.util.spec_from_loader("sbxd_backlog", _loader)
bl = importlib.util.module_from_spec(_spec)
_loader.exec_module(bl)

ENV = {"BACKLOG_DOMAIN": "example.backlog.jp", "BACKLOG_API_KEY": "secret-key-123"}


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class FakeOpener:
    def __init__(self, body=b'{"summary": "x"}', error=None):
        self.requests, self.body, self.error = [], body, error

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        if self.error:
            raise self.error
        return FakeResponse(self.body)


class PathAndQueryTest(unittest.TestCase):
    def test_valid_paths(self):
        self.assertEqual(bl.api_path("issues/PROJ-123"), "issues/PROJ-123")
        self.assertEqual(bl.api_path("/api/v2/issues/X-1/comments"), "issues/X-1/comments")

    def test_bad_paths_are_rejected(self):
        for bad in ("", "/issues/1", "issues/../users", "issues/1?apiKey=x", "issues/1#x", "issues/1 x", "https://x/y", "a%2F..%2Fb"):
            with self.assertRaises(bl.BacklogError, msg=bad):
                bl.api_path(bad)

    def test_query_params(self):
        self.assertEqual(bl.query_params(["order=asc", "count=100", "statusId[]=1", "statusId[]=2"]),
                         [("order", "asc"), ("count", "100"), ("statusId[]", "1"), ("statusId[]", "2")])
        for bad in (["order"], ["=x"], ["a b=c"], ["apiKey=x"], ["APIKEY=x"]):
            with self.assertRaises(bl.BacklogError, msg=bad):
                bl.query_params(bad)

    def test_domain_and_key_are_required(self):
        with self.assertRaises(bl.BacklogError):
            bl.build_url({"BACKLOG_API_KEY": "k"}, "issues/1", [])
        with self.assertRaises(bl.BacklogError):
            bl.build_url({"BACKLOG_DOMAIN": "evil.example.com/x", "BACKLOG_API_KEY": "k"}, "issues/1", [])
        with self.assertRaises(bl.BacklogError):
            bl.build_url({"BACKLOG_DOMAIN": "example.backlog.jp"}, "issues/1", [])


class FetchTest(unittest.TestCase):
    def test_get_only_and_key_in_query(self):
        opener = FakeOpener()
        url, key = bl.build_url(ENV, "issues/PROJ-123", [("count", "5")])
        self.assertEqual(bl.fetch(url, key, opener), {"summary": "x"})
        req = opener.requests[0]
        self.assertEqual(req.get_method(), "GET")
        self.assertIsNone(req.data)
        self.assertTrue(req.full_url.startswith("https://example.backlog.jp/api/v2/issues/PROJ-123?count=5&apiKey="))

    def test_errors_do_not_leak_the_key(self):
        err = urllib.error.HTTPError("https://example.backlog.jp/x?apiKey=secret-key-123", 401, "x", {},
                                     io.BytesIO(b'{"errors": "apiKey=secret-key-123 is invalid"}'))
        url, key = bl.build_url(ENV, "issues/1", [])
        with self.assertRaises(bl.BacklogError) as cm:
            bl.fetch(url, key, FakeOpener(error=err))
        self.assertNotIn("secret-key-123", str(cm.exception))
        self.assertIn("401", str(cm.exception))
        with self.assertRaises(bl.BacklogError) as cm:
            bl.fetch(url, key, FakeOpener(error=urllib.error.URLError("refused secret-key-123")))
        self.assertNotIn("secret-key-123", str(cm.exception))

    def test_non_json_and_huge_responses_are_rejected(self):
        url, key = bl.build_url(ENV, "issues/1", [])
        with self.assertRaises(bl.BacklogError):
            bl.fetch(url, key, FakeOpener(body=b"\x89PNG"))
        with self.assertRaises(bl.BacklogError):
            bl.fetch(url, key, FakeOpener(body=b" " * (bl.MAX_BYTES + 1)))

    def test_main_prints_json_and_never_the_key(self):
        import contextlib
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = bl.main(["sbxd-backlog", "issues/1"], ENV, FakeOpener(body=json.dumps({"a": "b"}).encode()))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.getvalue()), {"a": "b"})
        self.assertNotIn("secret-key-123", out.getvalue())

    def test_main_usage(self):
        import contextlib
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(bl.main(["sbxd-backlog"], ENV), 2)
            self.assertEqual(bl.main(["sbxd-backlog", "issues/1", "apiKey=x"], ENV, FakeOpener()), 1)


if __name__ == "__main__":
    unittest.main()
