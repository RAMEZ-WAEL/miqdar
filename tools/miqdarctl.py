#!/usr/bin/env python3
"""Local delivery commands. Standard library only, one bounded job at a time.

    doctor       look at tools, memory, ports and load, change nothing
    demo         build, install, seed once and start on 127.0.0.1
    credentials  print the generated local logins
    stop         stop the demonstration, keep its data
    sandbox      start a second, disposable story. Running it again resets it
    sandbox-clean  delete the sandbox and nothing else
    test-fast    unit and static checks on this machine
    verify       full verification on a separate, disposable stack
    package      build the archive from an allowlist
    rehearse     install the archive from a fresh folder and check it

Every container, network and volume belongs to a Compose project whose name derives
from this folder. No command touches anything outside that project.
"""
import argparse
import contextlib
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import zipfile

ROOT = Path(__file__).resolve().parent.parent
LOCAL = ROOT / ".local"
ROLES = ("engineer", "surveyor", "controller", "accountant", "manager", "cost", "employee", "client", "stranger")
PORTS = {"demo": 48069, "rehearsal": 48070, "verify": 48071, "sandbox": 48072}
MODULES = "miqdar_demo"
UPGRADE = "miqdar_core,miqdar_billing,miqdar_portal,miqdar_cost,miqdar_demo"
MARKER = "MIQDAR_RESULT "
PUBLIC = (
    "README.md", "CHANGELOG.md", "VERSION", "Makefile", "compose.yaml", ".gitignore", "THIRD_PARTY.md", "addons/**/*",
    "clients/*.py", "docker/*", "docs/**/*", "e2e/*", "tests/**/*", "tools/**/*", ".github/workflows/*.yml")
SUFFIXES = {".py", ".xml", ".csv", ".json", ".js", ".mjs", ".scss", ".po", ".png", ".gif", ".md", ".yml", ".yaml", ".conf",
            ".svg", ".Dockerfile", ""}
FORBIDDEN = (
    (re.compile(rb"/(?:home|Users)/[a-z][\w.-]*/"), "a personal path"),
    (re.compile(rb"[\w.+-]+@(?!example\.(?:com|org)\b)[\w-]+\.(?:com|org|net|io|me)\b"), "an email address"),
    (re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "a private key"),
    (re.compile(rb"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|sk-[A-Za-z0-9-]{30,}|AKIA[A-Z0-9]{16})\b"), "a token"),
)


class Problem(Exception):
    """An expected failure with a message for the user."""


def run(command, *, timeout, check=True, capture=False, stdin=None, env=None, cwd=ROOT, log=None, errors=None):
    """Run one command with a deadline. The deadline is an error, never a pass."""
    try:
        done = subprocess.run(
            command, cwd=cwd, env=env, timeout=timeout, text=True, input=stdin,
            stdout=subprocess.PIPE if capture or log else None, stderr=subprocess.STDOUT if log else errors)
    except FileNotFoundError:
        raise Problem(f"{command[0]} is not installed") from None
    except subprocess.TimeoutExpired as error:
        if log:
            log.write_text((error.stdout or b"").decode("utf-8", "replace")
                           if isinstance(error.stdout, bytes) else error.stdout or "", "utf-8")
        raise Problem(f"{' '.join(command[:4])} passed its deadline of {timeout} seconds") from None
    if log:
        log.write_text(done.stdout or "", "utf-8")
    if check and done.returncode:
        raise Problem(f"{' '.join(command[:6])} ended with code {done.returncode}" + (f", see {log}" if log else ""))
    return done


# ---- host ----

def host():
    """Metadata only."""
    memory = dict(re.findall(r"^(\w+):\s+(\d+)", Path("/proc/meminfo").read_text(), re.M)) \
        if Path("/proc/meminfo").exists() else {}
    facts = {
        "python": sys.version.split()[0], "cpus": os.cpu_count() or 1, "load": round(os.getloadavg()[0], 1),
        "memory_free_gb": round(int(memory.get("MemAvailable", 0)) / 1024 ** 2, 1),
        "disk_free_gb": round(shutil.disk_usage(ROOT).free / 1024 ** 3, 1)}
    info = run(["docker", "info", "--format", "{{json .}}"], timeout=20, check=False, capture=True)
    if info.returncode:
        raise Problem("Docker does not answer. Start it, or check your permission to use it")
    data = json.loads(info.stdout)
    root = Path(data.get("DockerRootDir", "/"))
    facts.update(docker=data.get("ServerVersion", ""), docker_cpus=data.get("NCPU", 1),
                 containers_running=data.get("ContainersRunning", 0))
    with contextlib.suppress(OSError):
        facts["docker_disk_free_gb"] = round(shutil.disk_usage(root).free / 1024 ** 3, 1)
    facts["compose"] = run(["docker", "compose", "version", "--short"], timeout=20, capture=True).stdout.strip()
    return facts


