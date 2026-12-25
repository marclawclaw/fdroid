#!/usr/bin/env python3
"""Sanity-check a freshly built F-Droid repo dir before it is published.

  * entry.jar and index-v1.jar verify (jarsigner) and are signed by
    exactly the expected repo key (SHA-256 of the certificate);
  * entry.json points at the index-v2.json that is actually there;
  * every APK in the dir is in index-v2.json, and every version in the index
    is an APK from apps.json, signed by that app's pinned certificate;
  * the whole site stays under the size limit.

Usage: check_site.py <repo dir> <apps.json> <expected fingerprint> [<site dir> <max bytes>]
Standard library only; run with `python3 -I`.
"""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile


def fail(msg):
    print(f"::error::{msg}", file=sys.stderr)
    sys.exit(1)


def jar_fingerprint(path, allow_sha1=False):
    cmd = ["jarsigner", "-verify", path]
    if allow_sha1:
        # index-v1.jar is signed with SHA1withRSA on purpose (old clients);
        # recent JDKs treat that as unsigned unless SHA1 is re-enabled.
        props = os.path.join(tempfile.mkdtemp(), "java.security")
        with open(props, "w") as f:
            f.write("jdk.jar.disabledAlgorithms=MD2, MD5, RSA keySize < 1024\n")
        cmd.insert(1, f"-J-Djava.security.properties={props}")
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0 or "jar verified." not in p.stdout:
        fail(f"{path}: jarsigner -verify failed:\n{p.stdout}{p.stderr}")
    p = subprocess.run(["keytool", "-printcert", "-jarfile", path], capture_output=True, text=True)
    fps = re.findall(r"SHA256: ([0-9A-F:]{95})", p.stdout)
    if p.returncode != 0 or len(fps) != 1:
        fail(f"{path}: expected exactly one signer certificate, got {fps}")
    return fps[0].replace(":", "").lower()


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    if len(sys.argv) not in (4, 6):
        fail(__doc__)
    repo, apps_json, expected = sys.argv[1], sys.argv[2], sys.argv[3].replace(":", "").lower()

    for jar in ("entry.jar", "index-v1.jar"):
        got = jar_fingerprint(os.path.join(repo, jar), allow_sha1=jar == "index-v1.jar")
        if got != expected:
            fail(f"{jar} signed by {got}, expected {expected}")

    with open(os.path.join(repo, "entry.json")) as f:
        entry = json.load(f)
    idx = os.path.join(repo, entry["index"]["name"].lstrip("/"))
    if sha256(idx) != entry["index"]["sha256"]:
        fail("entry.json does not match index-v2.json")
    with open(idx) as f:
        index = json.load(f)
    with open(apps_json) as f:
        apps = {a["package"]: a for a in json.load(f)["apps"]}

    listed = set()
    for pkg, data in index["packages"].items():
        if pkg not in apps:
            fail(f"index lists unexpected package {pkg}")
        for ver in data["versions"].values():
            name = ver["file"]["name"].lstrip("/")
            signers = ver["manifest"].get("signer", {}).get("sha256", [])
            if signers != [apps[pkg]["signer_sha256"]]:
                fail(f"{name}: index signer {signers}, expected {apps[pkg]['signer_sha256']}")
            if sha256(os.path.join(repo, name)) != ver["file"]["sha256"]:
                fail(f"{name}: does not match its index entry")
            listed.add(name)
            print(f"ok {pkg} {ver['manifest']['versionName']} ({ver['manifest']['versionCode']}) {name}")
    on_disk = {n for n in os.listdir(repo) if n.endswith(".apk")}
    if on_disk != listed:
        fail(f"APKs on disk {sorted(on_disk)} differ from the index {sorted(listed)}")

    if len(sys.argv) == 6:
        site, limit = sys.argv[4], int(sys.argv[5])
        total = sum(os.path.getsize(os.path.join(d, n)) for d, _, ns in os.walk(site) for n in ns)
        print(f"site size {total} bytes (limit {limit})")
        if total > limit:
            fail(f"site is {total} bytes, over {limit}")
    print(f"index signed by {expected}; {len(listed)} APKs")


if __name__ == "__main__":
    main()
