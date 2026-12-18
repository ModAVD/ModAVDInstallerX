#!/usr/bin/env python3
"""Stage and publish byte-for-byte copies of official InstallerX assets."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import zipfile


UPSTREAM = "wxxsfxyzm/InstallerX-Revived"
MIRROR = "ModAVD/ModAVDInstallerX"
# Current calendar tags (YY.MM or YY.MM.DD) and historical vMAJOR.MINOR.PATCH.
TAG = re.compile(r"(?:[0-9]{2}\.[0-9]{2}(?:\.[0-9]{2})?|v[0-9]+\.[0-9]+\.[0-9]+)")
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
OUT = Path("release-assets")
SIGNER_PIN = Path(__file__).resolve().parents[1] / "upstream-signer.sha256"
SIGNER_LINE = re.compile(r"Signer #[0-9]+ certificate SHA-256 digest: ([0-9a-f]{64})", re.ASCII)


def official_tag(value):
    if not isinstance(value, str) or not TAG.fullmatch(value):
        raise ValueError("Invalid upstream stable tag")
    return value


def commit_id(value):
    if not isinstance(value, str) or not SHA.fullmatch(value):
        raise ValueError("Invalid Git commit/object ID")
    return value


def run_gh(*args, **kwargs):
    return subprocess.run(["gh", *args], check=True, **kwargs)


def api(path, *, missing_ok=False):
    try:
        result = run_gh("api", "--hostname", "github.com", path, capture_output=True)
    except subprocess.CalledProcessError as exc:
        # Only a true 404 means it is safe to proceed. API/auth errors fail closed.
        if missing_ok and re.search(rb"\(HTTP 404\)\s*$", exc.stderr or b""):
            return None
        raise
    return json.loads(result.stdout)


def resolve_tag(tag):
    entry = api(f"repos/{UPSTREAM}/git/ref/tags/{official_tag(tag)}")["object"]
    # Unwrap annotated tags; never accept a branch, tree, or blob as the source.
    for _ in range(8):
        sha = commit_id(entry["sha"])
        if entry["type"] == "commit":
            return sha
        if entry["type"] != "tag":
            break
        entry = api(f"repos/{UPSTREAM}/git/tags/{sha}")["object"]
    raise ValueError("Upstream tag does not resolve to a commit")


def inspect_release(release, requested=""):
    tag = official_tag(release["tag_name"])
    if requested and tag != requested:
        raise ValueError("Upstream release does not match the requested tag")
    if release["draft"] is not False or release["prerelease"] is not False:
        raise ValueError("Upstream release is not a published stable release")

    apk = f"InstallerX-Revived-online-{tag}.apk"
    matches = [asset for asset in release["assets"] if asset.get("name") == apk]
    if len(matches) != 1:
        raise ValueError("Expected exactly one official online APK")
    asset = matches[0]
    digest = asset.get("digest")
    if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
        raise ValueError("Missing or malformed upstream APK digest")
    size = asset.get("size")
    if type(size) is not int or size <= 0 or asset.get("state") != "uploaded":
        raise ValueError("Missing or invalid upstream APK size or state")
    return tag, apk, digest, size


def names(tag, sha):
    tag = official_tag(tag)
    sha = commit_id(sha)
    return (
        f"InstallerX-Revived-online-{tag}.apk",
        f"InstallerX-Revived-{tag}-{sha[:12]}.tar.gz",
    )


def checksum_file(directory, *files):
    # All names are derived ASCII names; explicitly sort by bytes, not locale.
    return "".join(
        f"{file_digest(directory / name)}  {name}\n"
        for name in sorted(files, key=str.encode)
    ).encode("ascii")


def file_digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def release_exists(tag):
    return api(f"repos/{MIRROR}/releases/tags/{official_tag(tag)}", missing_ok=True) is not None


def assert_no_orphan_tag(tag):
    if api(f"repos/{MIRROR}/git/ref/tags/{official_tag(tag)}", missing_ok=True) is not None:
        raise ValueError("Mirror tag exists without a release; maintainer action is required")


def check_archives(apk, source, sha):
    with zipfile.ZipFile(apk) as archive:
        if "AndroidManifest.xml" not in archive.namelist():
            raise ValueError("Downloaded APK does not contain its Android manifest")
    # Open only the archive header. The mirror never extracts or executes source/APK files.
    with tarfile.open(source, "r:gz") as archive:
        first = archive.next()
        root = first.name.split("/", 1)[0] if first else ""
        if not re.fullmatch(r"[a-zA-Z0-9_.-]+-[0-9a-f]{7,40}", root):
            raise ValueError("Unexpected upstream source archive root")
        if not sha.startswith(root.rsplit("-", 1)[-1]):
            raise ValueError("Source archive root does not match the requested commit")


def verify_signer(apk):
    """Check the verified APK's one expected signing certificate."""
    expected = SIGNER_PIN.read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ValueError("Invalid upstream signer pin")
    result = subprocess.run(
        [os.environ["APKSIGNER"], "verify", "--print-certs", str(apk)],
        check=True, capture_output=True, text=True, encoding="utf-8",
    )
    reported = [
        match.group(1)
        for line in result.stdout.splitlines()
        if (match := SIGNER_LINE.fullmatch(line))
    ]
    if reported != [expected]:
        raise ValueError("Upstream APK signer does not match the pinned certificate")


