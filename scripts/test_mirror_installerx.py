import hashlib
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from scripts import mirror_installerx as mirror


UPSTREAM_COMMIT = "816ea54141c452934de71f40813872ad88079e79"
TAG = "26.09"
APK, SOURCE = mirror.names(TAG, UPSTREAM_COMMIT)
DIGEST = "sha256:" + "a" * 64


def release(**overrides):
    data = {
        "tag_name": TAG,
        "draft": False,
        "prerelease": False,
        "assets": [{"name": APK, "digest": DIGEST, "size": 20, "state": "uploaded"}],
    }
    data.update(overrides)
    return data


class MirrorTests(unittest.TestCase):
    def test_strict_tags(self):
        for tag in [TAG, "26.05.01", "v2.3.2"]:
            with self.subTest(tag=tag):
                self.assertEqual(mirror.official_tag(tag), tag)
        for tag in ["26.12.4c51e23", "26.09/../main", "26.09\r\nnext", "--help", " 26.09", ""]:
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                mirror.official_tag(tag)

    def test_stable_and_matching_release_only(self):
        for data in [release(draft=True), release(prerelease=True), release(assets=[]),
                     release(assets=[{"name": APK}, {"name": APK}]), release(tag_name="27.01")]:
            with self.subTest(data=data), self.assertRaises(ValueError):
                mirror.inspect_release(data, TAG)
        self.assertEqual(mirror.inspect_release(release(), TAG), (TAG, APK, DIGEST, 20))

    def test_digest_size_and_upload_state_are_mandatory(self):
        for changed in (
            {"digest": None}, {"digest": "bad"}, {"size": None}, {"size": True},
            {"size": 0}, {"size": "20"}, {"state": "new"},
        ):
            data = release()
            data["assets"][0].update(changed)
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                mirror.inspect_release(data)

    def test_apksigner_requires_exactly_one_pinned_verified_certificate(self):
        pinned = mirror.SIGNER_PIN.read_text(encoding="ascii").strip()
        good = f"Signer #1 certificate SHA-256 digest: {pinned}"
        for output, passes in (
            (good, True), ("", False), (good + "\n" + good, False),
            (good.replace(pinned, "0" * 64), False),
        ):
            with self.subTest(output=output), patch.dict(os.environ, {"APKSIGNER": "apksigner"}), patch.object(
                mirror.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout=output)
            ) as run:
                if passes:
                    mirror.verify_signer(Path("fixture.apk"))
                    self.assertEqual(run.call_args.args[0], ["apksigner", "verify", "--print-certs", "fixture.apk"])
                    self.assertTrue(run.call_args.kwargs["check"])
                else:
                    with self.assertRaisesRegex(ValueError, "signer"):
                        mirror.verify_signer(Path("fixture.apk"))

    def test_api_only_404_is_optional(self):
        for status in (401, 403, 404, 429, 500):
            with self.subTest(status=status), patch.object(
                mirror, "run_gh",
                side_effect=subprocess.CalledProcessError(
                    1, "gh", stderr=f"gh: message (HTTP {status})\n".encode()
                ),
            ):
                if status == 404:
                    self.assertIsNone(mirror.api("repos/example/absent", missing_ok=True))
                else:
                    with self.assertRaises(subprocess.CalledProcessError):
                        mirror.api("repos/example/absent", missing_ok=True)

    def test_annotated_tag_uses_exact_ref_then_commit(self):
        tag_obj = "a" * 40
        with patch.object(mirror, "api", side_effect=[
            {"object": {"type": "tag", "sha": tag_obj}},
            {"object": {"type": "commit", "sha": UPSTREAM_COMMIT}},
        ]) as api:
            self.assertEqual(mirror.resolve_tag(TAG), UPSTREAM_COMMIT)
        self.assertIn(f"/git/ref/tags/{TAG}", api.call_args_list[0].args[0])
        self.assertIn(f"/git/tags/{tag_obj}", api.call_args_list[1].args[0])

    def test_existing_release_skips_and_orphan_tag_fails(self):
        with patch.object(mirror, "api", return_value=release()), patch.object(
            mirror, "release_exists", return_value=True
        ), patch.object(mirror, "run_gh") as gh:
            self.assertIsNone(mirror.prepare(""))
            gh.assert_not_called()
        with patch.object(mirror, "api", return_value={"ref": "refs/tags/26.09"}):
            with self.assertRaisesRegex(ValueError, "tag exists"):
                mirror.assert_no_orphan_tag(TAG)

    def make_files(self, path):
        with zipfile.ZipFile(path / APK, "w") as archive:
            archive.writestr("AndroidManifest.xml", b"fixture")
        with tarfile.open(path / SOURCE, "w:gz") as archive:
            entry = tarfile.TarInfo(f"upstream-repo-{UPSTREAM_COMMIT[:7]}/")
            entry.type = tarfile.DIRTYPE
            archive.addfile(entry)

    def test_checksums_and_source_identity(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work)
            self.make_files(path)
            mirror.check_archives(path / APK, path / SOURCE, UPSTREAM_COMMIT)
            with self.assertRaisesRegex(ValueError, "does not match"):
                mirror.check_archives(path / APK, path / SOURCE, "a" * 40)
            expected = "".join(
                f"{hashlib.sha256((path / name).read_bytes()).hexdigest()}  {name}\n"
                for name in sorted([APK, SOURCE])
            )
            self.assertEqual(mirror.checksum_file(path, SOURCE, APK), expected.encode("ascii"))

    def test_upstream_digest_and_tag_race_fail_closed(self):
        for outcome in ("digest", "size", "tag changed"):
            with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as work:
                path = Path(work) / "release-assets"
                fixture = Path(work) / "fixture"
                fixture.mkdir()
                self.make_files(fixture)

                def fake_gh(*args, **kwargs):
                    if args[0] == "release":
                        (path / APK).write_bytes((fixture / APK).read_bytes())
                    else:
                        kwargs["stdout"].write((fixture / SOURCE).read_bytes())
                    return None

                with patch.object(mirror, "run_gh", side_effect=fake_gh), patch.object(
                    mirror, "resolve_tag", return_value="b" * 40
                ), patch.object(mirror, "verify_signer") as verify:
                    payload = (fixture / APK).read_bytes()
                    digest = "sha256:" + (hashlib.sha256(payload).hexdigest() if outcome != "digest" else "0" * 64)
                    size = len(payload) + (outcome == "size")
                    with self.assertRaisesRegex(ValueError, outcome):
                        mirror.download_payload(TAG, UPSTREAM_COMMIT, digest, size, path)
                    self.assertEqual(verify.call_count, int(outcome == "tag changed"))
                    self.assertFalse((path / "SHA256SUMS.txt").exists())


    def test_publish_write_job_only_and_verified_three_files(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work)
            self.make_files(path)
            sums = path / "SHA256SUMS.txt"
            sums.write_bytes(mirror.checksum_file(path, APK, SOURCE))
            env = {
                "GITHUB_REPOSITORY": mirror.MIRROR,
                "GITHUB_REF": "refs/heads/main",
                "GITHUB_SHA": "a" * 40,
            }
            with patch.dict(os.environ, {**env, "GITHUB_REPOSITORY": "someone/fork"}), patch.object(
                mirror, "run_gh"
            ) as gh:
                with self.assertRaisesRegex(ValueError, "restricted"):
                    mirror.publish(TAG, UPSTREAM_COMMIT, path)
                gh.assert_not_called()
            with patch.dict(os.environ, env), patch.object(
                mirror, "release_exists", return_value=False
            ), patch.object(mirror, "assert_no_orphan_tag"), patch.object(mirror, "run_gh") as gh:
                mirror.publish(TAG, UPSTREAM_COMMIT, path)
                command = gh.call_args.args
                self.assertEqual(command[:3], ("release", "create", TAG))
                self.assertEqual(command[-3:], tuple(str(path / name) for name in (APK, SOURCE, sums.name)))
                self.assertNotIn("--draft", command)
                self.assertNotIn("--latest=false", command)
                mirror.publish(TAG, UPSTREAM_COMMIT, path, requested=TAG)
                self.assertIn("--latest=false", gh.call_args.args)
                with self.assertRaisesRegex(ValueError, "Manual version"):
                    mirror.publish(TAG, UPSTREAM_COMMIT, path, requested="26.05")
                sums.write_bytes(b"wrong")
                with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                    mirror.publish(TAG, UPSTREAM_COMMIT, path)
                self.assertEqual(gh.call_count, 2)


if __name__ == "__main__":
    unittest.main()
