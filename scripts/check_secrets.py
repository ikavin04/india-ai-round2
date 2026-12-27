"""Scan reachable Git history without displaying matched credential values."""
import argparse
import re
import subprocess
from pathlib import PurePosixPath

FORMATS = {
    "Google API key": rb"AIza[A-Za-z0-9_-]{30,}|AQ\.[A-Za-z0-9_-]{30,}",
    "GitHub token": rb"gh[pousr]_[A-Za-z0-9]{25,}|github_pat_[A-Za-z0-9_]{20,}",
    "API token": rb"sk-[A-Za-z0-9_-]{24,}|xox[baprs]-[A-Za-z0-9-]{10,}",
    "AWS access ID": rb"(?:AKIA|ASIA)[A-Z0-9]{16}",
    "JWT": rb"eyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+",
    "private key": rb"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "credential URI": rb"(?:https?|postgres(?:ql)?|mysql|redis|mongodb(?:\+srv)?)://[^\s:/]+:[^\s/@]+@",
    "provider webhook secret": rb"whsec_[A-Za-z0-9_]{10,}",
}
# Explicit assignments in dotenv, shell and Python test/config code. Ignore
# expressions and placeholders, but flag nonempty literal values, even short ones.
ASSIGN = re.compile(
    rb"""(?im)^[ \t]*(?:export[ \t]+|\$env:)?(?P<name>[A-Z0-9_]*(?:API_KEY|SECRET|PASSWORD|ACCESS_TOKEN|AUTH_TOKEN|ACCESS_KEY)[A-Z0-9_]*)[ \t]*=[ \t]*(?:"(?P<dq>[^"\r\n]*)"|'(?P<sq>[^'\r\n]*)'|(?P<bare>[A-Za-z0-9_.+/=-]+)[ \t]*(?:#.*)?$)"""
)
PY_ENV = re.compile(
    rb"""(?m)^\s*os\.environ\[["'](?P<name>[A-Z0-9_]*(?:API_KEY|SECRET|PASSWORD|TOKEN|ACCESS_KEY)[A-Z0-9_]*)["']\]\s*=\s*["'](?P<value>[^"'\r\n]+)["']"""
)
PLACEHOLDERS = {b"replace-with-long-random-secret", b"replace-with-provider-secret"}
FIXTURES = {b"local-test-secret-not-for-production", b"local-webhook-secret"}


def git(*args):
    return subprocess.check_output(["git", *args])


def forbidden_path(path):
    name = PurePosixPath(path).name.lower()
    return ((name.startswith(".env") and name not in {".env.example", ".env.sample"})
            or name.endswith((".pem", ".key", ".p12", ".pfx", ".db", ".sqlite", ".sqlite3",
                              ".db-wal", ".db-shm"))
            or name in {"id_rsa", "id_ed25519", "credentials.json", "service-account.json"})


def findings(path, data):
    for label, pattern in FORMATS.items():
        for match in re.finditer(pattern, data):
            # The challenge's known mock webhook value is public, not a production secret.
            if label == "provider webhook secret" and match.group() == b"whsec_" + b"aiopen_r2_test":
                continue
            yield label
            break
    for match in ASSIGN.finditer(data):
        value = next(v for v in (match["dq"], match["sq"], match["bare"]) if v is not None)
        if (not value or value.startswith((b"$", b"<"))
                or (path == ".env.example" and value in PLACEHOLDERS)):
            continue
        yield "literal " + match["name"].decode()
    for match in PY_ENV.finditer(data):
        if path == "tests/test_api.py" and match["value"] in FIXTURES:
            continue
        yield "literal " + match["name"].decode()


def scan(refs):
    if git("rev-parse", "--is-shallow-repository").strip() == b"true":
        raise RuntimeError("Fetch complete history before scanning")
    commits = git("rev-list", *refs).decode().splitlines()
    if not commits:
        raise RuntimeError("No commits to scan")
    objects = {}
    for commit in commits:
        for entry in git("ls-tree", "-r", "-z", commit).split(b"\0"):
            if not entry:
                continue
            metadata, path_bytes = entry.split(b"\t", 1)
            _, kind, oid = metadata.decode().split()
            if kind == "blob":
                objects.setdefault(oid, set()).add(path_bytes.decode(errors="replace"))
    issues = set()
    for oid, paths in objects.items():
        data = git("cat-file", "blob", oid)
        for path in paths:
            if forbidden_path(path):
                issues.add((path, "sensitive file name"))
            issues.update((path, label) for label in findings(path, data))
    for commit in commits:
        issues.update((commit[:12], label) for label in findings("<commit message>", git("log", "-1", "--format=%B", commit)))
    print(f"Scanned {len(commits)} commits and {len(objects)} distinct file versions.")
    for path, label in sorted(issues):
        print(f"REVIEW {path}: {label}")
    print(f"{len(issues)} suspicious path/pattern pairs (values omitted).")
    return not issues


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("refs", nargs="*", default=["HEAD"], help="Git refs to scan (default HEAD)")
    args = parser.parse_args()
    raise SystemExit(0 if scan(args.refs) else 1)
