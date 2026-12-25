"""The site device client against an in-memory server with the documented answers."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from clients import site_client


class FakeServer:
    def __init__(self):
        self.seen, self.calls = {}, 0

    def __call__(self, items):
        self.calls += 1
        answers = []
        for body in json.loads(json.dumps(items)):
            key, revision = body["source_uuid"], body["revision"]
            latest = max((r for k, r in self.seen if k == key), default=0)
            known = self.seen.get((key, revision))
            if revision < latest:
                status = "stale"
            elif known:
                status = "existing" if known == body else "conflict"
            else:
                self.seen[key, revision], status = body, "created"
            answers.append({"source_uuid": key, "revision": revision, "status": status})
        return answers


class SiteClient(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "queue.json"
        self.server = FakeServer()

    def send(self, transport=None):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            left = site_client.send(site_client.Queue(self.path), transport or self.server)
        return left, output.getvalue()

    def test_batch_is_sent_twice_and_counted_once(self):
        queue = site_client.Queue(self.path)
        for scope in ("F01", "C02"):
            queue.add(site_client.measurement(1, scope, "2.5", "L1", work_date="2026-11-01"))
        left, output = self.send()
        self.assertEqual((left, len(self.server.seen), self.server.calls), (0, 2, 2))
        self.assertIn("attempt 2: existing, existing", output)

    def test_lost_connection_keeps_the_queue(self):
        site_client.Queue(self.path).add(site_client.measurement(1, "F01", "1", "L1"))

        def broken(_items):
            raise TimeoutError
        with self.assertRaises(TimeoutError):
            self.send(broken)
        self.assertEqual(len(site_client.Queue(self.path).waiting()), 1)
        self.assertEqual(self.send()[0], 0)

    def test_stale_revision_is_reported(self):
        body = site_client.measurement(1, "F01", "1", "L1")
        self.server([body])
        self.server([{**body, "revision": 2}])
        site_client.Queue(self.path).add(body)
        self.send()
        self.assertEqual(site_client.Queue(self.path).items[0]["status"], "stale")

    def test_answer_for_other_work_is_refused(self):
        site_client.Queue(self.path).add(site_client.measurement(1, "F01", "1", "L1"))
        with self.assertRaises(ValueError):
            self.send(lambda items: [{"source_uuid": "x", "revision": 1, "status": "created"}])
        self.assertEqual(len(site_client.Queue(self.path).waiting()), 1)

    def test_revisions_follow_each_other(self):
        queue = site_client.Queue(self.path)
        body = site_client.measurement(1, "F01", "1", "L1")
        queue.add(body)
        with self.assertRaises(ValueError):
            queue.add({**body, "revision": 3})

    def test_key_never_leaves_over_plain_http(self):
        self.assertEqual(site_client.check_url("http://127.0.0.1:48069/"), "http://127.0.0.1:48069")
        for url in ("http://example.com", "ftp://127.0.0.1", "http://127.0.0.1.example.com"):
            with self.assertRaises(ValueError):
                site_client.check_url(url)
