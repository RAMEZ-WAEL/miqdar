#!/usr/bin/env python3
"""Simulated site device: a local queue in front of the documented JSON intake.

Measurements wait in a JSON file while the connection is down. ``send`` transmits
the whole queue twice on purpose, to show that a repeated request changes nothing.
Only the Python standard library is used.

    export MIQDAR_API_KEY=...           # personal key of the engineer, never shared
    python3 clients/site_client.py add --contract 1 --scope F01 --quantity 12.5 --location "Level 1"
    python3 clients/site_client.py send --url http://127.0.0.1:48069 --database miqdar_demo
"""
import argparse
import base64
import datetime
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

DONE = {"created", "existing"}
ENDPOINT = "/json/2/miqdar.measurement/intake_batch"
BATCH = 20


class Queue:
    """Pending and answered measurements in one file, replaced atomically."""

    def __init__(self, path):
        self.path = Path(path)
        self.items = json.loads(self.path.read_text("utf-8")) if self.path.exists() else []

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.items, ensure_ascii=False, indent=1), "utf-8")
        temporary.chmod(0o600)
        temporary.replace(self.path)

    def add(self, body):
        latest = max((item["body"]["revision"] for item in self.items
                      if item["body"]["source_uuid"] == body["source_uuid"]), default=0)
        if body["revision"] != latest + 1:
            raise ValueError(f"the next revision of this measurement is {latest + 1}")
        self.items.append({"body": body, "status": "waiting", "message": ""})
        self.save()

    def waiting(self):
        return [item for item in self.items if item["status"] == "waiting"]

    def record(self, sent, answers):
        """Store each answer. An unexpected answer leaves the queue as it was."""
        def identity(entry):
            return entry["source_uuid"], entry["revision"]
        if len(sent) != len(answers) or any(
                identity(item["body"]) != identity(answer) for item, answer in zip(sent, answers)):
            raise ValueError("the server answered for other measurements")
        for item, answer in zip(sent, answers):
            item.update(status=answer["status"], message=answer.get("message", ""))
        self.save()


def measurement(contract, scope, quantity, location, *, work_date=None, note="", evidence=(), covered=None,
                source_uuid=None, revision=1, origin=None):
    """Build the body of one measurement. Quantities travel as text, never as floats."""
    return {
        "source_uuid": source_uuid or str(uuid.uuid4()), "revision": revision, "contract_id": contract,
        "scope_key": scope, "work_date": work_date or datetime.date.today().isoformat(), "quantity": str(quantity),
        "location": location, "note": note, "origin_line_id": origin or False,
        "evidence": [{
            "name": Path(path).name, "covered_qty": str(covered or quantity), "visibility": "client",
            "content": base64.b64encode(Path(path).read_bytes()).decode()} for path in evidence]}


def check_url(url):
    """The key may cross an unencrypted link only on this machine."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost", "::1")):
        raise ValueError("use https, or http on this machine only")
    return url.rstrip("/")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def post(url, database, key, items, timeout=20):
    request = urllib.request.Request(
        check_url(url) + ENDPOINT, data=json.dumps({"items": items}).encode(), method="POST", headers={
            "Content-Type": "application/json", "Authorization": f"bearer {key}",
            "X-Odoo-Database": database, "User-Agent": "miqdar-site-client"})
    with urllib.request.build_opener(NoRedirect).open(request, timeout=timeout) as response:
        return json.loads(response.read())


def send(queue, transport, *, repeat=2):
    """Send every waiting measurement ``repeat`` times. Return the number still waiting."""
    pending = queue.waiting()
    for start in range(0, len(pending), BATCH):
        batch = pending[start:start + BATCH]
        for attempt in range(repeat):
            answers = transport([item["body"] for item in batch])
            print(f"attempt {attempt + 1}: " + ", ".join(answer["status"] for answer in answers))
            if attempt == 0:
                queue.record(batch, answers)
    return len(queue.waiting())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--queue", default=".local/site-queue.json")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", help="record a measurement in the local queue")
    add.add_argument("--contract", type=int, required=True)
    add.add_argument("--scope", required=True)
    add.add_argument("--quantity", required=True)
    add.add_argument("--location", required=True)
    add.add_argument("--date")
    add.add_argument("--note", default="")
    add.add_argument("--evidence", action="append", default=[])
    add.add_argument("--covered")
    add.add_argument("--uuid", help="with --revision, replace an earlier measurement")
    add.add_argument("--revision", type=int, default=1)
    add.add_argument("--origin", type=int, help="certificate line that deferred this work")
    transmit = commands.add_parser("send", help="send the queue, twice on purpose")
    transmit.add_argument("--url", required=True)
    transmit.add_argument("--database", required=True)
    commands.add_parser("list", help="show the queue")
    options = parser.parse_args(argv)
    queue = Queue(options.queue)
    try:
        if options.command == "add":
            queue.add(measurement(
                options.contract, options.scope, options.quantity, options.location, work_date=options.date,
                note=options.note, evidence=options.evidence, covered=options.covered, source_uuid=options.uuid,
                revision=options.revision, origin=options.origin))
        elif options.command == "send":
            key = os.environ.get("MIQDAR_API_KEY")
            if not key:
                raise ValueError("set MIQDAR_API_KEY to the engineer's personal key")
            send(queue, lambda items: post(options.url, options.database, key, items))
    except urllib.error.HTTPError as error:
        print(f"the server refused the request ({error.code}), the queue is unchanged", file=sys.stderr)
        return 1
    except (urllib.error.URLError, TimeoutError):
        print("no connection, the measurements stay in the queue", file=sys.stderr)
        return 2
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    for item in queue.items:
        body = item["body"]
        print(f"{item['status']:9} {body['scope_key']:6} {body['quantity']:>9} r{body['revision']} "
              f"{body['source_uuid']} {item['message']}".rstrip())
    return 0 if all(item["status"] in DONE | {"waiting"} for item in queue.items) else 3


if __name__ == "__main__":
    raise SystemExit(main())
