#!/usr/bin/env python3
"""Collect verified release APKs from the app forks into an F-Droid repo dir.

For every app in apps.json this lists the fork's GitHub releases (newest first,
drafts and pre-releases skipped), picks up to `max_versions` releases that have
an asset matching `apk_pattern` plus `<asset>.sha256`, and keeps as many of
them as fit in the size budget (the newest release of every app always counts
first; GitHub Pages sites are capped at 1 GB).

Each APK is then downloaded and accepted only if
  * its SHA-256 matches the release's .sha256 asset,
  * `apksigner verify` passes and the APK is signed by exactly one certificate,
    the one pinned in apps.json,
  * its package name is the one pinned in apps.json,
  * (with --verify-attestations) `gh attestation verify --repo <fork>` passes.
Anything else aborts the run, so a bad asset never reaches the index.

Standard library only; run with `python3 -I`.
"""

import argparse
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime

API = "https://api.github.com"
UA = "fdroid-repo-collector"
SHA256_RE = re.compile(r"^([0-9a-f]{64})[ \t]+\*?(\S+)\s*$")


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def fail(msg):
    log(f"::error::{msg}")
    sys.exit(1)


def request(url, api=False):
    headers = {"User-Agent": UA}
    if api:
        headers["Accept"] = "application/vnd.github+json"
        headers["X-GitHub-Api-Version"] = "2022-11-28"
        token = os.environ.get("GH_TOKEN")
        # The token only ever goes to api.github.com; asset downloads redirect
        # to another host and must not carry it.
        if token and url.startswith(API + "/"):
            headers["Authorization"] = f"Bearer {token}"
    return urllib.request.Request(url, headers=headers)


def get_json(url, api=True):
    with urllib.request.urlopen(request(url, api=api), timeout=60) as r:
        return json.load(r)


def get_text(url, limit=4096):
    with urllib.request.urlopen(request(url), timeout=60) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"{url} is larger than {limit} bytes")
    return data.decode("utf-8")