def obstacles(facts):
    found = []
    if facts["memory_free_gb"] < 4:
        found.append(f"only {facts['memory_free_gb']} GB of memory is free, 4 GB is the minimum")
    # Images and volumes live on Docker's disk. This folder only receives logs and evidence.
    if facts.get("docker_disk_free_gb", facts["disk_free_gb"]) < 12:
        found.append("less than 12 GB of disk is free for Docker")
    if facts["disk_free_gb"] < 1:
        found.append("less than 1 GB is free in this folder")
    if facts["load"] > facts["cpus"]:
        found.append(f"the machine is busy (load {facts['load']} on {facts['cpus']} CPUs)")
    return found


def ready():
    facts = host()
    if found := obstacles(facts):
        raise Problem("not started: " + "; ".join(found))
    return facts


def cpu_shares(available):
    """Two CPUs at most for the whole stack, less when the host or the user says so."""
    limit = float(os.environ.get("MIQDAR_CPUS", "2"))
    if not 0.5 <= limit <= 2:
        raise Problem("MIQDAR_CPUS must be between 0.5 and 2")
    total = min(limit, float(available))
    return round(total * 0.75, 2), round(total * 0.25, 2)


def port_is_free(port):
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) != 0


# ---- stack ----

class Stack:
    """One owned Compose project with its secrets and evidence folder."""

    def __init__(self, role):
        self.role, self.folder = role, LOCAL / role
        self.project = f"miqdar-{role}-{hashlib.sha256(str(ROOT).encode()).hexdigest()[:8]}"
        self.database = f"miqdar_{role}"
        self.state = self.folder / "state.json"
        self.secrets, self.evidence = self.folder / "secrets", self.folder / "evidence"

    def saved(self):
        return json.loads(self.state.read_text()) if self.state.exists() else {}

    def prepare(self, cpus):
        for folder in (LOCAL, self.folder):
            folder.mkdir(exist_ok=True)
            folder.chmod(0o700)
        self.secrets.mkdir(exist_ok=True)
        # The container user differs from the host user. The parent folder stays private. The host creates both
        # folders, because a folder made by the container could not be emptied afterwards.
        for folder in (self.evidence, self.evidence / "browser"):
            if not folder.exists():
                folder.mkdir()
                folder.chmod(0o777)
        logins = {"admin": secrets.token_urlsafe(15)}
        logins |= {f"{site}.{role}": secrets.token_urlsafe(15) for site in ("dubai", "riyadh") for role in ROLES}
        for name, content in (("db_password", secrets.token_urlsafe(24)), ("logins.json", json.dumps(logins, indent=1))):
            target = self.secrets / name
            if not target.exists():
                target.write_text(content, "utf-8")
            target.chmod(0o644)
        saved = self.saved()
        port = saved.get("port") or PORTS[self.role]
        if not self.running() and not port_is_free(port):
            port = next((other for other in range(48073, 48120) if port_is_free(other)), None)
            if not port:
                raise Problem("no free loopback port between 48069 and 48119")
        odoo, database = cpu_shares(cpus)
        self.state.write_text(json.dumps({**saved, "port": port, "odoo_cpus": odoo, "db_cpus": database}))

    def environment(self):
        saved = self.saved()
        return {**os.environ, "MIQDAR_PROJECT": self.project, "MIQDAR_DATABASE": self.database,
                "MIQDAR_PORT": str(saved.get("port", PORTS[self.role])), "MIQDAR_SECRETS": str(self.secrets),
                "MIQDAR_EVIDENCE": str(self.evidence), "MIQDAR_ODOO_CPUS": str(saved.get("odoo_cpus", 1.5)),
                "MIQDAR_DB_CPUS": str(saved.get("db_cpus", 0.5))}

    def compose(self, *arguments, timeout=120, **options):
        return run(["docker", "compose", "-p", self.project, "-f", str(ROOT / "compose.yaml"), *arguments],
                   timeout=timeout, env=self.environment(), **options)

    def running(self):
        done = run(["docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={self.project}"],
                   timeout=20, capture=True)
        return bool(done.stdout.strip())

    def odoo(self, *arguments, timeout, log):
        """A one-off Odoo process on the project database."""
        self.compose("run", "--rm", "-T", "--no-deps", "-e", "MIQDAR_JOB=1", "odoo", "odoo", *arguments, timeout=timeout, log=log)

    def shell(self, script, *, timeout, log, database=None, live=False):
        """Run a runtime script in ``odoo shell`` and return the result it prints.

        ``live`` runs it beside the server, which the PDF engine needs for its style sheets.
        """
        place = ("exec", "-T", "odoo", "/entrypoint.sh") if live else (
            "run", "--rm", "-T", "--no-deps", "-e", "MIQDAR_JOB=1", "odoo")
        done = self.compose(
            *place, "odoo", "shell", "-d", database or self.database, "--no-http",
            stdin=(ROOT / "tools" / "runtime" / script).read_text("utf-8"), timeout=timeout, capture=True, check=False,
            errors=subprocess.PIPE)
        log.write_text((done.stderr or "") + (done.stdout or ""), "utf-8")
        lines = [line for line in (done.stdout or "").splitlines() if line.startswith(MARKER)]
        if done.returncode or not lines:
            raise Problem(f"{script} did not finish, see {log}")
        return json.loads(lines[-1][len(MARKER):])

    def install(self, log):
        self.odoo("-d", self.database, "-i", MODULES, "--stop-after-init", "--no-http", timeout=1500, log=log)

    def start(self):
        self.compose("up", "-d", "--wait", "--wait-timeout", "240", "db", "odoo", timeout=300)

    def remove(self):
        """Delete this project only. Used for disposable stacks, never for the demonstration."""
        if self.role == "demo":
            raise Problem("the demonstration is never deleted by a script")
        self.compose("--profile", "e2e", "down", "--volumes", "--timeout", "20", timeout=180, check=False)