def download_payload(tag, sha, digest, size, directory):
    """Fetch and verify only public upstream files; never writes to GitHub."""
    apk_name, source_name = names(tag, sha)
    directory.mkdir()
    run_gh(
        "release", "download", tag, "--repo", f"github.com/{UPSTREAM}",
        "--pattern", apk_name, "--dir", str(directory),
    )
    apk = directory / apk_name
    source = directory / source_name
    if apk.stat().st_size != size:
        raise ValueError("Downloaded APK differs from the upstream release size")
    if f"sha256:{file_digest(apk)}" != digest:
        raise ValueError("Downloaded APK differs from the upstream release digest")
    verify_signer(apk)
    with source.open("wb") as target:
        run_gh("api", "--hostname", "github.com", f"repos/{UPSTREAM}/tarball/{sha}", stdout=target)
    check_archives(apk, source, sha)
    if resolve_tag(tag) != sha:
        raise ValueError("Upstream tag changed while downloading; will not publish")
    (directory / "SHA256SUMS.txt").write_bytes(checksum_file(directory, apk_name, source_name))
    print(f"Staged stable InstallerX {tag} from {sha}.")


def prepare(requested, directory=OUT):
    if requested:
        official_tag(requested)
    endpoint = f"tags/{requested}" if requested else "latest"
    release = api(f"repos/{UPSTREAM}/releases/{endpoint}")
    tag, _apk_name, digest, size = inspect_release(release, requested)
    if release_exists(tag):
        print(f"Mirror already has {tag}; nothing to do.")
        return None
    assert_no_orphan_tag(tag)
    sha = resolve_tag(tag)
    download_payload(tag, sha, digest, size, directory)
    return tag, sha


def publish(tag, source_sha, directory=OUT, *, requested=""):
    """Only intended for the write-permission job on this repository's main."""
    apk, source = names(tag, source_sha)
    if os.environ.get("GITHUB_REPOSITORY") != MIRROR or os.environ.get("GITHUB_REF") != "refs/heads/main":
        raise ValueError("Publishing is restricted to the mirror repository's main branch")
    target = commit_id(os.environ["GITHUB_SHA"])
    if requested and official_tag(requested) != tag:
        raise ValueError("Manual version does not match the prepared mirror")
    latest = ("--latest=false",) if requested else ()
    expected = {apk, source, "SHA256SUMS.txt"}
    if {entry.name for entry in directory.iterdir()} != expected or any(
        not (directory / name).is_file() or (directory / name).is_symlink() for name in expected
    ):
        raise ValueError("Mirror build artifact has an unexpected layout")
    if (directory / "SHA256SUMS.txt").read_bytes() != checksum_file(directory, apk, source):
        raise ValueError("Mirror build artifact checksum mismatch")
    if release_exists(tag):
        print(f"Mirror already has {tag}; nothing to do.")
        return
    assert_no_orphan_tag(tag)
    # Notes are constructed from validated tag/SHA and a fixed official repository.
    notes = (
        f"上游版本 / Upstream version: {tag}\n\n"
        f"上游提交 / Upstream commit: {source_sha}\n\n"
        f"上游发布 / Upstream release: https://github.com/{UPSTREAM}/releases/tag/{tag}\n"
    )
    run_gh(
        "release", "create", tag, "--repo", f"github.com/{MIRROR}",
        "--target", target, "--title", f"InstallerX-Revived {tag}", "--notes", notes,
        *latest,
        *(str(directory / name) for name in (apk, source, "SHA256SUMS.txt")),
    )


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in {"prepare", "publish"}:
        raise ValueError("Usage: mirror_installerx.py prepare|publish")
    if sys.argv[1] == "publish":
        publish(
            os.environ["MIRROR_VERSION"], os.environ["MIRROR_SOURCE_COMMIT"],
            requested=os.environ.get("UPSTREAM_VERSION", ""),
        )
        return
    result = prepare(os.environ.get("UPSTREAM_VERSION", ""))
    if result and os.environ.get("GITHUB_OUTPUT"):
        tag, sha = result
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8", newline="\n") as out:
            out.write(f"prepared=true\nversion={tag}\nsource_commit={sha}\n")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError, tarfile.TarError, zipfile.BadZipFile) as exc:
        # Do not echo unvalidated upstream metadata or captured request contents.
        print(f"InstallerX mirror did not complete: {type(exc).__name__}", file=sys.stderr)
        if isinstance(exc, ValueError):
            print(str(exc), file=sys.stderr)
        sys.exit(1)