def download(url, dest, expected_size):
    h = hashlib.sha256()
    size = 0
    with urllib.request.urlopen(request(url), timeout=120) as r, open(dest, "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            size += len(chunk)
            if size > expected_size:
                raise ValueError(f"{url}: more data than the {expected_size} bytes announced")
            h.update(chunk)
            f.write(chunk)
    if size != expected_size:
        raise ValueError(f"{url}: got {size} bytes, release says {expected_size}")
    return h.hexdigest()


def build_tool(name):
    env = os.environ.get(name.upper())
    if env:
        return env
    roots = [os.environ.get(v) for v in ("ANDROID_HOME", "ANDROID_SDK_ROOT")]
    candidates = []
    for root in filter(None, roots):
        candidates += glob.glob(os.path.join(root, "build-tools", "*", name))

    def version_key(path):
        parts = os.path.basename(os.path.dirname(path)).split("-")[0].split(".")
        return [int(p) if p.isdigit() else -1 for p in parts]

    candidates.sort(key=version_key)
    if candidates:
        return candidates[-1]
    found = shutil.which(name)
    if not found:
        fail(f"{name} not found (set ANDROID_HOME or {name.upper()})")
    return found


def candidates_for(app):
    pattern = re.compile(app["apk_pattern"])
    releases = get_json(f"{API}/repos/{app['repo']}/releases?per_page=30")
    found = []
    for rel in releases:
        if rel.get("draft") or rel.get("prerelease"):
            continue
        assets = {a["name"]: a for a in rel.get("assets", []) if a.get("state", "uploaded") == "uploaded"}
        apks = [a for name, a in assets.items() if pattern.match(name)]
        if len(apks) != 1:
            if apks:
                log(f"::warning::{app['repo']} {rel['tag_name']}: {len(apks)} matching APKs, skipped")
            continue
        apk = apks[0]
        sha = assets.get(apk["name"] + ".sha256")
        if not sha:
            log(f"::warning::{app['repo']} {rel['tag_name']}: no {apk['name']}.sha256, skipped")
            continue
        found.append({
            "app": app,
            "tag": rel["tag_name"],
            "published_at": rel["published_at"],
            "name": apk["name"],
            "size": apk["size"],
            "url": apk["browser_download_url"],
            "sha_url": sha["browser_download_url"],
        })
    found.sort(key=lambda c: c["published_at"], reverse=True)
    return found[: app["max_versions"]]


def select(per_app, budget):
    """Newest of every app first, then older versions by age rank, smallest first."""
    chosen, total = [], 0
    depth = max((len(c) for c in per_app), default=0)
    for rank in range(depth):
        tier = sorted((c[rank] for c in per_app if len(c) > rank), key=lambda c: c["size"])
        for cand in tier:
            if total + cand["size"] <= budget:
                chosen.append(cand)
                total += cand["size"]
            elif rank == 0:
                fail(f"latest {cand['name']} does not fit the {budget}-byte budget")
            else:
                log(f"budget: leaving out {cand['name']} ({cand['size']} bytes)")
    return chosen, total


def expected_sha256(cand):
    text = get_text(cand["sha_url"]).strip()
    lines = [l for l in text.splitlines() if l.strip()]
    m = SHA256_RE.match(lines[0]) if len(lines) == 1 else None
    if not m:
        fail(f"{cand['name']}.sha256 is not a single '<sha256>  <file>' line")
    if os.path.basename(m.group(2)) != cand["name"]:
        fail(f"{cand['name']}.sha256 names {m.group(2)!r}")
    return m.group(1)


def live_hashes(index_url):
    try:
        index = get_json(index_url, api=False)
    except (urllib.error.URLError, ValueError) as e:
        log(f"live index not readable ({e}); treating as changed")
        return None
    hashes = set()
    for pkg in index.get("packages", {}).values():
        for v in pkg.get("versions", {}).values():
            hashes.add(v["file"]["sha256"])
    return hashes


def verify_apk(cand, path, apksigner, aapt2, attest):
    app = cand["app"]
    p = subprocess.run([apksigner, "verify", "--print-certs", "-v", path],
                       capture_output=True, text=True)
    if p.returncode != 0:
        fail(f"{cand['name']}: apksigner verify failed:\n{p.stdout}{p.stderr}")
    certs = set(re.findall(r"certificate SHA-256 digest: ([0-9a-f]{64})", p.stdout))
    signers = re.findall(r"^Number of signers: (\d+)$", p.stdout, re.M)
    if certs != {app["signer_sha256"]} or signers != ["1"]:
        fail(f"{cand['name']}: signer {sorted(certs)} (signers: {signers}), "
             f"expected only {app['signer_sha256']}")
    p = subprocess.run([aapt2, "dump", "packagename", path], capture_output=True, text=True)
    if p.returncode != 0 or p.stdout.strip() != app["package"]:
        fail(f"{cand['name']}: package {p.stdout.strip()!r}, expected {app['package']}")
    if attest:
        p = subprocess.run(["gh", "attestation", "verify", path, "--repo", app["repo"]],
                           capture_output=True, text=True)
        if p.returncode != 0:
            fail(f"{cand['name']}: attestation verification failed:\n{p.stdout}{p.stderr}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apps", default="apps.json")
    ap.add_argument("--repo-dir", default="repo")
    ap.add_argument("--budget", type=int, default=950_000_000,
                    help="max total APK bytes (default: 950 MB, under the 1 GB Pages cap)")
    ap.add_argument("--live-index", help="URL of the published index-v2.json")
    ap.add_argument("--force", action="store_true",
                    help="collect even if the live index already has the same APKs")
    ap.add_argument("--verify-attestations", action="store_true")
    ap.add_argument("--github-output", default=os.environ.get("GITHUB_OUTPUT"))
    args = ap.parse_args()

    with open(args.apps) as f:
        apps = json.load(f)["apps"]

    per_app = []
    for app in apps:
        cands = candidates_for(app)
        if not cands:
            log(f"::notice::{app['repo']}: no usable release yet, skipped")
        per_app.append(cands)
    chosen, total = select(per_app, args.budget)
    if not chosen:
        fail("no APKs to publish")
    for c in chosen:
        c["sha256"] = expected_sha256(c)

    changed = True
    if args.live_index and not args.force:
        live = live_hashes(args.live_index)
        changed = live != {c["sha256"] for c in chosen}
    if args.github_output:
        with open(args.github_output, "a") as f:
            f.write(f"changed={'true' if changed else 'false'}\n")
    if not changed:
        log("live index already serves exactly these APKs; nothing to do")
        return

    os.makedirs(args.repo_dir, exist_ok=True)
    stray = [n for n in os.listdir(args.repo_dir) if n.endswith(".apk")]
    if stray:
        fail(f"{args.repo_dir} already holds APKs: {stray}")
    apksigner, aapt2 = build_tool("apksigner"), build_tool("aapt2")
    summary = ["| App | Release | APK | SHA-256 |", "|---|---|---|---|"]
    for c in chosen:
        final = os.path.join(args.repo_dir, c["name"])
        part = final + ".part"
        log(f"downloading {c['app']['repo']} {c['tag']}: {c['name']} ({c['size']} bytes)")
        got = download(c["url"], part, c["size"])
        if got != c["sha256"]:
            os.unlink(part)
            fail(f"{c['name']}: SHA-256 {got}, release .sha256 says {c['sha256']}")
        verify_apk(c, part, apksigner, aapt2, args.verify_attestations)
        # fdroid update --use-date-from-apk takes "added" from the mtime.
        ts = datetime.fromisoformat(c["published_at"].replace("Z", "+00:00")).timestamp()
        os.utime(part, (ts, ts))
        os.rename(part, final)
        log(f"accepted {c['name']} sha256={got}")
        summary.append(f"| {c['app']['package']} | {c['tag']} | {c['name']} | `{got}` |")
    summary.append(f"\nTotal APK size: {total} bytes (budget {args.budget}).")
    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary:
        with open(step_summary, "a") as f:
            f.write("\n".join(summary) + "\n")
    print("\n".join(summary))


if __name__ == "__main__":
    main()