# ---- commands ----

def doctor(_options):
    facts = host()
    for name, value in facts.items():
        print(f"{name:20} {value}")
    for role, port in PORTS.items():
        print(f"{'port ' + str(port):20} {'free' if port_is_free(port) else 'in use'} ({role})")
    found = obstacles(facts)
    print("ready" if not found else "not ready: " + "; ".join(found))
    return 1 if found else 0


def addons_digest():
    digest = hashlib.sha256()
    for path in sorted((ROOT / "addons").rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            digest.update(path.relative_to(ROOT).as_posix().encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()


def demo(options, stack=None):
    stack = stack or Stack("demo")
    facts = ready()
    stack.prepare(facts["docker_cpus"])
    logs = stack.folder / "logs"
    logs.mkdir(exist_ok=True)
    if not stack.saved().get("seeded"):
        print("building the image, then installing. The first run downloads the base images.")
        stack.compose("build", "odoo", timeout=2700, log=logs / "build.txt")
        stack.compose("up", "-d", "--wait", "--wait-timeout", "120", "db", timeout=600, log=logs / "database.txt")
        stack.install(logs / "install.txt")
        stack.start()
        stack.shell("seed.py", timeout=600, log=logs / "seed.txt", live=True)
        stack.state.write_text(json.dumps({**stack.saved(), "seeded": True, "addons": addons_digest()}))
    elif stack.saved().get("addons") != addons_digest():
        if not getattr(options, "upgrade", False):
            raise Problem("the add-ons changed since this database was built. Run "
                          "'python3 tools/miqdarctl.py demo --upgrade' to update it, or 'make sandbox' for a new story")
        stack.compose("up", "-d", "--wait", "--wait-timeout", "120", "db", timeout=600, log=logs / "database.txt")
        stack.compose("stop", "odoo", timeout=60)
        stack.odoo("-d", stack.database, "-u", UPGRADE, "--stop-after-init", "--no-http", timeout=1200,
                   log=logs / "upgrade.txt")
        stack.state.write_text(json.dumps({**stack.saved(), "addons": addons_digest()}))
    stack.start()
    print(f"open http://127.0.0.1:{stack.saved()['port']} and run 'make credentials' for the logins")
    return 0


def sandbox(_options):
    stack = Stack("sandbox")
    if stack.saved():
        stack.remove()
        shutil.rmtree(stack.folder)
    return demo(None, stack)


def sandbox_clean(_options):
    stack = Stack("sandbox")
    if stack.saved():
        stack.remove()
        shutil.rmtree(stack.folder)
    print("the sandbox is gone, the demonstration was not touched")
    return 0


def credentials(options):
    path = Stack("sandbox" if options.sandbox else "demo").secrets / "logins.json"
    if not path.exists():
        raise Problem("start the demonstration first")
    for login, password in json.loads(path.read_text()).items():
        print(f"{login:22} {password}")
    return 0


def stop(_options):
    stack = Stack("demo")
    if stack.saved():
        stack.compose("stop", timeout=120)
    print("stopped, the data is kept")
    return 0


def test_fast(_options=None, log=None):
    run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-t", "."], timeout=180, log=log)
    return 0


def source_digest():
    """Identity of the tested sources, equal in the checkout and in the archive.

    Documents are left out, because the evidence itself is one of them.
    """
    digest = hashlib.sha256()
    for path in public_files():
        if path.relative_to(ROOT).parts[0] == "docs" or path.name in ("README.md", "MANIFEST.sha256"):
            continue
        digest.update(f"{path.relative_to(ROOT).as_posix()}\0{hashlib.sha256(path.read_bytes()).hexdigest()}\n".encode())
    return digest.hexdigest()


def verify(options):
    """Every step runs alone. A failure is recorded and later dependent steps stay NOT RUN."""
    facts = ready()
    if Stack("demo").running():
        raise Problem("run 'make stop' first, two stacks at once would load this machine")
    stack = Stack("verify")
    if stack.running() or stack.saved():
        stack.remove()
    stack.prepare(facts["docker_cpus"])
    logs = stack.folder / "logs"
    logs.mkdir(exist_ok=True)
    before, tested = {}, source_digest()

    def install():
        stack.install(logs / "install.txt")
        # The module tests get their own copy of the clean installation, before any story exists.
        stack.compose("exec", "-T", "db", "createdb", "-U", "odoo", "-T", stack.database, f"{stack.database}_tests",
                      timeout=120)

    def seed():
        stack.start()
        stack.shell("seed.py", timeout=600, log=logs / "seed.txt", live=True)

    def upgrade():
        stack.compose("stop", "odoo", timeout=60)
        before.update(stack.shell("facts.py", timeout=180, log=logs / "facts-before.txt"))
        stack.odoo("-d", stack.database, "-u", UPGRADE, "--stop-after-init", "--no-http", timeout=1200,
                   log=logs / "upgrade.txt")
        after = stack.shell("facts.py", timeout=180, log=logs / "facts-after.txt")
        if before != after:
            raise Problem("the upgrade changed recorded figures")
        (stack.evidence / "scenario.json").write_text(json.dumps(after, indent=1))

    def documents():
        report = stack.shell("documents.py", timeout=300, log=logs / "documents.txt")
        (stack.evidence / "documents.json").write_text(json.dumps(report, indent=1))
        if not report["ok"]:
            raise Problem("an issued document does not print its own figures")

    def contention():
        stack.start()
        report = stack.shell("contention.py", timeout=600, log=logs / "contention.txt", live=True)
        (stack.evidence / "contention.json").write_text(json.dumps(report, indent=1))
        if not report["ok"]:
            raise Problem("a race produced an unexpected outcome")

    def module_tests():
        log = logs / "module-tests.txt"
        stack.odoo("-d", f"{stack.database}_tests", "-u", "miqdar_demo", "--load-language", "en_US,ar_001",
                   "--test-tags", "miqdar", "--stop-after-init",
                   timeout=3000, log=log)
        found = re.search(r"(\d+) failed, (\d+) error\(s\) of (\d+) tests", log.read_text("utf-8"))
        if not found or found[1] != "0" or found[2] != "0" or found[3] == "0":
            raise Problem(f"the module tests did not pass, see {log}")

    def uninstall():
        copy = f"{stack.database}_disposable"
        stack.compose("stop", "odoo", timeout=60)
        stack.compose("exec", "-T", "db", "createdb", "-U", "odoo", "-T", stack.database, copy, timeout=300)
        if not stack.shell("uninstall.py", timeout=900, log=logs / "uninstall.txt", database=copy)["ok"]:
            raise Problem("the uninstall left modules or removed invoices")

    def browser():
        stack.start()
        stack.compose("--profile", "e2e", "build", "browser", timeout=1500, log=logs / "browser-build.txt")
        stack.compose("--profile", "e2e", "run", "--rm", "-T", "--no-deps", "browser", timeout=900, log=logs / "browser.txt")

    steps = [
        ("fast", lambda: test_fast(log=logs / "fast.txt"), ()),
        ("build", lambda: stack.compose("build", "odoo", timeout=2700, log=logs / "build.txt"), ()),
        ("database", lambda: stack.compose("up", "-d", "--wait", "db", timeout=600, log=logs / "database.txt"), ("build",)),
        ("install", install, ("database",)),
        ("seed", seed, ("install",)),
        ("upgrade", upgrade, ("seed",)),
        ("documents", documents, ("upgrade",)),
        ("uninstall", uninstall, ("upgrade",)),
        ("module_tests", module_tests, ("install",)),
        ("contention", contention, ("upgrade",)),
        ("browser", browser, ("upgrade",)),
    ]
    results = {}
    try:
        for name, action, needs in steps:
            started = time.monotonic()
            if any(results.get(need, {}).get("status") != "PASS" for need in needs):
                results[name] = {"status": "NOT RUN", "detail": "an earlier step did not pass"}
            else:
                try:
                    action()
                    results[name] = {"status": "PASS"}
                except Problem as error:
                    results[name] = {"status": "FAIL", "detail": str(error).replace(str(ROOT), ".")}
            results[name]["seconds"] = round(time.monotonic() - started, 1)
            print(f"{results[name]['status']:8} {name} {results[name].get('detail', '')}", flush=True)
        if source_digest() != tested:
            results["unchanged_sources"] = {"status": "FAIL", "detail": "a source file changed during the run", "seconds": 0}
            print("FAIL     the sources changed during the run, so it proves nothing")
    finally:
        if not options.keep:
            stack.remove()
        (stack.folder / "verification.json").write_text(json.dumps({
            "source_sha256": tested, "odoo": before.get("odoo", ""),
            "finished": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "host": {key: facts[key] for key in ("docker", "compose", "docker_cpus")}, "steps": results}, indent=1))
    print(f"results: {(stack.folder / 'verification.json').relative_to(ROOT)}")
    return 0 if all(step["status"] == "PASS" for step in results.values()) else 1


def public_files():
    """Files of the archive. Anything unexpected stops the package instead of joining it."""
    chosen = set()
    for pattern in PUBLIC:
        for path in ROOT.glob(pattern):
            if path.is_file() and not {"__pycache__", "node_modules"} & set(path.parts):
                if path.is_symlink():
                    raise Problem(f"a link cannot be published: {path.name}")
                if path.suffix not in SUFFIXES and path.name != ".gitignore":
                    raise Problem(f"unexpected file type: {path.relative_to(ROOT)}")
                chosen.add(path)
    for path in chosen:
        content = path.read_bytes()
        for pattern, label in FORBIDDEN:
            if pattern.search(content):
                raise Problem(f"{path.relative_to(ROOT)} contains {label}")
    return sorted(chosen, key=lambda path: path.relative_to(ROOT).as_posix())


def package(options):
    version = (ROOT / "VERSION").read_text().strip()
    folder, name = Path(options.output).resolve(), f"miqdar-{version}"
    files = public_files()
    manifest = "".join(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.relative_to(ROOT).as_posix()}\n"
                       for path in files)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{name}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        entries = [(path.relative_to(ROOT).as_posix(), path.read_bytes()) for path in files]
        for relative, content in [*entries, ("MANIFEST.sha256", manifest.encode())]:
            entry = zipfile.ZipInfo(f"{name}/{relative}", date_time=(2026, 1, 1, 0, 0, 0))
            entry.compress_type, entry.external_attr = zipfile.ZIP_DEFLATED, 0o100644 << 16
            archive.writestr(entry, content)
    checksum = hashlib.sha256(target.read_bytes()).hexdigest()
    (folder / f"{name}.zip.sha256").write_text(f"{checksum}  {target.name}\n")
    print(f"{target}\nsha256 {checksum}\n{len(files)} files, source {source_digest()[:16]}")
    return 0


def rehearse(options):
    """M14. Unpack the archive elsewhere, check every byte, then use its own commands."""
    archive = Path(options.archive or LOCAL / "release" / f"miqdar-{(ROOT / 'VERSION').read_text().strip()}.zip")
    if not archive.is_file():
        raise Problem("run 'make package' first")
    if Stack("demo").running():
        raise Problem("run 'make stop' first, two stacks at once would load this machine")
    record = {"archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(), "status": "FAIL"}
    try:
        with tempfile.TemporaryDirectory(prefix="miqdar-rehearsal-") as place:
            with zipfile.ZipFile(archive) as content:
                for entry in content.namelist():
                    if entry.startswith("/") or ".." in Path(entry).parts:
                        raise Problem("the archive contains an unsafe path")
                content.extractall(place)
            fresh, = Path(place).iterdir()
            for line in (fresh / "MANIFEST.sha256").read_text().splitlines():
                digest, relative = line.split("  ", 1)
                if hashlib.sha256((fresh / relative).read_bytes()).hexdigest() != digest:
                    raise Problem(f"{relative} differs from the manifest")
            try:
                run([sys.executable, "-B", "tools/miqdarctl.py", "rehearse-inside"], cwd=fresh, timeout=4200)
                facts = json.loads((fresh / ".local" / "rehearsal" / "evidence" / "scenario.json").read_text())
                record["odoo"] = facts["odoo"]
                record["native_figures"] = {
                    name: {key: row[key] for key in ("native_total", "native_residual", "maturities")}
                    for name, row in facts["contracts"]["complete"]["certificates"].items()}
            finally:
                with contextlib.suppress(Problem):
                    run([sys.executable, "-B", "tools/miqdarctl.py", "rehearse-clean"], cwd=fresh, timeout=240)
        # The copy is gone as well. Only now is the rehearsal complete.
        record["status"] = "PASS"
    finally:
        record["finished"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        LOCAL.mkdir(exist_ok=True)
        (LOCAL / "rehearsal.json").write_text(json.dumps(record, indent=1))
    print(f"rehearsal {record['status']}, archive {record['archive_sha256'][:16]}")
    return 0


def rehearse_inside(_options):
    """Runs in the unpacked copy: tests, install, story, restart, story again."""
    test_fast()
    stack = Stack("rehearsal")
    demo(None, stack)
    logs = stack.folder / "logs"
    before = stack.shell("facts.py", timeout=180, log=logs / "facts-before.txt")
    stack.compose("restart", "odoo", timeout=180)
    stack.start()
    after = stack.shell("facts.py", timeout=180, log=logs / "facts-after.txt")
    if before != after or not before["contracts"]:
        raise Problem("the figures changed after a restart")
    if not stack.shell("documents.py", timeout=300, log=logs / "documents.txt")["ok"]:
        raise Problem("an issued document does not print its own figures")
    (stack.evidence / "scenario.json").write_text(json.dumps(after))
    stack.compose("--profile", "e2e", "build", "browser", timeout=1500, log=logs / "browser-build.txt")
    stack.compose("--profile", "e2e", "run", "--rm", "-T", "--no-deps", "browser", timeout=900, log=logs / "browser.txt")
    return 0


def rehearse_clean(_options):
    Stack("rehearsal").remove()
    return 0


COMMANDS = {
    "doctor": doctor, "demo": demo, "credentials": credentials, "stop": stop, "sandbox": sandbox,
    "sandbox-clean": sandbox_clean, "test-fast": test_fast,
    "verify": verify, "package": package, "rehearse": rehearse, "rehearse-inside": rehearse_inside,
    "rehearse-clean": rehearse_clean}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=COMMANDS, metavar="command")
    parser.add_argument("--keep", action="store_true", help="verify: keep the stack for inspection")
    parser.add_argument("--upgrade", action="store_true", help="demo: update the add-ons of an existing database")
    parser.add_argument("--sandbox", action="store_true", help="credentials: show the logins of the sandbox")
    parser.add_argument("--output", default=str(LOCAL / "release"), help="package: target folder")
    parser.add_argument("--archive", help="rehearse: archive to test")
    options = parser.parse_args(argv)
    try:
        return COMMANDS[options.command](options)
    except Problem as error:
        print(f"stopped: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
