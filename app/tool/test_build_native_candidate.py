"""Adversarial export checks use synthetic configuration, never production values."""
from pathlib import Path
import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import build_native_candidate

from audit_native_candidate import LEGACY_DEBUG_CERTIFICATE, evidence_privacy, signing_config
from audit_native_candidate import digest as audit_file_digest
from build_native_candidate import ABIS, audit_apk, capture, digest
from sign_native_candidate import (
    ARTIFACT_PREFIX,
    WORKFLOW_PATH,
    atomic_candidate,
    payload,
    preserved,
    preservation_baseline,
    tracked_inputs,
    validate_input_path,
    verify_remote_provenance,
    verify_tracked_inputs,
)


def file_digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class ArtifactPrivacyTest(unittest.TestCase):
    config = {'SUPABASE_URL': 'https://synthetic.invalid', 'SUPABASE_ANON_KEY': 'synthetic-client-value'}

    def archive(self, extra=None, omitted=None):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        path = Path(temporary.name) / 'test.apk'
        with zipfile.ZipFile(path, 'w') as archive:
            for abi in ABIS:
                for library in ('libapp.so', 'libflutter.so'):
                    name = f'lib/{abi}/{library}'
                    if name != omitted:
                        data = '\0'.join(self.config.values()) if library == 'libapp.so' else 'engine'
                        archive.writestr(name, data)
            for name, data in (extra or {}).items():
                archive.writestr(name, data)
        return path

    def test_local_build_stops_before_environment_or_sdk_access(self):
        original_umask = os.umask(0o022)
        try:
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaisesRegex(AssertionError, 'Ephemeral CI only'):
                    build_native_candidate.main()
            self.assertEqual(os.umask(original_umask), 0o077)
        finally:
            os.umask(original_umask)

    def test_local_build_test_restores_each_callers_umask(self):
        original_umask = os.umask(0o022)
        try:
            for mask in (0o022, 0o002, 0o077):
                with self.subTest(umask=oct(mask)):
                    os.umask(mask)
                    result = unittest.TestResult()
                    ArtifactPrivacyTest('test_local_build_stops_before_environment_or_sdk_access').run(result)
                    self.assertTrue(result.wasSuccessful(), (result.errors, result.failures))
                    self.assertEqual(os.umask(mask), mask)
            # Cleanup must also run when the nested test fails unexpectedly.
            with patch.object(build_native_candidate, 'main', side_effect=RuntimeError('synthetic')):
                result = unittest.TestResult()
                ArtifactPrivacyTest('test_local_build_stops_before_environment_or_sdk_access').run(result)
                self.assertEqual(len(result.errors), 1)
                self.assertEqual(os.umask(0o077), 0o077)
        finally:
            os.umask(original_umask)

    def test_encoded_defines_are_rejected(self):
        encoded = base64.b64encode(b'SUPABASE_URL=https://synthetic.invalid')
        with self.assertRaises(AssertionError):
            audit_apk(self.archive({'assets/innocent.bin': encoded}), self.config)

    def test_bootstrap_diagnostics_do_not_corrupt_machine_json(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            out, err = root / 'stdout', root / 'stderr'
            result = capture([sys.executable, '-c', 'import sys; print("Building tool", file=sys.stderr); print(\'{"version":"pinned"}\')'], root, out, err)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(json.loads(out.read_bytes()), {'version': 'pinned'})
            self.assertEqual(err.read_text(), 'Building tool\n')

    def test_compiled_public_config_is_allowed(self):
        self.assertEqual(len(audit_apk(self.archive(), self.config)), 6)

    def test_renamed_raw_config_is_rejected(self):
        for value in self.config.values():
            with self.subTest(value=value), self.assertRaises(AssertionError):
                audit_apk(self.archive({'assets/innocent.bin': value}), self.config)

    def test_forbidden_files_are_rejected(self):
        for name in ('assets/.env', 'assets/key.jks', 'assets/main.dart', 'assets/client-config.json'):
            with self.subTest(name=name), self.assertRaises(AssertionError):
                audit_apk(self.archive({name: 'unrelated'}), self.config)

    def test_renamed_key_is_rejected(self):
        with self.assertRaises(AssertionError):
            audit_apk(self.archive({'assets/innocent.bin': b'\xfe\xed\xfe\xedsecret'}), self.config)

    def test_renamed_source_is_rejected(self):
        source = b'void main() => runApp(const PrivateApp());'
        with self.assertRaises(AssertionError):
            audit_apk(self.archive({'assets/innocent.bin': source}), self.config, {digest(source)})

    def test_captured_callback_is_rejected(self):
        with self.assertRaises(AssertionError):
            audit_apk(self.archive({'assets/innocent.bin': 'pl.pickteams://auth/callback?code=syntheticCode1234'}), self.config)

    def test_reviewer_fragment_capture_is_rejected(self):
        # Reviewer's exact synthetic negative case from tooling-review-1.
        captured = 'pl.pickteams://auth/callback#access_token=syntheticToken1234&refresh_token=syntheticRefresh1234'
        with self.assertRaises(AssertionError):
            audit_apk(self.archive({'assets/capture.bin': captured}), self.config)

    def test_callback_query_positive_negative_pair(self):
        bare = 'pl.pickteams://auth/callback'
        # Positive: the bare compiled callback literal stays allowed.
        self.assertTrue(audit_apk(self.archive({'assets/route.bin': bare}), self.config))
        # Negative pair member: credential-bearing query is rejected.
        with self.assertRaises(AssertionError):
            audit_apk(self.archive({'assets/route.bin': bare + '?access_token=syntheticToken1234'}), self.config)
        # Negative pair member: credential-bearing fragment is rejected.
        with self.assertRaises(AssertionError):
            audit_apk(self.archive({'assets/route.bin': bare + '#refresh_token=syntheticRefresh1234'}), self.config)

    def test_signing_comparison_ignores_only_signature_metadata(self):
        first = self.archive({'META-INF/CERT.SF': 'old', 'META-INF/NOTICE': 'notice'})
        second = self.archive({'META-INF/CERT.SF': 'new', 'META-INF/NOTICE': 'notice'})
        self.assertEqual(payload(first), payload(second))
        changed = self.archive({'META-INF/CERT.SF': 'new', 'META-INF/NOTICE': 'tampered'})
        self.assertNotEqual(payload(first), payload(changed))
        changed_aot = self.archive({'lib/other/libapp.so': 'tampered'})
        self.assertNotEqual(payload(first), payload(changed_aot))

    def test_missing_abi_is_rejected(self):
        with self.assertRaises(AssertionError):
            audit_apk(self.archive(omitted='lib/arm64-v8a/libapp.so'), self.config)


class PreservationTest(unittest.TestCase):
    """No production access: every path and byte belongs to a temporary fixture."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.base = self.root / 'protected'
        self.base.mkdir()
        self.legacy = {self.base / 'pickteams-release.apk', self.base / 'gradle/gradle.properties'}
        self.mandatory = {self.base / name for name in (
            'client-config.json', 'build-version.txt', 'jdk-path.txt',
            'signing-certificate.der', 'signing.properties')}
        self.mandatory |= {self.root / name for name in (
            'configured-keystore', 'debug-keystore', 'public/download.apk', 'signer.py')}
        self.paths = self.mandatory | self.legacy
        for path in self.paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'synthetic nonsecret bytes')
            path.chmod(0o600)
        self.before = self.root / 'before.json'

    def prior_absence(self):
        baseline = preserved(self.paths)
        for path in self.legacy:
            path.unlink()
            baseline[str(path)] = {'state': 'missing'}
        self.before.write_text(json.dumps(baseline))
        return baseline

    def check(self):
        return preservation_baseline(self.paths, self.base, self.before)

    def test_regular_files_keep_exact_hash_size_mode_and_initial_baseline(self):
        paths, baseline, absent = self.check()
        self.assertEqual(paths, self.paths)
        self.assertEqual(absent, set())
        self.assertEqual(baseline, json.loads(self.before.read_text()))
        for path in self.paths:
            self.assertEqual(baseline[str(path)], dict(sha256=file_digest(path),
                                                     bytes=25, mode='0o600'))
        self.assertEqual(self.check(), (paths, baseline, absent))

    def test_only_prior_explicit_absence_can_be_preserved(self):
        prior = self.prior_absence()
        original = self.before.read_bytes()
        paths, baseline, absent = self.check()
        self.assertEqual(absent, self.legacy)
        self.assertEqual(baseline, prior)
        self.assertEqual(preserved(paths, base=self.base, expected_absent=absent), baseline)
        self.assertEqual(self.before.read_bytes(), original)

    def test_no_prior_baseline_does_not_authorize_missing_legacy(self):
        for path in self.legacy:
            with self.subTest(path=path.name):
                path.unlink()
                with self.assertRaises(FileNotFoundError):
                    self.check()
                self.assertFalse(self.before.exists())
                path.write_bytes(b'synthetic nonsecret bytes')

    def test_disappearance_from_a_regular_baseline_is_not_auto_accepted(self):
        self.check()
        original = self.before.read_bytes()
        for path in self.paths:
            with self.subTest(path=path.name):
                content = path.read_bytes()
                path.unlink()
                with self.assertRaises(FileNotFoundError):
                    self.check()
                self.assertEqual(self.before.read_bytes(), original)
                path.write_bytes(content)
                path.chmod(0o600)

    def test_missing_mandatory_paths_cannot_be_authorized_by_state(self):
        baseline = self.prior_absence()
        for path in self.mandatory:
            with self.subTest(path=path.name):
                changed = dict(baseline, **{str(path): {'state': 'missing'}})
                self.before.write_text(json.dumps(changed))
                with self.assertRaisesRegex(AssertionError, 'Unapproved expected absence'):
                    self.check()

    def test_allowance_is_exact_and_cannot_escape_or_move_to_another_base(self):
        outside = self.root / 'pickteams-release.apk'
        for path in [outside, self.base / 'other.apk', self.base / 'gradle/../pickteams-release.apk']:
            with self.subTest(path=str(path)), self.assertRaisesRegex(AssertionError, 'Unapproved expected absence'):
                preserved({path}, base=self.base, expected_absent={path})
        with self.assertRaisesRegex(AssertionError, 'Unapproved expected absence'):
            preserved(self.paths, expected_absent=self.legacy)
        with self.assertRaisesRegex(AssertionError, 'Unapproved expected absence'):
            preserved(self.mandatory, base=self.base, expected_absent=self.legacy)
        alias = self.root / 'base-alias'
        alias.symlink_to(self.base, target_is_directory=True)
        with self.assertRaisesRegex(AssertionError, 'Noncanonical protected base'):
            preserved(self.paths, base=alias, expected_absent=self.legacy)

    def test_unexpected_creation_of_file_directory_fifo_or_link_is_rejected(self):
        paths, baseline, absent = self.check_after_prior_absence()
        for path in self.legacy:
            for kind in ['file', 'directory', 'fifo', 'link', 'dangling-link']:
                with self.subTest(path=path.name, kind=kind):
                    if kind == 'file': path.write_bytes(b'')
                    elif kind == 'directory': path.mkdir()
                    elif kind == 'fifo': os.mkfifo(path)
                    else: path.symlink_to(self.root / ('nonexistent' if kind == 'dangling-link' else 'signer.py'))
                    try:
                        with self.assertRaises((AssertionError, OSError)):
                            preserved(paths, base=self.base, expected_absent=absent)
                        with self.assertRaises((AssertionError, OSError)):
                            self.check()
                    finally:
                        if kind == 'directory': path.rmdir()
                        else: path.unlink()
        self.assertEqual(preserved(paths, base=self.base, expected_absent=absent), baseline)

    def check_after_prior_absence(self):
        self.prior_absence()
        return self.check()

    def test_missing_parent_is_absence_but_parent_links_are_rejected(self):
        paths, baseline, absent = self.check_after_prior_absence()
        parent = self.base / 'gradle'
        parent.rmdir()
        self.assertEqual(preserved(paths, base=self.base, expected_absent=absent), baseline)
        for target in [self.root / 'nonexistent', self.root]:
            parent.symlink_to(target, target_is_directory=True)
            try:
                with self.assertRaises(OSError):
                    preserved(paths, base=self.base, expected_absent=absent)
            finally: parent.unlink()

    def test_permission_error_is_not_absence_even_for_authorized_path(self):
        paths, _, absent = self.check_after_prior_absence()
        real_open = os.open
        def denied(name, *args, **kwargs):
            if name == 'pickteams-release.apk': raise PermissionError('synthetic denial')
            return real_open(name, *args, **kwargs)
        with patch('sign_native_candidate.os.open', side_effect=denied):
            with self.assertRaises(PermissionError):
                preserved(paths, base=self.base, expected_absent=absent)

    def test_existing_inputs_reject_links_directories_and_fifos(self):
        path = self.root / 'node'
        for kind in ['link', 'dangling-link', 'directory', 'fifo']:
            with self.subTest(kind=kind):
                if kind == 'directory': path.mkdir()
                elif kind == 'fifo': os.mkfifo(path)
                else: path.symlink_to(self.root / ('signer.py' if kind == 'link' else 'missing'))
                try:
                    with self.assertRaises((AssertionError, OSError)):
                        preserved({path})
                finally:
                    if kind == 'directory': path.rmdir()
                    else: path.unlink()

    def test_content_size_mode_and_wider_signer_public_integrity_are_retained(self):
        wider = self.root / 'wider-protected'
        wider.write_bytes(b'wider synthetic bytes')
        self.before.write_text(json.dumps(preserved(self.paths | {wider})))
        paths, baseline, absent = self.check()
        self.assertIn(wider, paths)
        for path in paths:
            for kind in ['same-size-content', 'size', 'mode']:
                with self.subTest(path=path.name, kind=kind):
                    original, mode = path.read_bytes(), path.stat().st_mode & 0o777
                    if kind == 'mode': path.chmod(0o400)
                    else: path.write_bytes(b'x' * (len(original) + (kind == 'size')))
                    try:
                        self.assertNotEqual(preserved(paths, base=self.base, expected_absent=absent), baseline)
                        with self.assertRaisesRegex(AssertionError, 'Protected inputs changed'):
                            self.check()
                    finally:
                        path.chmod(mode)
                        path.write_bytes(original)
        wider.unlink()
        with self.assertRaises(FileNotFoundError): self.check()

    def test_mutation_or_replacement_during_hash_is_rejected(self):
        path = self.root / 'racing'
        real_digest = hashlib.file_digest
        for action in ['modify', 'replace', 'unlink']:
            with self.subTest(action=action):
                path.write_bytes(b'synthetic')
                def changed(stream, algorithm):
                    result = real_digest(stream, algorithm)
                    if action == 'modify': path.write_bytes(b'modified!')
                    else:
                        path.unlink()
                        if action == 'replace': path.write_bytes(b'synthetic')
                    return result
                # Freeze stat metadata so same-size writes cannot pass merely
                # because the test machine happens to have fine timestamps.
                with patch('sign_native_candidate.os.fstat', return_value=path.stat()), \
                        patch('sign_native_candidate.hashlib.file_digest', side_effect=changed):
                    with self.assertRaises((AssertionError, OSError)):
                        preserved({path})
                path.unlink(missing_ok=True)

    def test_malformed_incomplete_and_conflicting_prior_baselines_are_rejected(self):
        good = preserved(self.paths)
        name = str(next(iter(self.mandatory)))
        malformed = [[], {}, {str(self.base / 'pickteams-release.apk'): {'state': 'missing'}},
                     dict(good, **{'relative': good[name]}),
                     dict(good, **{str(self.base / 'gradle/../extra'): good[name]})]
        for record in [None, [], {'state': 'absent'}, {'state': 'missing', 'bytes': 0},
                       dict(good[name], sha256='bad'), dict(good[name], bytes=True),
                       dict(good[name], bytes=-1), dict(good[name], mode='600'),
                       dict(good[name], mode='0o1000'), dict(good[name], extra='bad'),
                       dict(good[name], sha256='0' * 64)]:
            malformed.append(dict(good, **{name: record}))
        for record in malformed:
            with self.subTest(record=record):
                self.before.write_text(json.dumps(record))
                original = self.before.read_bytes()
                with self.assertRaises((AssertionError, OSError)):
                    self.check()
                self.assertEqual(self.before.read_bytes(), original)
        for text in ['{', '{"duplicate":1,"duplicate":2}', '{"x":{"state":"missing","state":"missing"}}']:
            self.before.write_text(text)
            with self.assertRaises((AssertionError, ValueError)):
                self.check()

    def test_preexisting_baseline_nodes_and_permission_fail_closed(self):
        for kind in ['directory', 'fifo', 'link', 'dangling-link']:
            with self.subTest(kind=kind):
                if kind == 'directory': self.before.mkdir()
                elif kind == 'fifo': os.mkfifo(self.before)
                else: self.before.symlink_to(self.root / ('signer.py' if kind == 'link' else 'missing'))
                try:
                    with self.assertRaises((AssertionError, OSError)): self.check()
                finally:
                    if kind == 'directory': self.before.rmdir()
                    else: self.before.unlink()
        self.check()
        real_open = os.open
        def denied(name, *args, **kwargs):
            if name == self.before.name: raise PermissionError('synthetic denial')
            return real_open(name, *args, **kwargs)
        with patch('sign_native_candidate.os.open', side_effect=denied):
            with self.assertRaises(PermissionError): self.check()


class ProvenanceTest(unittest.TestCase):
    """Signing must trust only a verified successful run; gh api is mocked."""
    repo = 'Netherman2440/pickteams'
    source_sha = 'a' * 40
    run_id = '43210000001'

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.zip = Path(directory.name) / 'artifact.zip'
        self.zip.write_bytes(b'synthetic artifact bytes')
        self.metadata = {'source_sha': self.source_sha, 'run_id': self.run_id, 'run_attempt': '1'}

    def responses(self, run=None, artifact=None, record=None):
        complete = {'status': 'completed', 'conclusion': 'success', 'head_sha': self.source_sha,
                    'run_attempt': 1, 'path': WORKFLOW_PATH,
                    'head_repository': {'full_name': self.repo}}
        listed = {'id': 999, 'name': ARTIFACT_PREFIX + self.source_sha,
                  'digest': 'sha256:' + file_digest(self.zip), 'expired': False}
        by_id = {'name': listed['name'], 'digest': listed['digest'], 'workflow_run': {'id': int(self.run_id)}}
        complete.update(run or {})
        listed.update(artifact or {})
        by_id.update(record or {})
        return {
            f'repos/{self.repo}/actions/runs/{self.run_id}': complete,
            f'repos/{self.repo}/actions/runs/{self.run_id}/artifacts': {'total_count': 1, 'artifacts': [listed]},
            f'repos/{self.repo}/actions/artifacts/{listed["id"]}': by_id,
        }

    def verify(self, responses):
        fetch = lambda endpoint: responses[endpoint]
        return verify_remote_provenance(self.repo, self.source_sha, self.zip, self.metadata, fetch)

    def test_successful_binding_is_accepted(self):
        result = self.verify(self.responses())
        self.assertEqual(result['artifact']['id'], 999)
        self.assertEqual(result['run']['head_sha'], self.source_sha)

    def test_failed_run_is_rejected(self):
        with self.assertRaises(AssertionError):
            self.verify(self.responses(run={'conclusion': 'failure'}))

    def test_incomplete_run_is_rejected(self):
        with self.assertRaises(AssertionError):
            self.verify(self.responses(run={'status': 'in_progress'}))

    def test_wrong_head_is_rejected(self):
        with self.assertRaises(AssertionError):
            self.verify(self.responses(run={'head_sha': 'c' * 40}))

    def test_wrong_attempt_is_rejected(self):
        with self.assertRaises(AssertionError):
            self.verify(self.responses(run={'run_attempt': 2}))

    def test_wrong_workflow_is_rejected(self):
        with self.assertRaises(AssertionError):
            self.verify(self.responses(run={'path': '.github/workflows/main.yml'}))

    def test_foreign_repository_is_rejected(self):
        with self.assertRaises(AssertionError):
            self.verify(self.responses(run={'head_repository': {'full_name': 'someone/else'}}))

    def test_metadata_source_mismatch_is_rejected(self):
        metadata = dict(self.metadata, source_sha='c' * 40)
        with self.assertRaises(AssertionError):
            verify_remote_provenance(self.repo, self.source_sha, self.zip, metadata,
                                     lambda endpoint: self.responses()[endpoint])

    def test_artifact_name_mismatch_is_rejected(self):
        with self.assertRaises(AssertionError):
            self.verify(self.responses(artifact={'name': ARTIFACT_PREFIX + 'c' * 40}))

    def test_artifact_digest_mismatch_is_rejected(self):
        with self.assertRaises(AssertionError):
            self.verify(self.responses(artifact={'digest': 'sha256:' + 'd' * 64}))

    def test_expired_artifact_is_rejected(self):
        with self.assertRaises(AssertionError):
            self.verify(self.responses(artifact={'expired': True}))

    def test_duplicate_artifacts_are_rejected(self):
        responses = self.responses()
        listing = f'repos/{self.repo}/actions/runs/{self.run_id}/artifacts'
        first = responses[listing]['artifacts'][0]
        responses[listing] = {'total_count': 2, 'artifacts': [first, dict(first, id=998)]}
        with self.assertRaises(AssertionError):
            self.verify(responses)

    def test_record_digest_mismatch_is_rejected(self):
        with self.assertRaises(AssertionError):
            self.verify(self.responses(record={'digest': 'sha256:' + 'e' * 64}))

    def test_record_from_other_run_is_rejected(self):
        with self.assertRaises(AssertionError):
            self.verify(self.responses(record={'workflow_run': {'id': 42}}))


class TrackedInputsTest(unittest.TestCase):
    def make_repo(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        (root / 'app').mkdir()
        (root / 'app' / 'main.dart').write_text('void main() {}')
        (root / 'app' / 'tool').mkdir()
        (root / 'app' / 'tool' / 'run.dart').write_text('void tool() {}')
        subprocess.run(['git', 'init', '-q', str(root)], check=True)
        subprocess.run(['git', '-C', str(root), 'add', '.'], check=True)
        subprocess.run(['git', '-C', str(root), '-c', 'user.email=synthetic@invalid',
                        '-c', 'user.name=synthetic', 'commit', '-qm', 'synthetic'], check=True)
        return root

    def test_map_is_derived_authoritatively_from_git(self):
        root = self.make_repo()
        tracked = tracked_inputs(root)
        self.assertEqual(set(tracked), {'app/main.dart', 'app/tool/run.dart'})
        self.assertEqual(tracked['app/main.dart'], file_digest(root / 'app/main.dart'))
        verify_tracked_inputs(dict(tracked), tracked)

    def test_empty_map_is_rejected(self):
        root = self.make_repo()
        with self.assertRaises(AssertionError):
            verify_tracked_inputs({}, tracked_inputs(root))

    def test_partial_map_is_rejected(self):
        root = self.make_repo()
        tracked = tracked_inputs(root)
        partial = dict(list(tracked.items())[:-1])
        with self.assertRaises(AssertionError):
            verify_tracked_inputs(partial, tracked)

    def test_extra_entry_is_rejected(self):
        root = self.make_repo()
        tracked = tracked_inputs(root)
        with self.assertRaises(AssertionError):
            verify_tracked_inputs({**tracked, 'app/extra.dart': 'f' * 64}, tracked)

    def test_absolute_path_is_rejected(self):
        root = self.make_repo()
        outside = str(root / 'app' / 'main.dart')
        with self.assertRaises(AssertionError):
            verify_tracked_inputs({outside: 'f' * 64}, tracked_inputs(root))

    def test_parent_relative_path_is_rejected(self):
        root = self.make_repo()
        with self.assertRaises(AssertionError):
            verify_tracked_inputs({'../outside.txt': 'f' * 64}, tracked_inputs(root))

    def test_paths_outside_app_tree_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'app').mkdir()
            for name in ('outside.txt', '/etc/passwd', 'app/../../secret', ''):
                with self.subTest(name=name), self.assertRaises(AssertionError):
                    validate_input_path(root, name)

    def test_symlink_escape_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'app').mkdir()
            (root / 'secret.txt').write_text('outside')
            (root / 'app' / 'main.dart').write_text('void main() {}')
            (root / 'app' / 'link.dart').symlink_to(root / 'secret.txt')
            with self.assertRaises(AssertionError):
                validate_input_path(root, 'app/link.dart')

    def test_changed_input_is_detected(self):
        root = self.make_repo()
        tracked = tracked_inputs(root)
        (root / 'app' / 'main.dart').write_text('void main() { changed }')
        with self.assertRaises(AssertionError):
            verify_tracked_inputs(tracked, tracked_inputs(root))


class EvidencePrivacyTest(unittest.TestCase):
    """Evidence is scanned by content; only the bound artifact input is exempt."""
    config = {'SUPABASE_URL': 'https://synthetic.invalid', 'SUPABASE_ANON_KEY': 'synthetic-client-value'}

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.evidence = Path(directory.name)

    def test_clean_evidence_passes(self):
        (self.evidence / 'commands.jsonl').write_text('{}\n')
        (self.evidence / 'signature.stdout').write_bytes(b'Verified using v2 scheme')
        manifest = evidence_privacy(self.evidence, self.config)
        self.assertEqual([entry['verified_input'] for entry in manifest], [False, False])

    def test_client_value_in_evidence_is_rejected(self):
        (self.evidence / 'commands.stdout').write_text(self.config['SUPABASE_ANON_KEY'])
        with self.assertRaisesRegex(AssertionError, 'Client value in evidence file'):
            evidence_privacy(self.evidence, self.config)

    def test_unverified_zip_is_scanned_not_excluded_by_extension(self):
        # The df2cb7c gap: a .zip in evidence that is not the bound artifact
        # input must be scanned and rejected, never exempt by suffix.
        with zipfile.ZipFile(self.evidence / 'stray-capture.zip', 'w') as archive:
            archive.writestr('capture.txt', self.config['SUPABASE_ANON_KEY'])
        with self.assertRaisesRegex(AssertionError, 'Client value in evidence file'):
            evidence_privacy(self.evidence, self.config)

    def test_bound_artifact_zip_is_the_only_exempt_input(self):
        artifact = self.evidence / 'bound-artifact.zip'
        with zipfile.ZipFile(artifact, 'w') as archive:
            archive.writestr('candidate.apk', self.config['SUPABASE_ANON_KEY'])
        manifest = evidence_privacy(self.evidence, self.config, verified_inputs=(artifact,))
        self.assertEqual(manifest, [{'file': 'bound-artifact.zip', 'verified_input': True}])
        # A second copy of the same bytes is not the bound input and is rejected.
        shutil.copyfile(artifact, self.evidence / 'copy.zip')
        with self.assertRaisesRegex(AssertionError, 'Client value in evidence file'):
            evidence_privacy(self.evidence, self.config, verified_inputs=(artifact,))

    def test_bound_artifact_outside_evidence_exempts_nothing(self):
        outside = self.evidence.parent / 'elsewhere.zip'
        with zipfile.ZipFile(outside, 'w') as archive:
            archive.writestr('candidate.apk', self.config['SUPABASE_ANON_KEY'])
        with zipfile.ZipFile(self.evidence / 'evidence.zip', 'w') as archive:
            archive.writestr('note.txt', self.config['SUPABASE_ANON_KEY'])
        with self.assertRaisesRegex(AssertionError, 'Client value in evidence file'):
            evidence_privacy(self.evidence, self.config, verified_inputs=(outside,))

    def test_empty_evidence_is_rejected(self):
        with self.assertRaisesRegex(AssertionError, 'No evidence files'):
            evidence_privacy(self.evidence, self.config)


class SigningConfigTest(unittest.TestCase):
    """Production signing fails closed; password values never load into Python."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.keystore = Path(directory.name) / 'pickteams-app-signing.jks'
        self.keystore.write_bytes(b'synthetic keystore bytes')
        self.keystore.chmod(0o600)
        (self.base / 'signing-certificate.der').write_bytes(b'synthetic production certificate')
        (self.base / 'signing-certificate.der').chmod(0o600)
        self.write_config('keystore = ' + str(self.keystore) + '\nalias = pickteams\n')
        environment = {'PICKTEAMS_SIGNING_STORE_PASSWORD': 'synthetic-store-pass',
                       'PICKTEAMS_SIGNING_KEY_PASSWORD': 'synthetic-key-pass'}
        for name in environment:
            os.environ[name] = environment[name]
            self.addCleanup(os.environ.pop, name, None)

    def write_config(self, text):
        path = self.base / 'signing.properties'
        path.write_text(text)
        path.chmod(0o600)

    def test_valid_config_is_loaded_without_password_values(self):
        config = signing_config(self.base)
        self.assertEqual(config['keystore'], self.keystore)
        self.assertEqual(config['alias'], 'pickteams')
        self.assertEqual(config['store_password_env'], 'PICKTEAMS_SIGNING_STORE_PASSWORD')
        self.assertEqual(config['key_password_env'], 'PICKTEAMS_SIGNING_KEY_PASSWORD')
        self.assertEqual(config['certificate_sha256'], audit_file_digest(self.base / 'signing-certificate.der'))
        serialized = str(config)
        self.assertNotIn('synthetic-store-pass', serialized)
        self.assertNotIn('synthetic-key-pass', serialized)

    def test_missing_config_fails_closed(self):
        (self.base / 'signing.properties').unlink()
        with self.assertRaisesRegex(AssertionError, 'Missing protected signing config'):
            signing_config(self.base)

    def test_missing_keystore_fails_closed(self):
        self.keystore.unlink()
        with self.assertRaisesRegex(AssertionError, 'Missing signing keystore'):
            signing_config(self.base)

    def test_relative_keystore_fails_closed(self):
        self.write_config('keystore = pickteams.jks\nalias = pickteams\n')
        with self.assertRaisesRegex(AssertionError, 'absolute'):
            signing_config(self.base)

    def test_missing_alias_fails_closed(self):
        self.write_config('keystore = ' + str(self.keystore) + '\n')
        with self.assertRaisesRegex(AssertionError, 'requires alias'):
            signing_config(self.base)

    def test_unexpected_key_fails_closed(self):
        self.write_config('keystore = ' + str(self.keystore) + '\nalias = pickteams\nstore_password = synthetic\n')
        with self.assertRaisesRegex(AssertionError, 'Unexpected signing.properties keys'):
            signing_config(self.base)

    def test_malformed_line_fails_closed(self):
        self.write_config('keystore ' + str(self.keystore) + '\nalias = pickteams\n')
        with self.assertRaisesRegex(AssertionError, 'Malformed'):
            signing_config(self.base)

    def test_duplicate_key_fails_closed(self):
        self.write_config('keystore = ' + str(self.keystore) + '\nkeystore = ' + str(self.keystore) + '\nalias = pickteams\n')
        with self.assertRaisesRegex(AssertionError, 'Duplicate'):
            signing_config(self.base)

    def test_missing_store_password_env_fails_closed(self):
        os.environ.pop('PICKTEAMS_SIGNING_STORE_PASSWORD')
        with self.assertRaisesRegex(AssertionError, 'PICKTEAMS_SIGNING_STORE_PASSWORD'):
            signing_config(self.base)

    def test_missing_key_password_env_fails_closed(self):
        os.environ.pop('PICKTEAMS_SIGNING_KEY_PASSWORD')
        with self.assertRaisesRegex(AssertionError, 'PICKTEAMS_SIGNING_KEY_PASSWORD'):
            signing_config(self.base)

    def test_group_readable_keystore_fails_closed(self):
        self.keystore.chmod(0o640)
        with self.assertRaisesRegex(AssertionError, 'not be group/world accessible'):
            signing_config(self.base)

    def test_group_readable_config_fails_closed(self):
        (self.base / 'signing.properties').chmod(0o644)
        with self.assertRaisesRegex(AssertionError, 'not be group/world accessible'):
            signing_config(self.base)

    def test_missing_certificate_fails_closed(self):
        (self.base / 'signing-certificate.der').unlink()
        with self.assertRaisesRegex(AssertionError, 'Missing protected signing certificate'):
            signing_config(self.base)

    def test_legacy_debug_certificate_fails_closed(self):
        certificate = self.base / 'signing-certificate.der'
        certificate.write_bytes(b'synthetic production certificate')
        with patch('audit_native_candidate.LEGACY_DEBUG_CERTIFICATE', audit_file_digest(certificate)):
            with self.assertRaisesRegex(AssertionError, 'legacy debug certificate'):
                signing_config(self.base)


class AtomicCandidateTest(unittest.TestCase):
    def test_failure_leaves_no_artifact(self):
        with tempfile.TemporaryDirectory() as directory:
            final = Path(directory) / 'pickteams-release.apk'
            with self.assertRaises(RuntimeError):
                with atomic_candidate(final) as temp:
                    temp.write_bytes(b'signed but unaudited')
                    raise RuntimeError('offline audit failed')
            self.assertFalse(final.exists())
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_idsig_sidecar_is_cleaned_at_its_real_path(self):
        # apksigner v4 writes <output>.apk.idsig; the temp output keeps the .apk
        # suffix, so the sidecar is .pickteams-release-<pid>.apk.idsig. Both the
        # success and the failure path must remove exactly that file.
        for fail in (False, True):
            with tempfile.TemporaryDirectory() as directory, self.subTest(fail=fail):
                final = Path(directory) / 'pickteams-release.apk'
                try:
                    with atomic_candidate(final) as temp:
                        Path(str(temp) + '.idsig').write_bytes(b'v4 signature block')
                        temp.write_bytes(b'signed')
                        if fail:
                            raise RuntimeError('offline audit failed')
                except RuntimeError:
                    pass
                if fail:
                    self.assertFalse(final.exists())
                    self.assertEqual(list(Path(directory).iterdir()), [])
                else:
                    self.assertEqual(final.read_bytes(), b'signed')
                    self.assertEqual(list(Path(directory).iterdir()), [final])

    def test_promotion_happens_only_after_checks(self):
        with tempfile.TemporaryDirectory() as directory:
            final = Path(directory) / 'pickteams-release.apk'
            with atomic_candidate(final) as temp:
                temp.write_bytes(b'signed')
            self.assertTrue(final.is_file())
            self.assertEqual(final.read_bytes(), b'signed')
            self.assertEqual(list(Path(directory).iterdir()), [final])


if __name__ == '__main__':
    unittest.main()
