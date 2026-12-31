"""Offline regression tests for the production web build contract."""
import base64
from contextlib import redirect_stdout
from io import BytesIO, StringIO
import json
from pathlib import Path
import tempfile
import subprocess
import os
import unittest
from unittest.mock import patch

import build_native_candidate as native
import release_contract as contract
from release_contract import ANALYSIS_MIGRATION, VERSION, VERSION_CODE, verify_source

RELEASE_VERSION = f'{VERSION}+{VERSION_CODE}'
import build_web_release as release


def jwt(role):
    payload = base64.urlsafe_b64encode(json.dumps({"role": role}).encode()).decode().rstrip("=")
    return "test." + payload + ".signature"


def config():
    return {"SUPABASE_URL": "https://client.invalid", "SUPABASE_ANON_KEY": jwt("anon"),
            "VERCEL_GIT_COMMIT_SHA": "a" * 40, "PATH": "/usr/bin:/bin"}


class WebReleaseTest(unittest.TestCase):
    def setUp(self):
        # Build orchestration only. WebSourceBoundaryTest exercises real Git admission.
        source = patch.object(release, 'verify_web_source', return_value='a' * 40)
        self.source = source.start()
        self.addCleanup(source.stop)

    def test_public_client_keys_are_accepted(self):
        for key in (jwt("anon"), "sb_publishable_fixture"):
            with self.subTest(key_type=key.split(".")[0]):
                env = dict(config(), SUPABASE_ANON_KEY=key)
                self.assertEqual(release.client_config(env)["SUPABASE_ANON_KEY"], key)

    def test_missing_configuration_fails_before_sdk_install(self):
        with patch.dict(release.os.environ, {}, clear=True), patch.object(release, "install_flutter") as install:
            with self.assertRaisesRegex(ValueError, "SUPABASE_URL, SUPABASE_ANON_KEY"):
                release.main()
            install.assert_not_called()

    def test_private_keys_and_malformed_jwts_are_rejected_without_echo(self):
        for key in (jwt("service_role"), "sb_secret_fixture", "not-a-jwt", "test.!!!.sig", "test.bnVsbA.sig"):
            with self.subTest(key_type=key.split(".")[0]):
                with self.assertRaises(ValueError) as error:
                    release.client_config(dict(config(), SUPABASE_ANON_KEY=key))
                self.assertNotIn(key, str(error.exception))

    def test_invalid_client_urls_are_rejected_without_echo(self):
        for url in ("http://client.invalid", "https://user:password@client.invalid", "file:///tmp/config"):
            with self.subTest(scheme=url.split(":")[0]):
                with self.assertRaises(ValueError) as error:
                    release.client_config(dict(config(), SUPABASE_URL=url))
                self.assertNotIn(url, str(error.exception))

    def test_sdk_checks_both_version_and_full_revision(self):
        for version, revision, accepted in [(release.FLUTTER_VERSION, release.FLUTTER_REVISION, True),
                                             (release.FLUTTER_VERSION, "b" * 40, False),
                                             ("3.48.0", release.FLUTTER_REVISION, False)]:
            response = unittest.mock.Mock(stdout=json.dumps({"frameworkVersion": version, "frameworkRevision": revision}))
            with self.subTest(version=version, revision=revision), patch.object(release.subprocess, "run", return_value=response):
                if accepted:
                    self.assertEqual(release.verify_flutter(Path("/sdk"), {}), Path("/sdk/bin/flutter"))
                else:
                    with self.assertRaisesRegex(ValueError, "pinned"):
                        release.verify_flutter(Path("/sdk"), {})

    def test_corrupt_sdk_archive_is_rejected(self):
        metadata = {"releases": [{"hash": release.FLUTTER_REVISION, "version": release.FLUTTER_VERSION,
                                 "channel": "stable", "sha256": "0" * 64,
                                 "archive": f"stable/linux/flutter_linux_{release.FLUTTER_VERSION}-stable.tar.xz"}]}
        with tempfile.TemporaryDirectory() as home, patch.object(release.Path, "home", return_value=Path(home)), \
                patch.object(release, "urlopen", side_effect=[BytesIO(json.dumps(metadata).encode()), BytesIO(b"bad archive")]):
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                release.install_flutter({})
            self.assertFalse((Path(home) / ".cache/pickteams" / ("flutter-" + release.FLUTTER_REVISION)).exists())

    def test_build_uses_real_entrypoint_locked_dependencies_and_private_temp_config(self):
        with tempfile.TemporaryDirectory() as temporary:
            app = Path(temporary)
            (app / "pubspec.yaml").write_text(f"version: {RELEASE_VERSION}\n")
            (app / "analysis_options.yaml").write_text("include: package:flutter_lints/flutter.yaml\n")
            calls = []
            config_paths = []

            def execute(command, *, cwd, env):
                calls.append(command)
                self.assertEqual(cwd, app)
                if "get" in command:
                    analysis = app / 'analysis_options.yaml'
                    analysis.write_bytes(ANALYSIS_MIGRATION + analysis.read_bytes())
                if "build" in command:
                    self.assertEqual((app / 'analysis_options.yaml').read_text(),
                                     'include: package:flutter_lints/flutter.yaml\n')
                    option = next(arg for arg in command if str(arg).startswith("--dart-define-from-file="))
                    path = Path(str(option).split("=", 1)[1])
                    config_paths.append(path)
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                    self.assertEqual(json.loads(path.read_text()), release.client_config(env))
                    self.assertNotIn(str(app / "build/web"), str(path))
                    output = app / "build/web"
                    output.mkdir(parents=True)
                    (output / "index.html").write_text("app")
                    (output / "main.dart.js").write_text("app")

            output = StringIO()
            with patch.object(release, "run", side_effect=execute), redirect_stdout(output):
                manifest = release.build(app, config(), Path("/sdk/bin/flutter"))
            self.assertIn("--enforce-lockfile", calls[0])
            self.assertIn("--no-pub", calls[1])
            self.assertIn("--target=lib/main.dart", calls[1])
            self.assertNotIn("issue57_preview", str(calls))
            self.assertEqual(manifest["commit"], "a" * 40)
            self.assertEqual(manifest["version"], RELEASE_VERSION)
            self.assertEqual(json.loads((app / "build/web/release.json").read_text()), manifest)
            self.assertTrue(all(not path.exists() for path in config_paths))
            stages = [line for line in output.getvalue().splitlines()
                      if line.startswith('Release source check:')]
            self.assertEqual(stages, [
                'Release source check: after-sdk-before-pub-get',
                'Release source check: after-pub-get-and-checked-analysis-restore',
                'Release source check: after-compiler-and-checked-analysis-restore',
            ])
            self.assertNotIn(config()["SUPABASE_ANON_KEY"], output.getvalue())
            self.assertNotIn("client.invalid", json.dumps(manifest))

    def test_provider_control_diagnostics_label_configs_without_disclosure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            head = (release.APP.parent / 'vercel.json').read_bytes()
            app = (release.APP / 'vercel.json').read_bytes()
            (root / '.vercel').mkdir()
            settings = {'projectId': 'private-project', 'orgId': 'private-org',
                        'settings': {'rootDirectory': 'app', 'buildCommand': 'private-command'}}
            (root / '.vercel/project.json').write_text(json.dumps(settings))
            for content, classification in [
                (head, 'head-bytes'),
                (json.dumps(json.loads(head)).encode(), 'head-json'),
                (app, 'app-json'),
                (b'{"buildCommand":"private-command"}', 'different-json'),
                (b'{"buildCommand":"a","buildCommand":"b"}', 'invalid'),
                (b'not json', 'invalid'),
            ]:
                with self.subTest(classification=classification):
                    (root / 'vercel.json').write_bytes(content)
                    with patch.object(release, 'committed_web_config', side_effect=[head, app]):
                        report = release.web_control_diagnostics(root)
                    self.assertEqual(report['rootConfig']['classification'], classification)
                    self.assertEqual(report['projectMetadata']['rootDirectory'], 'app')
                    self.assertIn('buildCommand', report['projectMetadata']['settingsFields'])
                    for secret in ('private-project', 'private-org', 'private-command'):
                        self.assertNotIn(secret, json.dumps(report))

    def test_project_controls_compare_immutable_configs_without_disclosure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / '.vercel').mkdir()
            (root / 'app').mkdir()
            head = (release.APP.parent / 'vercel.json').read_bytes()
            app = (release.APP / 'vercel.json').read_bytes()
            (root / 'vercel.json').write_bytes(head)
            (root / 'app/vercel.json').write_bytes(app)
            metadata = root / '.vercel/project.json'
            for name in ('buildCommand', 'installCommand', 'outputDirectory', 'framework', 'devCommand', 'commandForIgnoringBuildStep', 'rootDirectory'):
                for value, label in [(None, 'null'), ('', 'empty'), ('PRIVATE_VALUE', 'other'),
                                     (False, 'type-invalid'), (1, 'type-invalid'), (1.0, 'type-invalid'),
                                     ([], 'type-invalid'), ({}, 'type-invalid')]:
                    with self.subTest(control=name, label=label):
                        metadata.write_text(json.dumps({'settings': {name: value, 'PRIVATE_KEY': 'PRIVATE_VALUE'}}))
                        with patch.object(release, 'committed_web_config', side_effect=[head, app]):
                            report = release.web_control_diagnostics(root)
                        self.assertEqual(report['projectMetadata']['controls'][name]['classification'], label)
                        self.assertEqual(report['projectMetadata']['unknownSettingsFieldCount'], 1)
                        if name == 'rootDirectory' and label in ('other', 'type-invalid'):
                            self.assertEqual(report['projectMetadata']['repositoryRelativeSelection'], 'unknown')
                        self.assertNotIn('PRIVATE_', json.dumps(report))
            for directory, source in [('.', 'root'), ('app', 'app')]:
                settings = {key: value for key, value in json.loads(head if source == 'root' else app).items()
                            if key in ('buildCommand', 'installCommand', 'outputDirectory', 'framework')}
                settings['rootDirectory'] = directory
                metadata.write_text(json.dumps({'settings': settings}))
                with patch.object(release, 'committed_web_config', side_effect=[head, app]):
                    report = release.web_control_diagnostics(root)['projectMetadata']
                self.assertEqual(report['controls']['buildCommand']['classification'], 'equal-to-' + source)
                self.assertEqual(report['controls']['rootDirectory']['classification'], 'equal-to-' + source)
                self.assertEqual(report['selectedConfig']['completeConfigComparison'], 'equal-to-' + source)
                for key in ('buildCommand', 'installCommand', 'outputDirectory', 'framework'):
                    self.assertTrue(report['controls'][key]['equalsRoot' if source == 'root' else 'equalsApp'])
                    self.assertTrue(report['effectiveControls'][key]['equalsRoot' if source == 'root' else 'equalsApp'])
                self.assertEqual(report['controls']['devCommand']['classification'], 'absent')
            # Explicit null/empty controls also report whether they match source.
            self.assertTrue(report['controls']['framework']['equalsRoot'])
            self.assertTrue(report['controls']['installCommand']['equalsApp'])

    def test_effective_config_labels_catch_malicious_controls_and_keep_original_assertion(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / '.vercel').mkdir()
            (root / 'app').mkdir()
            head = (release.APP.parent / 'vercel.json').read_bytes()
            app = (release.APP / 'vercel.json').read_bytes()
            (root / 'vercel.json').write_bytes(head)
            metadata = {'settings': {'rootDirectory': 'app', 'buildCommand': 'PRIVATE_COMMAND',
                                     'outputDirectory': 'PRIVATE_OUTPUT'}}
            (root / '.vercel/project.json').write_text(json.dumps(metadata))
            original_error = AssertionError('Original source rejection')
            self.source.side_effect = original_error
            for mutation in ({}, {'buildCommand': 'PRIVATE_COMMAND'}, {'outputDirectory': 'PRIVATE_OUTPUT'},
                             {'headers': []}, {'rewrites': [{'source': '/PRIVATE_PATH', 'destination': 'PRIVATE_DEST'}]},
                             {'PRIVATE_KEY': 'PRIVATE_VALUE'}):
                config_data = dict(json.loads(app), **mutation)
                (root / 'app/vercel.json').write_text(json.dumps(config_data))
                output = StringIO()
                with patch.object(release, 'committed_web_config', side_effect=[head, app]), redirect_stdout(output):
                    with self.assertRaises(AssertionError) as error:
                        release.verify_source_stage(root, 'before-sdk')
                self.assertIs(error.exception, original_error)
                report = json.loads(output.getvalue().split('Web control diagnostics: ')[1])['projectMetadata']
                self.assertEqual(report['controls']['buildCommand']['classification'], 'other')
                self.assertEqual(report['selectedConfig']['completeConfigComparison'], 'different-json' if mutation else 'equal-to-app')
                self.assertNotIn('PRIVATE_', output.getvalue())
            # Missing local controls fall back to project settings, never to a guessed baseline.
            (root / 'app/vercel.json').write_text('{}')
            with patch.object(release, 'committed_web_config', side_effect=[head, app]):
                report = release.web_control_diagnostics(root)['projectMetadata']
            self.assertEqual(report['effectiveControls']['buildCommand']['classification'], 'other')

    def test_identifier_comparisons_are_only_presence_and_equality_booleans(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / '.vercel').mkdir()
            identifiers = {'projectId': 'PRIVATE_PROJECT', 'orgId': 'PRIVATE_ORG', 'projectName': 'PRIVATE_NAME'}
            names = {'projectId': 'VERCEL_PROJECT_ID', 'orgId': 'VERCEL_ORG_ID', 'projectName': 'VERCEL_PROJECT_NAME'}
            path = root / '.vercel/project.json'
            for mode in ('equal', 'different', 'unavailable', 'invalid', 'absent'):
                data = {} if mode == 'absent' else {key: [] if mode == 'invalid' else value for key, value in identifiers.items()}
                path.write_text(json.dumps(data))
                env = {} if mode == 'unavailable' else {names[key]: value if mode == 'equal' else 'PRIVATE_OTHER' for key, value in identifiers.items()}
                with patch.dict(release.os.environ, env, clear=True):
                    report = release.web_control_diagnostics(root)['projectMetadata']
                for key in identifiers:
                    self.assertEqual(report['identifiers'][key]['present'], mode != 'absent')
                    self.assertEqual(report['identifiers'][key]['environmentPresent'], mode != 'unavailable')
                    self.assertEqual(report['identifiers'][key]['equalsEnvironment'], mode == 'equal')
                    self.assertTrue(all(isinstance(value, bool) for value in report['identifiers'][key].values()))
                encoded = json.dumps(report)
                self.assertNotIn('PRIVATE_', encoded)
                for value in identifiers.values():
                    self.assertNotIn(release.hashlib.sha256(value.encode()).hexdigest(), encoded)

    def test_diagnostics_do_not_follow_links_or_read_unbounded_controls(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / 'private'
            target.mkdir()
            (target / 'project.json').write_text('{"secret":"private-value"}')
            (root / '.vercel').symlink_to(target, target_is_directory=True)
            (root / 'vercel.json').symlink_to(target / 'project.json')
            with patch.object(release, 'committed_web_config', return_value=b'{}'):
                report = release.web_control_diagnostics(root)
            self.assertEqual(report['rootConfig']['classification'], 'unsafe-or-missing')
            self.assertEqual(report['projectMetadata']['classification'], 'unsafe-or-missing')
            (root / 'vercel.json').unlink()
            (root / 'vercel.json').write_bytes(b' ' * (65536 + 1))
            with patch.object(release, 'committed_web_config', return_value=b'{}'):
                self.assertEqual(release.web_control_diagnostics(root)['rootConfig']['classification'], 'unsafe-or-missing')
            # Selected app config is subject to the same no-follow boundary.
            (root / '.vercel').unlink()
            (root / '.vercel').mkdir()
            (root / '.vercel/project.json').write_text('{"settings":{"rootDirectory":"app"}}')
            (root / 'app').symlink_to(target, target_is_directory=True)
            with patch.object(release, 'committed_web_config', return_value=b'{}'):
                self.assertEqual(release.web_control_diagnostics(root)['projectMetadata']['selectedConfig']['classification'], 'unsafe-or-missing')
            # Failed immutable comparisons and malformed metadata must not mask
            # the original rejection, including a partial Git-read failure.
            error = AssertionError('Original rejection')
            self.source.side_effect = error
            for metadata in ('{"settings":{}}', '{"settings":{},"settings":{}}', 'null'):
                (root / '.vercel/project.json').write_text(metadata)
                with patch.object(release, 'committed_web_config', side_effect=[b'{}', ValueError('PRIVATE_FAILURE')]), redirect_stdout(StringIO()) as output:
                    with self.assertRaises(AssertionError) as caught:
                        release.verify_source_stage(root, 'before-sdk')
                self.assertIs(caught.exception, error)
                self.assertNotIn('PRIVATE_', output.getvalue())

    def test_dirty_source_is_rejected_before_sdk_with_named_gate_and_diagnostics(self):
        output = StringIO()
        self.source.side_effect = AssertionError('Source mutation (status paths only): fixture')
        with patch.dict(release.os.environ, config(), clear=True), \
                patch.object(release, 'install_flutter') as install, redirect_stdout(output):
            with self.assertRaisesRegex(AssertionError, 'Source mutation'):
                release.main()
            install.assert_not_called()
        self.assertTrue(output.getvalue().startswith('Release source check: before-sdk\n'))
        self.assertIn('Web control diagnostics:', output.getvalue())

    def test_failed_build_cleans_up_temp_configuration(self):
        with tempfile.TemporaryDirectory() as temporary:
            app = Path(temporary)
            (app / "pubspec.yaml").write_text(f"version: {RELEASE_VERSION}\n")
            (app / "analysis_options.yaml").write_text("include: package:flutter_lints/flutter.yaml\n")
            paths = []

            def execute(command, **kwargs):
                if "build" in command:
                    paths.append(Path(next(arg for arg in command if str(arg).startswith("--dart-define-from-file=")).split("=", 1)[1]))
                    raise RuntimeError("compiler failed")

            with patch.object(release, "run", side_effect=execute), self.assertRaisesRegex(RuntimeError, "compiler failed"):
                release.build(app, config(), Path("/sdk/bin/flutter"))
            self.assertTrue(paths)
            self.assertTrue(all(not path.exists() for path in paths))
            self.assertFalse((app / "build/web/release.json").exists())

    def test_invalid_source_pin_is_rejected_before_build(self):
        with tempfile.TemporaryDirectory() as temporary, patch.object(release, "run") as execute:
            app = Path(temporary)
            (app / "pubspec.yaml").write_text(f"version: {RELEASE_VERSION}\n")
            with self.assertRaisesRegex(ValueError, "full Git commit"):
                release.build(app, dict(config(), VERCEL_GIT_COMMIT_SHA="main"), Path("/sdk/bin/flutter"))
            execute.assert_not_called()

    def test_wrong_checkout_is_rejected_before_pub_get(self):
        with tempfile.TemporaryDirectory() as temporary, patch.object(release, 'run') as execute:
            app = Path(temporary)
            (app / 'pubspec.yaml').write_text(f'version: {RELEASE_VERSION}\n')
            self.source.return_value = 'b' * 40
            with self.assertRaisesRegex(ValueError, 'differs from checked out'):
                release.build(app, config(), Path('/sdk/bin/flutter'))
            execute.assert_not_called()

    def test_vercel_configs_support_repository_and_app_project_roots(self):
        for root in (release.APP.parent, release.APP):
            data = json.loads((root / "vercel.json").read_text())
            self.assertTrue((root / data["buildCommand"].split()[1]).is_file())
            self.assertEqual((root / data["outputDirectory"]).resolve(), release.APP / "build/web")
            self.assertEqual(data["installCommand"], "")
            self.assertIsNone(data["framework"])
            self.assertIn({"source": "/release.json", "headers": [{"key": "Cache-Control", "value": "no-store"}]}, data["headers"])


class WebSourceBoundaryTest(unittest.TestCase):
    """Real-source clones with SYNTHETIC history/CLI data, not hosted evidence.

    CI's tool-test checkout is shallow. Build a local accepted ancestor from the
    real tracked tree, not a network fetch or a mock Git/status/config response.
    Actual pinned-source admission is also required on the candidate itself.
    """
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / 'source'
        subprocess.run(['git', 'clone', '-q', '--depth=1',
                        release.APP.parent.as_uri(), str(self.root)], check=True)
        self.assertEqual(self.git('rev-parse', '--is-shallow-repository'), b'true\n')
        self.git('remote', 'set-url', 'origin', 'https://github.com/Netherman2440/pickteams')
        pubspec = self.git('show', 'HEAD:app/pubspec.yaml')
        ignore = self.git('show', 'HEAD:app/.gitignore')
        self.git('checkout', '-q', '--orphan', 'synthetic-accepted')
        self.put('app/pubspec.yaml', pubspec.replace(RELEASE_VERSION.encode(), b'1.0.5+2026111501'))
        self.assertTrue(ignore.endswith(contract.WEB_OUTPUT_IGNORE))
        self.put('app/.gitignore', ignore[:-len(contract.WEB_OUTPUT_IGNORE)])
        self.fixture_commit()
        accepted = self.git('rev-parse', 'HEAD').decode().strip()
        for module in (contract, release):
            pin = patch.object(module, 'ACCEPTED_SOURCE', accepted)
            pin.start()
            self.addCleanup(pin.stop)
        self.put('app/pubspec.yaml', pubspec)
        self.put('app/.gitignore', ignore)
        self.fixture_commit()
        self.head = self.git('rev-parse', 'HEAD').decode().strip()
        self.app = json.loads(self.git('show', 'HEAD:app/vercel.json'))
        self.env = {'VERCEL': '1', 'VERCEL_ENV': 'preview', 'VERCEL_GIT_COMMIT_SHA': self.head,
                    'VERCEL_PROJECT_ID': 'prj_SYNTHETIC', 'VERCEL_ORG_ID': 'team_SYNTHETIC',
                    'VERCEL_PROJECT_NAME': 'synthetic-project'}
        self.metadata = {'projectId': self.env['VERCEL_PROJECT_ID'], 'orgId': self.env['VERCEL_ORG_ID'],
                         'settings': {'createdAt': 1700000000000, 'framework': None, 'devCommand': None,
                                      'installCommand': '', 'buildCommand': self.app['buildCommand'],
                                      'outputDirectory': self.app['outputDirectory'],
                                      'rootDirectory': 'app', 'nodeVersion': '24.x'}}

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.root, stderr=subprocess.PIPE)

    def put(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())

    def materialize(self):
        self.put('vercel.json', json.dumps(self.app))
        self.put('.vercel/project.json', json.dumps(self.metadata))

    def check(self, env=None):
        return release.verify_web_source(self.root, self.env if env is None else env)

    def reject(self, env=None):
        with self.assertRaises((AssertionError, OSError, ValueError, subprocess.CalledProcessError)) as error:
            self.check(env)
        self.assertNotIn('SYNTHETIC_SECRET', str(error.exception))

    def reset_fixture(self):
        # This reset/clean is confined to a disposable test-owned clone.
        self.git('reset', '--hard', self.head)
        self.git('clean', '-fdxq')

    def fixture_commit(self):
        self.git('add', '.')
        self.git('-c', 'user.name=Synthetic', '-c', 'user.email=test@invalid', 'commit', '-qm', 'fixture')

    def commit(self):
        self.fixture_commit()
        self.env['VERCEL_GIT_COMMIT_SHA'] = self.git('rev-parse', 'HEAD').decode().strip()

    def test_observed_projection_passes_all_web_stages_but_not_generic_or_native(self):
        self.materialize()
        with patch.dict(os.environ, self.env, clear=True):
            report = release.web_control_diagnostics(self.root)
            self.assertEqual(report['rootConfig']['classification'], 'app-json')
            project = report['projectMetadata']
            self.assertEqual(project['settingsFields'], list(self.metadata['settings']))
            self.assertEqual(project['selectedConfig']['completeConfigComparison'], 'different-json')
            self.assertFalse(project['controls']['devCommand']['equalsApp'])
            self.assertFalse(project['identifiers']['projectName']['present'])
            for stage in ('before-sdk', 'after-sdk-before-pub-get',
                          'after-pub-get-and-checked-analysis-restore',
                          'after-compiler-and-checked-analysis-restore'):
                with redirect_stdout(StringIO()):
                    self.assertEqual(release.verify_source_stage(self.root, stage), self.head)
        with self.assertRaisesRegex(AssertionError, 'Source mutation'):
            verify_source(self.root)
        # The native builder imports this exact strict entry point.
        self.assertIs(native.verify_source, verify_source)
        with self.assertRaisesRegex(AssertionError, 'Source mutation'):
            native.verify_source(self.root)
        self.assertEqual(self.git('status', '--porcelain').decode(),
                         ' M vercel.json\n?? .vercel/\n')

    def hosted_without_origin(self):
        self.git('remote', 'remove', 'origin')
        self.env.update(VERCEL_GIT_PROVIDER='github',
                        VERCEL_GIT_REPO_OWNER='Netherman2440',
                        VERCEL_GIT_REPO_SLUG='pickteams')

    def preview_branch(self):
        self.put('app/lib/main.dart', 'pending UI change')
        self.put('app/test/preview_test.dart', 'pending regression test')
        self.put('docs/review/preview/example.gif', b'GIF89a')
        self.put('docs/review/preview/README.md', 'synthetic review evidence')
        self.commit()
        self.head = self.env['VERCEL_GIT_COMMIT_SHA']
        self.hosted_without_origin()
        self.materialize()
        return dict(config(), **self.env, VERCEL_GIT_COMMIT_REF='feature/example')

    def test_hosted_ui_preview_builds_checked_branch_without_release_authority(self):
        env = self.preview_branch()
        output = self.root / 'app/build/web'

        def compile_app(command, *, cwd, env):
            if 'build' in command:
                self.assertIn('--target=lib/main.dart', command)
                self.put('app/build/web/index.html', '<html>preview</html>')
                self.put('app/build/web/main.dart.js', 'synthetic compiled public client')

        with patch.dict(os.environ, env, clear=True), patch.object(release, 'APP', self.root / 'app'), \
                patch.object(release, 'install_flutter', return_value=Path('/sdk/bin/flutter')), \
                patch.object(release, 'run', side_effect=compile_app), redirect_stdout(StringIO()):
            release.main()
            with self.assertRaisesRegex(AssertionError, 'Stale preview output'):
                release.main()
        manifest = json.loads((output / 'preview.json').read_bytes())
        self.assertEqual(manifest['commit'], env['VERCEL_GIT_COMMIT_SHA'])
        self.assertFalse(manifest['productionAccepted'])
        self.assertFalse(manifest['promotable'])
        self.assertEqual(manifest['files'], {name: release.hashlib.sha256((output / name).read_bytes()).hexdigest()
                                            for name in ('index.html', 'main.dart.js')})
        self.assertFalse((output / 'release.json').exists())
        self.assertNotIn(env['SUPABASE_ANON_KEY'], json.dumps(manifest))
        for environment in ('production', 'preview'):
            with self.assertRaisesRegex(AssertionError, 'Unapproved source differences'):
                release.verify_web_source(self.root, dict(env, VERCEL_ENV=environment))
        # The private native job receives a clean PR head, not Vercel controls.
        self.reset_fixture()
        with self.assertRaisesRegex(AssertionError, 'Unapproved source differences'):
            native.verify_source(self.root)

    def test_preview_still_checks_release_inputs_on_ui_branches(self):
        env = self.preview_branch()
        pubspec = self.git('show', 'HEAD:app/pubspec.yaml')
        for path, content, message in (
            ('app/pubspec.yaml', pubspec + b'\n# unrelated edit\n', 'Non-version pubspec change'),
            ('app/pubspec.yaml', pubspec.replace(RELEASE_VERSION.encode(), b'9.9.9+1'), 'Release version mismatch'),
            ('app/.gitignore', 'unreviewed/', 'Unapproved web output ignore change'),
            ('AGENTS.md', 'unreviewed', 'Unapproved Limen policy'),
        ):
            with self.subTest(path=path, message=message), patch.object(release, 'install_flutter') as install, \
                    redirect_stdout(StringIO()):
                self.reset_fixture()
                self.put(path, content)
                self.commit()
                with self.assertRaisesRegex(AssertionError, message):
                    release._build_vercel_preview(self.root / 'app', dict(env, **self.env))
                install.assert_not_called()

    def test_preview_context_cannot_substitute_for_production_or_unrelated_source(self):
        env = self.preview_branch()
        with patch.object(release, 'APP', self.root / 'app'), patch.object(release, 'install_flutter') as install, \
                redirect_stdout(StringIO()):
            for field, value in (('VERCEL', ''), ('VERCEL_ENV', 'production'), ('VERCEL_TARGET_ENV', 'production'),
                                 ('GITHUB_ACTIONS', 'true'), ('VERCEL_GIT_PROVIDER', 'other'),
                                 ('VERCEL_GIT_REPO_OWNER', 'other'), ('VERCEL_GIT_REPO_SLUG', 'other'),
                                 ('VERCEL_GIT_COMMIT_REF', ''), ('VERCEL_GIT_COMMIT_REF', 'main'),
                                 ('VERCEL_GIT_COMMIT_SHA', 'a' * 40)):
                with self.subTest(field=field, value=value), patch.dict(os.environ, dict(env, **{field: value}), clear=True):
                    with self.assertRaises(AssertionError):
                        release.main()
            self.put('app/lib/main.dart', 'dirty change')
            with patch.dict(os.environ, env, clear=True), self.assertRaisesRegex(AssertionError, 'Source mutation'):
                release.main()
            self.reset_fixture()
            self.put('app/web/index.html', '<html>unapproved web input</html>')
            self.commit()
            with patch.dict(os.environ, dict(env, **self.env), clear=True), \
                    self.assertRaisesRegex(AssertionError, 'Unapproved source differences'):
                release.main()
            install.assert_not_called()

    def test_preview_rechecks_provider_controls_after_dependencies(self):
        env = self.preview_branch()

        def mutate(command, *, cwd, env):
            self.assertIn('get', command)
            self.put('vercel.json', '{}')

        with patch.object(release, 'install_flutter', return_value=Path('/sdk/bin/flutter')), \
                patch.object(release, 'run', side_effect=mutate), redirect_stdout(StringIO()):
            with self.assertRaisesRegex(AssertionError, 'Web root projection'):
                release._build_vercel_preview(self.root / 'app', env)

    def test_hosted_checkout_without_origin_passes_without_repairing_git(self):
        self.hosted_without_origin()
        for environment in ('preview', 'production'):
            self.env['VERCEL_ENV'] = environment
            self.assertEqual(self.check(), self.head)
        self.materialize()
        self.assertEqual(self.check(), self.head)
        self.assertEqual(self.git('remote'), b'')

    def test_missing_origin_requires_every_hosted_identity_field(self):
        self.hosted_without_origin()
        for key in ('VERCEL', 'VERCEL_ENV', 'VERCEL_GIT_PROVIDER',
                    'VERCEL_GIT_REPO_OWNER', 'VERCEL_GIT_REPO_SLUG',
                    'VERCEL_GIT_COMMIT_SHA'):
            for value in (None, '', 'SYNTHETIC_SECRET'):
                with self.subTest(key=key, value=value):
                    env = dict(self.env)
                    if value is None:
                        del env[key]
                    else:
                        env[key] = value
                    self.reject(env)
        self.reject({})

    def test_hosted_identity_cannot_override_wrong_existing_origin(self):
        self.hosted_without_origin()
        self.git('remote', 'add', 'origin', 'https://untrusted.invalid/repository')
        self.reject()

    def test_no_origin_keeps_source_mutation_checks(self):
        self.hosted_without_origin()
        for path in ('app/lib/main.dart', 'unrelated'):
            with self.subTest(path=path):
                self.reset_fixture()
                self.put(path, 'SYNTHETIC_SECRET')
                self.reject()
        self.reset_fixture()
        self.put('app/lib/main.dart', 'SYNTHETIC_SECRET')
        self.git('add', 'app/lib/main.dart')
        self.reject()

    def test_clean_ci_and_generated_app_output_keep_strict_admission(self):
        self.assertEqual(release.verify_web_source(self.root, {}), self.head)
        self.assertEqual(verify_source(self.root), self.head)
        self.put('app/.vercel/output/builds.json', '{}')
        self.assertEqual(release.verify_web_source(self.root, {}), self.head)
        self.assertEqual(verify_source(self.root), self.head)
        for mutation in ('vercel.json', 'app/.vercel/project.json', 'app/lib/main.dart', 'unrelated'):
            with self.subTest(path=mutation):
                self.reset_fixture()
                self.put(mutation, 'SYNTHETIC_SECRET')
                self.reject({})
                with self.assertRaises(AssertionError):
                    verify_source(self.root)

    def test_every_root_config_field_and_unknown_routing_env_commands_reject(self):
        mutations = {'buildCommand': 'SYNTHETIC_SECRET', 'outputDirectory': 'elsewhere',
                     'framework': 'nextjs', 'installCommand': 'npm install', 'devCommand': None,
                     'ignoreCommand': '', 'rootDirectory': 'app', '$schema': 'elsewhere',
                     'headers': [], 'rewrites': [], 'redirects': [], 'routes': [],
                     'env': {}, 'build': {}, 'builds': [], 'functions': {}, 'unknown': True}
        self.materialize()
        for field, value in mutations.items():
            with self.subTest(field=field):
                self.put('vercel.json', json.dumps(dict(self.app, **{field: value})))
                self.reject()
        for field in self.app:
            with self.subTest(missing=field):
                self.put('vercel.json', json.dumps({key: value for key, value in self.app.items() if key != field}))
                self.reject()

    def test_vendor_node_metadata_null_and_bounded_strings_pass_all_web_stages_only(self):
        for node in (None, '1.x', '24.x', '99.x'):
            with self.subTest(node=node):
                self.metadata['settings']['nodeVersion'] = node
                self.materialize()
                with patch.dict(os.environ, self.env, clear=True), redirect_stdout(StringIO()):
                    for stage in ('before-sdk', 'after-sdk-before-pub-get',
                                  'after-pub-get-and-checked-analysis-restore',
                                  'after-compiler-and-checked-analysis-restore'):
                        self.assertEqual(release.verify_source_stage(self.root, stage), self.head)
                for strict in (verify_source, native.verify_source):
                    with self.assertRaisesRegex(AssertionError, 'Source mutation'):
                        strict(self.root)

    def test_vendor_node_metadata_rejects_other_types_commands_and_invalid_strings(self):
        for node in (False, True, 0, 24, -1, 24.0, [], {}, '', '0.x', '01.x', '100.x',
                     '24', '24.0.0', 'v24.x', '24.X', ' 24.x', '24.x ', '24.x\n',
                     '\u0662\u0664.x', '>=24.x', '24.x; SYNTHETIC_SECRET', '24.x||true', '9' * 1024 + '.x'):
            with self.subTest(node=node):
                self.metadata['settings']['nodeVersion'] = node
                self.materialize()
                with self.assertRaisesRegex(AssertionError, 'Invalid node metadata'):
                    self.check()

    def test_null_node_metadata_does_not_relax_controls_schema_context_or_index(self):
        self.metadata['settings']['nodeVersion'] = None
        baseline = json.dumps(self.metadata)
        for field, value in (
            ('buildCommand', 'SYNTHETIC_SECRET'), ('outputDirectory', 'elsewhere'),
            ('rootDirectory', '.'), ('framework', False), ('installCommand', None),
            ('devCommand', ''), ('ignoreCommand', None), ('commandForIgnoringBuildStep', None),
            ('createdAt', None), ('env', {}), ('headers', []), ('unknown', True),
        ):
            with self.subTest(setting=field):
                metadata = json.loads(baseline)
                metadata['settings'][field] = value
                self.materialize()
                self.put('.vercel/project.json', json.dumps(metadata))
                self.reject()
        self.materialize()
        self.put('.vercel/project.json', json.dumps(dict(self.metadata, env={})))
        self.reject()
        self.materialize()
        for variable in ('VERCEL', 'VERCEL_ENV', 'VERCEL_GIT_COMMIT_SHA', 'VERCEL_ORG_ID'):
            with self.subTest(context=variable):
                self.reject({key: value for key, value in self.env.items() if key != variable})
        self.git('add', 'vercel.json')
        with self.assertRaisesRegex(AssertionError, 'Staged source mutation'):
            self.check()

    def test_metadata_schema_controls_and_bounded_nonexecution_fields(self):
        self.materialize()
        baseline = json.dumps(self.metadata)
        mutations = {'buildCommand': 'SYNTHETIC_SECRET', 'outputDirectory': 'elsewhere',
                     'rootDirectory': '.', 'framework': '', 'installCommand': None,
                     'devCommand': '', 'commandForIgnoringBuildStep': None, 'ignoreCommand': '',
                     'headers': [], 'rewrites': [], 'routes': [], 'env': {}, 'unknown': True,
                     'analyticsId': 'unobserved', 'nodeVersion': '24.x; SYNTHETIC_SECRET',
                     'createdAt': True}
        for field, value in mutations.items():
            with self.subTest(field=field):
                metadata = json.loads(baseline)
                metadata['settings'][field] = value
                self.put('.vercel/project.json', json.dumps(metadata))
                self.reject()
        for field in self.metadata['settings']:
            with self.subTest(missing=field):
                metadata = json.loads(baseline)
                del metadata['settings'][field]
                self.put('.vercel/project.json', json.dumps(metadata))
                self.reject()
        # Node's nullable union has dedicated positive/negative tests above;
        # createdAt retains its non-null bounded integer schema.
        for value in (None, False, [], {}, '', -1, 1.5, 9007199254740992):
            with self.subTest(createdAt=value):
                metadata = json.loads(baseline)
                metadata['settings']['createdAt'] = value
                self.put('.vercel/project.json', json.dumps(metadata))
                self.reject()
        for field in ('env', 'buildCommand', 'headers', 'routes', 'unknown'):
            with self.subTest(top=field):
                self.put('.vercel/project.json', json.dumps(dict(self.metadata, **{field: {}})))
                self.reject()
        for settings in (None, [], '', True):
            self.put('.vercel/project.json', json.dumps(dict(self.metadata, settings=settings)))
            self.reject()

    def test_identity_context_is_required_but_missing_optional_name_is_not_a_mismatch(self):
        self.materialize()
        self.assertEqual(self.check(), self.head)
        metadata = dict(self.metadata, projectName=self.env['VERCEL_PROJECT_NAME'])
        self.put('.vercel/project.json', json.dumps(metadata))
        self.assertEqual(self.check(), self.head)
        for field in ('projectId', 'orgId', 'projectName'):
            for value in (None, False, 1, [], {}, '', 'bad identity', 'SYNTHETIC_SECRET'):
                with self.subTest(field=field, value=value):
                    self.put('.vercel/project.json', json.dumps(dict(metadata, **{field: value})))
                    self.reject()
            if field != 'projectName':
                self.put('.vercel/project.json', json.dumps({key: value for key, value in metadata.items() if key != field}))
                self.reject()
        self.materialize()
        for field in ('VERCEL', 'VERCEL_ENV', 'VERCEL_GIT_COMMIT_SHA', 'VERCEL_PROJECT_ID', 'VERCEL_ORG_ID'):
            for value in (None, '', 'SYNTHETIC_SECRET'):
                with self.subTest(env=field, value=value):
                    env = dict(self.env)
                    if value is None:
                        del env[field]
                    else:
                        env[field] = value
                    self.reject(env)
        # IDs alone are neither source context nor provider authentication.
        self.reject({key: value for key, value in self.env.items() if key.endswith('_ID')})
        self.git('remote', 'set-url', 'origin', 'https://untrusted.invalid/repository')
        self.reject()

    def test_unrelated_source_staged_or_committed_changes_are_never_hidden(self):
        for path in ('app/lib/main.dart', 'app/vercel.json', 'unrelated', '.vercel/other.json'):
            for state in ('unstaged', 'staged', 'committed'):
                with self.subTest(path=path, state=state):
                    self.reset_fixture()
                    self.env['VERCEL_GIT_COMMIT_SHA'] = self.head
                    self.put(path, 'SYNTHETIC_SECRET')
                    if state == 'staged':
                        self.git('add', path)
                    elif state == 'committed':
                        self.commit()
                    self.materialize()
                    self.reject()
        for path in ('vercel.json', '.vercel/project.json'):
            for state in ('staged', 'committed'):
                with self.subTest(control=path, state=state):
                    self.reset_fixture()
                    self.env['VERCEL_GIT_COMMIT_SHA'] = self.head
                    self.materialize()
                    self.git('add', path)
                    if state == 'committed':
                        self.git('-c', 'user.name=Synthetic', '-c', 'user.email=test@invalid', 'commit', '-qm', 'control')
                        self.env['VERCEL_GIT_COMMIT_SHA'] = self.git('rev-parse', 'HEAD').decode().strip()
                    self.reject()

    def test_git_executable_checkouts_respect_umask(self):
        original_umask = os.umask(0o022)
        try:
            for mask, expected in ((0o022, 0o755), (0o002, 0o775),
                                   (0o027, 0o750), (0o077, 0o700)):
                with self.subTest(umask=oct(mask), mode=oct(expected)):
                    os.umask(mask)
                    fixture = WebSourceBoundaryTest('test_clean_ci_and_generated_app_output_keep_strict_admission')
                    try:
                        fixture.setUp()
                        entries = fixture.git('ls-tree', '-r', 'HEAD').decode().splitlines()
                        executables = [row.split('\t', 1)[1] for row in entries if row.startswith('100755 ')]
                        self.assertTrue(executables)
                        for path in executables:
                            self.assertEqual((fixture.root / path).stat().st_mode & 0o7777, expected)
                        self.assertEqual(fixture.git('status', '--porcelain'), b'')
                        self.assertEqual(fixture.check({}), fixture.head)
                        self.assertEqual(verify_source(fixture.root), fixture.head)
                        fixture.materialize()
                        self.assertEqual(fixture.check(), fixture.head)
                        with self.assertRaisesRegex(AssertionError, 'Source mutation'):
                            native.verify_source(fixture.root)
                    finally:
                        fixture.doCleanups()
        finally:
            os.umask(original_umask)

    def test_source_modes_reject_missing_owner_execute_any_nonexec_x_and_special_bits(self):
        self.git('config', 'core.fileMode', 'false')
        executable = '.specify/scripts/bash/check-prerequisites.sh'
        for path, modes in (
            (executable, (0o600, 0o644, 0o601, 0o610, 0o611, 0o4755, 0o2755, 0o1755)),
            ('app/lib/main.dart', (0o601, 0o610, 0o700, 0o711, 0o4644, 0o2644, 0o1644)),
        ):
            target = self.root / path
            original = target.stat().st_mode & 0o7777
            try:
                for mode in modes:
                    with self.subTest(path=path, mode=oct(mode)):
                        target.chmod(mode)  # One adversarial file, never fixture normalization.
                        self.assertEqual(target.stat().st_mode & 0o7777, mode)
                        self.assertEqual(self.git('status', '--porcelain'), b'')
                        with self.assertRaisesRegex(AssertionError, 'Source (special )?mode mutation'):
                            self.check({})
            finally:
                target.chmod(original)
        # A hidden tracked symlink must not pass the physical-file gate either.
        target = self.root / executable
        original = target.read_bytes()
        self.put('.git/source-copy', original)
        self.git('update-index', '--assume-unchanged', executable)
        target.unlink()
        target.symlink_to(self.root / '.git/source-copy')
        self.assertEqual(self.git('status', '--porcelain'), b'')
        with self.assertRaises(OSError):
            self.check({})

    def test_index_mode_changes_reject_even_when_physical_modes_are_unchanged(self):
        self.git('config', 'core.fileMode', 'false')
        for path, changed, original in (
            ('app/lib/main.dart', '+x', '-x'),
            ('.specify/scripts/bash/check-prerequisites.sh', '-x', '+x'),
        ):
            with self.subTest(path=path):
                physical = (self.root / path).stat().st_mode
                self.git('update-index', '--chmod=' + changed, path)
                self.assertEqual((self.root / path).stat().st_mode, physical)
                with self.assertRaisesRegex(AssertionError, 'Staged source mutation'):
                    self.check({})
                self.git('update-index', '--chmod=' + original, path)
        self.assertEqual(self.check({}), self.head)

    def test_full_bytes_and_index_do_not_depend_on_status_cache(self):
        for flag in ('--assume-unchanged', '--skip-worktree'):
            self.git('update-index', flag, 'app/lib/main.dart')
            self.put('app/lib/main.dart', 'SYNTHETIC_SECRET')
            self.assertEqual(self.git('status', '--porcelain'), b'')
            self.reject({})
            self.git('update-index', '--no-assume-unchanged', 'app/lib/main.dart')
            self.git('update-index', '--no-skip-worktree', 'app/lib/main.dart')
            self.reset_fixture()
        self.put('app/lib/main.dart', 'SYNTHETIC_SECRET')
        self.git('add', 'app/lib/main.dart')
        self.put('app/lib/main.dart', self.git('show', 'HEAD:app/lib/main.dart'))
        self.reject({})

    def test_links_modes_oversize_duplicate_json_and_ignored_metadata_reject(self):
        for path in ('vercel.json', '.vercel/project.json'):
            for mutation in ('symlink', 'owner-x', 'group-x', 'other-x', 'setuid',
                             'setgid', 'sticky', 'world-write', 'oversize', 'duplicate', 'nan'):
                with self.subTest(path=path, mutation=mutation):
                    self.reset_fixture()
                    self.materialize()
                    target = self.root / path
                    if mutation == 'symlink':
                        target.unlink()
                        target.symlink_to(self.root / 'app/vercel.json')
                    elif mutation in ('owner-x', 'group-x', 'other-x', 'setuid', 'setgid', 'sticky', 'world-write'):
                        bits = {'owner-x': 0o100, 'group-x': 0o010, 'other-x': 0o001,
                                'setuid': 0o4000, 'setgid': 0o2000, 'sticky': 0o1000, 'world-write': 0o002}
                        target.chmod((target.stat().st_mode & 0o7777) | bits[mutation])
                    elif mutation == 'oversize':
                        target.write_bytes(target.read_bytes() + b' ' * 65537)
                    elif mutation == 'duplicate':
                        # Last-wins JSON would otherwise be a valid projection.
                        field = 'framework' if path == 'vercel.json' else 'projectId'
                        target.write_text('{"' + field + '":"SYNTHETIC_SECRET",' + target.read_text()[1:])
                    else:
                        target.write_text('{"settings":NaN}')
                    self.reject()
        for hidden in ('.vercel/.env', 'app/.vercel/.env', 'app/.vercel/project.json'):
            with self.subTest(ignored_control=hidden):
                self.reset_fixture()
                self.materialize()
                self.put(hidden, 'SYNTHETIC_SECRET')
                self.put('.git/info/exclude', '/' + hidden + '\n')
                self.reject()
        self.reset_fixture()
        self.materialize()
        self.git('config', 'core.excludesFile', str(self.root / '.git/synthetic-ignore'))
        self.put('.git/synthetic-ignore', '.vercel/\n')
        self.reject()
        self.put('vercel.json', self.git('show', 'HEAD:vercel.json'))
        self.assertEqual(self.git('status', '--porcelain'), b'')
        self.reject({})
        # The directory itself cannot redirect traversal, even with clean status.
        (self.root / '.vercel/project.json').unlink()
        (self.root / '.vercel').rmdir()
        (self.root / '.vercel').symlink_to(self.root / 'app', target_is_directory=True)
        self.reject({})

    def test_each_stage_rechecks_controls_not_only_initial_admission(self):
        self.materialize()
        with patch.dict(os.environ, self.env, clear=True), redirect_stdout(StringIO()):
            self.assertEqual(release.verify_source_stage(self.root, 'before-sdk'), self.head)
            for stage in ('after-sdk-before-pub-get', 'after-pub-get-and-checked-analysis-restore',
                          'after-compiler-and-checked-analysis-restore'):
                self.metadata['settings']['buildCommand'] = 'SYNTHETIC_SECRET'
                self.materialize()
                with self.assertRaises(AssertionError):
                    release.verify_source_stage(self.root, stage)
                self.metadata['settings']['buildCommand'] = self.app['buildCommand']
                self.materialize()
                self.assertEqual(release.verify_source_stage(self.root, stage), self.head)


class CandidatePolicyTest(unittest.TestCase):
    """Synthetic Git/GitHub fixtures, not hosted compiler or authentication proof."""
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / 'source'
        self.root.mkdir()
        self.git('init', '-q')
        self.git('config', 'user.name', 'Synthetic')
        self.git('config', 'user.email', 'fixture@invalid')
        self.git('remote', 'add', 'origin', 'https://github.com/Netherman2440/pickteams')
        self.put('app/pubspec.yaml', 'name: app\nversion: 1.0.5+2026111501\n')
        self.put('app/.gitignore', '/build/\n')
        self.put('app/analysis_options.yaml', 'include: package:flutter_lints/flutter.yaml\n')
        self.put('app/lib/main.dart', 'accepted synthetic runtime\n')
        self.put('app/tool/test_release_contract.py', 'checked synthetic contract assertions\n')
        self.put('scripts/checked.sh', '#!/bin/sh\ntrue\n')
        (self.root / 'scripts/checked.sh').chmod(0o755)
        for path in ('vercel.json', 'app/vercel.json'):
            self.put(path, (release.APP.parent / path).read_bytes())
        self.commit()
        accepted = self.sha()
        for module in (contract, release):
            pin = patch.object(module, 'ACCEPTED_SOURCE', accepted)
            pin.start()
            self.addCleanup(pin.stop)
        self.put('app/pubspec.yaml', f'name: app\nversion: {RELEASE_VERSION}\n')
        self.put('app/tool/release_contract.py',
                 f"ACCEPTED_SOURCE = '{accepted}'\nVERSION = '{contract.VERSION}'\n"
                 f'VERSION_CODE = {contract.VERSION_CODE}\n')
        self.commit()
        self.base = self.sha()
        self.git('checkout', '-qb', 'synthetic-feature')
        self.put('app/lib/main.dart', 'unaccepted stars-like synthetic runtime\n')
        self.commit()
        self.head = self.sha()
        self.git('checkout', '-q', '--detach', self.base)
        self.git('merge', '-q', '--no-ff', '--no-edit', self.head)
        self.checkout = self.sha()
        repo = {'full_name': 'Netherman2440/pickteams', 'fork': False}
        self.event = {'repository': repo, 'number': 7, 'pull_request': {
            'number': 7, 'merge_commit_sha': self.checkout,
            'head': {'sha': self.head, 'repo': repo},
            'base': {'sha': self.base, 'ref': 'main', 'repo': repo}}}
        self.event_path = self.root / '.git/event.json'
        self.event_path.write_text(json.dumps(self.event))
        self.env = dict(config(), GITHUB_ACTIONS='true', GITHUB_EVENT_NAME='pull_request',
                        GITHUB_REPOSITORY='Netherman2440/pickteams', GITHUB_SERVER_URL='https://github.com',
                        GITHUB_SHA=self.checkout, GITHUB_REF='refs/pull/7/merge',
                        GITHUB_RUN_ID='123456', GITHUB_RUN_ATTEMPT='1',
                        GITHUB_EVENT_PATH=str(self.event_path),
                        GITHUB_WORKFLOW_REF='Netherman2440/pickteams/.github/workflows/main.yml@refs/pull/7/merge')
        del self.env['VERCEL_GIT_COMMIT_SHA']

    def git(self, *args, **kwargs):
        return subprocess.check_output(['git', *args], cwd=self.root, stderr=subprocess.PIPE, **kwargs)

    def sha(self):
        return self.git('rev-parse', 'HEAD').decode().strip()

    def put(self, path, raw):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw if isinstance(raw, bytes) else raw.encode())

    def commit(self):
        self.git('add', '.')
        self.git('commit', '-qm', 'synthetic fixture')

    def reset_fixture(self):
        # Only this disposable fixture, never a task/source checkout.
        self.git('reset', '--hard', self.checkout)
        self.git('clean', '-fdxq')
        self.event_path.write_text(json.dumps(self.event))

    def check(self, env=None, stage='before-sdk'):
        with redirect_stdout(StringIO()):
            return release.CandidateSource(self.root, self.env if env is None else env).verify_stage(self.root, stage)

    def reject(self, env=None):
        with self.assertRaises((AssertionError, ValueError, OSError, subprocess.CalledProcessError)):
            self.check(env)

    def test_unaccepted_runtime_passes_only_the_bound_candidate_policy(self):
        self.assertEqual(self.check(), self.checkout)
        identity = release.candidate_context(self.root, self.env)
        self.assertEqual(identity['mergeParents'], [self.base, self.head])
        self.assertEqual(identity['runtimeTree'], self.git('rev-parse', 'HEAD^{tree}').decode().strip())
        for strict in (contract.verify_source, native.verify_source):
            with self.assertRaisesRegex(AssertionError, 'Unapproved source differences'):
                strict(self.root)
        with self.assertRaisesRegex(AssertionError, 'Unapproved source differences'):
            release.verify_web_source(self.root, {})
        self.git('checkout', '-q', '--detach', self.base)
        self.assertEqual(release.verify_web_source(self.root, {}), self.base)
        self.reject()  # A clean accepted tree is not the declared PR merge.
        self.reset_fixture()

    def bind_merge(self, base, head):
        tree = self.git('rev-parse', head + '^{tree}').decode().strip()
        checkout = self.git('commit-tree', tree, '-p', base, '-p', head,
                            input=b'synthetic merge\n').decode().strip()
        self.git('checkout', '-q', '--detach', checkout)
        self.base, self.head, self.checkout = base, head, checkout
        self.event['pull_request']['base']['sha'] = base
        self.event['pull_request']['head']['sha'] = head
        self.event['pull_request']['merge_commit_sha'] = checkout
        self.event_path.write_text(json.dumps(self.event))
        self.env['GITHUB_SHA'] = checkout

    def descriptor_transition(self):
        runtime = self.head
        self.git('checkout', '-q', '--detach', runtime)
        self.base_policy = self.git('show', self.base + ':app/tool/release_contract.py').decode()
        version = contract.VERSION.split('.')
        version[-1] = str(int(version[-1]) + 1)
        next_version = '.'.join(version)
        policy = self.base_policy.replace(contract.ACCEPTED_SOURCE, runtime).replace(
            f"VERSION = '{contract.VERSION}'", f"VERSION = '{next_version}'").replace(
            f'VERSION_CODE = {contract.VERSION_CODE}', f'VERSION_CODE = {contract.VERSION_CODE + 1}')
        self.put('app/tool/release_contract.py', policy)
        self.put('app/pubspec.yaml', f'name: app\nversion: {next_version}+{contract.VERSION_CODE + 1}\n')
        self.put('app/tool/test_release_contract.py', 'new checked descriptor assertions\n')
        self.commit()
        self.bind_merge(self.base, self.sha())
        return runtime

    def test_checked_out_import_cannot_nominate_candidate_trust_root(self):
        expected = self.check()
        for pin in (self.head, self.checkout, 'f' * 40):
            with self.subTest(pin=pin), patch.object(release, 'ACCEPTED_SOURCE', pin):
                self.assertEqual(self.check(), expected)
        # The immutable event base, not those imports, supplies the policy.
        self.git('checkout', '-q', '--detach', self.base)
        raw = self.git('show', self.base + ':app/tool/release_contract.py').decode()
        self.put('app/tool/release_contract.py', raw.replace(contract.ACCEPTED_SOURCE, self.head))
        self.commit()
        base = self.sha()
        self.put('app/lib/main.dart', 'descendant of hostile base\n')
        self.commit()
        self.bind_merge(base, self.sha())
        with self.assertRaises(subprocess.CalledProcessError) as error:
            self.check()
        self.assertEqual(error.exception.cmd[-1], base)

    def test_atomic_descriptor_transition_passes_only_nonpromotable_candidate(self):
        runtime = self.descriptor_transition()
        self.assertNotEqual(runtime, self.base)
        self.assertEqual(self.check(), self.checkout)
        for strict in (contract.verify_source, native.verify_source):
            with self.assertRaisesRegex(AssertionError, 'Unapproved source differences'):
                strict(self.root)
        with self.assertRaisesRegex(AssertionError, 'Unapproved source differences'):
            release.verify_web_source(self.root, {})

    def test_descriptor_transition_rejects_wrong_pins_policy_dependencies_and_extra_source(self):
        runtime = self.descriptor_transition()
        valid_head = self.head
        valid_base = self.base
        pin_path = 'app/tool/release_contract.py'
        original = self.git('show', valid_head + ':' + pin_path).decode()
        orphan = self.git('commit-tree', self.git('rev-parse', runtime + '^{tree}').decode().strip(),
                          input=b'same bytes without trusted ancestry\n').decode().strip()
        attacks = [
            (pin_path, original.replace(runtime, 'f' * 40)),
            (pin_path, original.replace(runtime, valid_base)),
            (pin_path, original.replace(runtime, valid_head)),
            (pin_path, original.replace(runtime, orphan)),
            (pin_path, original + '\ndef waive_source(): return True\n'),
            (pin_path, original + "\nACCEPTED_SOURCE = '" + runtime + "'\n"),
            (pin_path, original.replace(f"'{runtime}'", f"str('{runtime}')")),
            (pin_path, original.replace(f'VERSION_CODE = {contract.VERSION_CODE + 1}',
                                       f'VERSION_CODE = {contract.VERSION_CODE}')),
            (pin_path, original.replace("VERSION = '", "VERSION = '0.", 1)),
            ('app/pubspec.yaml', 'name: changed_dependency\nversion: ' + RELEASE_VERSION + '\n'),
            ('app/tool/unreviewed.py', 'candidate tool after runtime\n'),
            ('app/lib/main.dart', 'runtime hidden inside descriptor\n'),
        ]
        for path, content in attacks:
            with self.subTest(path=path, content=content):
                self.git('checkout', '-q', '--detach', valid_head)
                self.put(path, content)
                self.commit()
                self.bind_merge(valid_base, self.sha())
                self.reject()
        self.git('checkout', '-q', '--detach', valid_head)
        (self.root / pin_path).chmod(0o755)
        self.commit()
        self.bind_merge(valid_base, self.sha())
        self.reject()

    def advisory_variation(self):
        # Deliberately different from the runner merge SHA; not a stale-cause claim.
        self.event['pull_request']['merge_commit_sha'] = self.base
        self.event_path.write_text(json.dumps(self.event))

    def test_optional_merge_metadata_is_typed_but_never_checkout_authority(self):
        expected = release.candidate_context(self.root, self.env)
        for auxiliary in (None, self.base, self.head, self.checkout, 'a' * 40):
            with self.subTest(auxiliary=auxiliary):
                self.event['pull_request']['merge_commit_sha'] = auxiliary
                self.event_path.write_text(json.dumps(self.event))
                self.assertEqual(release.candidate_context(self.root, self.env), expected)
                for stage in ('before-sdk', 'after-sdk-before-pub-get',
                              'after-pub-get-and-checked-analysis-restore',
                              'after-compiler-and-checked-analysis-restore'):
                    self.assertEqual(self.check(stage=stage), self.checkout)
        del self.event['pull_request']['merge_commit_sha']
        self.event_path.write_text(json.dumps(self.event))
        self.assertEqual(self.check(), self.checkout)

    def test_advisory_metadata_cannot_relax_invalid_or_ambiguous_controls(self):
        for auxiliary in (True, False, 0, 1, [], {}, '', 'A' * 40, '0' * 39, '0' * 40 + '\n', float('nan')):
            with self.subTest(auxiliary=auxiliary):
                self.event['pull_request']['merge_commit_sha'] = auxiliary
                self.event_path.write_text(json.dumps(self.event))
                self.reject()
        self.advisory_variation()
        raw = json.dumps(self.event)
        duplicate = '{"pull_request":' + json.dumps(self.event['pull_request']) + ',' + raw[1:]
        self.event_path.write_text(duplicate)
        self.reject()

    def test_well_formed_wrong_runner_sha_is_not_rescued_by_metadata(self):
        self.advisory_variation()
        with self.assertRaisesRegex(AssertionError, 'Candidate checkout SHA mismatch'):
            self.check(dict(self.env, GITHUB_SHA=self.head))

    def test_context_rejects_missing_wrong_sha_repository_ref_workflow_and_run(self):
        self.advisory_variation()
        for key in ('GITHUB_ACTIONS', 'GITHUB_EVENT_NAME', 'GITHUB_REPOSITORY', 'GITHUB_SERVER_URL',
                    'GITHUB_SHA', 'GITHUB_REF', 'GITHUB_RUN_ID', 'GITHUB_RUN_ATTEMPT',
                    'GITHUB_EVENT_PATH', 'GITHUB_WORKFLOW_REF'):
            for value in (None, '', 'SYNTHETIC_WRONG'):
                with self.subTest(key=key, value=value):
                    env = dict(self.env)
                    if value is None:
                        del env[key]
                    else:
                        env[key] = value
                    self.reject(env)
        baseline = json.dumps(self.event)
        for target, field, value in (
            ('event', 'repository', {'full_name': 'other/repository'}),
            ('event', 'number', True), ('pr', 'number', False),
            ('pr', 'merge_commit_sha', 'not-a-sha'),
            ('head', 'sha', self.base), ('base', 'sha', self.head),
            ('base', 'ref', 'other'), ('head', 'repo', {'full_name': 'other/repo', 'fork': True}),
            ('head', 'repo', {'full_name': 'Netherman2440/pickteams', 'fork': True}),
            ('base', 'repo', {'full_name': 'Netherman2440/pickteams', 'fork': True}),
        ):
            with self.subTest(target=target, field=field):
                event = json.loads(baseline)
                obj = event if target == 'event' else event['pull_request'] if target == 'pr' else event['pull_request'][target]
                obj[field] = value
                self.event_path.write_text(json.dumps(event))
                self.reject()
        self.event_path.write_text(baseline)
        self.git('remote', 'set-url', 'origin', 'https://untrusted.invalid/repo')
        self.reject()
        self.git('remote', 'remove', 'origin')
        self.reject()

    def test_index_dirty_cached_bytes_modes_and_links_reject(self):
        self.advisory_variation()
        for path in ('app/lib/main.dart', 'app/vercel.json', 'untracked'):
            with self.subTest(path=path):
                self.put(path, 'SYNTHETIC_MUTATION')
                self.reject()
                self.reset_fixture()
        for flag in ('--assume-unchanged', '--skip-worktree'):
            self.git('update-index', flag, 'app/lib/main.dart')
            self.put('app/lib/main.dart', 'HIDDEN_MUTATION')
            self.assertEqual(self.git('status', '--porcelain'), b'')
            self.reject()
            self.git('update-index', '--no-assume-unchanged', 'app/lib/main.dart')
            self.git('update-index', '--no-skip-worktree', 'app/lib/main.dart')
            self.reset_fixture()
        self.put('app/lib/main.dart', 'INDEX_MUTATION')
        self.git('add', 'app/lib/main.dart')
        self.put('app/lib/main.dart', self.git('show', 'HEAD:app/lib/main.dart'))
        self.reject()
        self.reset_fixture()
        self.git('config', 'core.fileMode', 'false')
        for path, modes in (('app/lib/main.dart', (0o601, 0o610, 0o700, 0o4644, 0o2644, 0o1644)),
                            ('scripts/checked.sh', (0o600, 0o611, 0o4755, 0o2755, 0o1755))):
            original = (self.root / path).stat().st_mode & 0o7777
            for mode in modes:
                with self.subTest(path=path, mode=oct(mode)):
                    (self.root / path).chmod(mode)
                    self.assertEqual(self.git('status', '--porcelain'), b'')
                    self.reject()
            (self.root / path).chmod(original)
        self.git('update-index', '--assume-unchanged', 'app/lib/main.dart')
        (self.root / 'app/lib/main.dart').unlink()
        (self.root / 'app/lib/main.dart').symlink_to(self.root / 'app/pubspec.yaml')
        self.assertEqual(self.git('status', '--porcelain'), b'')
        self.reject()

    def test_merge_tree_ordered_parents_and_complete_history_with_metadata_variation(self):
        self.advisory_variation()
        correct_tree = self.git('rev-parse', 'HEAD^{tree}').decode().strip()
        self.put('untrusted-merge-addition', 'not in either declared parent')
        self.git('add', '.')
        bad_tree = self.git('write-tree').decode().strip()
        self.reset_fixture()
        for tree, parents, expected in (
            (bad_tree, (self.base, self.head), 'Candidate merge tree mismatch'),
            (correct_tree, (self.head, self.base), 'Candidate merge parents mismatch'),
            (correct_tree, (self.head,), 'Candidate merge parents mismatch'),
        ):
            with self.subTest(parents=parents, expected=expected):
                args = [part for parent in parents for part in ('-p', parent)]
                bad = self.git('commit-tree', tree, *args, input=b'hostile merge fixture\n').decode().strip()
                self.git('reset', '--hard', bad)
                with self.assertRaisesRegex(AssertionError, expected):
                    self.check(dict(self.env, GITHUB_SHA=bad))
                self.reset_fixture()
        self.git('checkout', '-q', '--detach', self.head)
        with self.assertRaisesRegex(AssertionError, 'Candidate merge parents mismatch'):
            self.check(dict(self.env, GITHUB_SHA=self.head))
        self.reset_fixture()
        self.put('.git/shallow', self.base + '\n')
        with self.assertRaisesRegex(AssertionError, 'Candidate requires complete history'):
            self.check()

    def fake_compile(self, extra=None):
        def execute(command, *, cwd, env):
            self.assertEqual(cwd, self.root / 'app')
            if 'get' in command:
                self.assertIn('--enforce-lockfile', command)
                analysis = cwd / 'analysis_options.yaml'
                analysis.write_bytes(ANALYSIS_MIGRATION + analysis.read_bytes())
            if 'build' in command:
                self.assertIn('--no-pub', command)
                self.assertIn('--target=lib/main.dart', command)
                self.assertEqual((cwd / 'analysis_options.yaml').read_text(), 'include: package:flutter_lints/flutter.yaml\n')
                option = next(arg for arg in command if str(arg).startswith('--dart-define-from-file='))
                temporary = Path(str(option).split('=', 1)[1])
                self.assertEqual(temporary.stat().st_mode & 0o777, 0o600)
                self.assertEqual(json.loads(temporary.read_bytes()), release.client_config(self.env))
                self.config_path = temporary
                self.config_bytes = temporary.read_bytes()
                self.put('app/build/web/index.html', '<html>synthetic runnable fixture</html>')
                self.put('app/build/web/main.dart.js', 'synthetic compiled public client')
                self.put('app/build/web/assets/FontManifest.json', '[]')
                if extra:
                    extra()
        return execute

    def test_shared_compilation_seals_separate_full_payload_and_private_config_binding(self):
        stdout = StringIO()
        with patch.object(release, 'run', side_effect=self.fake_compile()), redirect_stdout(stdout):
            manifest = release.build_candidate(self.root / 'app', self.env, Path('/synthetic/sdk/flutter'))
        container = self.root / 'app/build/candidate-web'
        self.assertFalse(self.config_path.exists())
        self.assertFalse((self.root / 'app/build/web').exists())
        self.assertEqual(manifest['kind'], 'pickteams-unaccepted-web-candidate')
        self.assertIs(manifest['promotable'], False)
        self.assertIs(manifest['productionAccepted'], False)
        self.assertEqual(manifest['source']['checkoutCommit'], self.checkout)
        self.assertEqual(manifest['source']['headCommit'], self.head)
        self.assertEqual(manifest['configurationSha256'], release.hashlib.sha256(self.config_bytes).hexdigest())
        actual = {path.relative_to(container).as_posix(): release.hashlib.sha256(path.read_bytes()).hexdigest()
                  for path in (container / 'web').rglob('*') if path.is_file()}
        self.assertEqual(manifest['files'], actual)
        self.assertEqual(len(actual), 3)
        self.assertEqual(json.loads((container / 'candidate.json').read_bytes()), manifest)
        digest = release.hashlib.sha256((container / 'candidate.json').read_bytes()).hexdigest()
        self.assertEqual((container / 'candidate.json.sha256').read_text(), digest + '  candidate.json\n')
        self.assertFalse(list(container.rglob('release.json')))
        self.assertNotIn(self.env['SUPABASE_ANON_KEY'], stdout.getvalue())
        self.assertNotIn(self.env['SUPABASE_URL'], json.dumps(manifest))
        with self.assertRaises(KeyError):
            contract.validate_metadata(manifest)
        self.reject()  # Stale evidence cannot be silently reused by a new run.

    def test_candidate_privacy_links_and_release_metadata_reject(self):
        for mutation in ('release.json', 'raw-json', 'renamed-raw', 'pretty-renamed-raw',
                         'upper-json', 'encoded-raw', 'link', 'directory-link'):
            with self.subTest(mutation=mutation):
                self.reset_fixture()

                def extra():
                    if mutation == 'release.json':
                        self.put('app/build/web/release.json', '{}')
                    elif mutation == 'raw-json':
                        self.put('app/build/web/leaked.json', json.dumps(release.client_config(self.env), indent=2))
                    elif mutation == 'renamed-raw':
                        self.put('app/build/web/renamed.bin', self.config_bytes)
                    elif mutation in ('pretty-renamed-raw', 'upper-json'):
                        name = 'renamed.bin' if mutation == 'pretty-renamed-raw' else 'LEAKED.JSON'
                        self.put('app/build/web/' + name, json.dumps(release.client_config(self.env), indent=2))
                    elif mutation == 'encoded-raw':
                        self.put('app/build/web/encoded.bin', base64.b64encode(self.config_bytes))
                    elif mutation == 'link':
                        (self.root / 'app/build/web/leak').symlink_to(self.root / 'app/pubspec.yaml')
                    else:
                        (self.root / 'app/build/web/linked').symlink_to(self.root / 'app', target_is_directory=True)
                with patch.object(release, 'run', side_effect=self.fake_compile(extra)), redirect_stdout(StringIO()):
                    with self.assertRaises((AssertionError, OSError)):
                        release.build_candidate(self.root / 'app', self.env, Path('/synthetic/sdk/flutter'))
                self.assertFalse(self.config_path.exists())
                self.assertFalse((self.root / 'app/build/candidate-web/candidate.json').exists())

    def test_each_candidate_stage_rechecks_source_and_checked_analysis_restore(self):
        for mutation in ('source-after-pub', 'unknown-analysis-migration', 'source-after-compiler'):
            with self.subTest(mutation=mutation):
                self.reset_fixture()
                execute = self.fake_compile()

                def run(command, *, cwd, env):
                    execute(command, cwd=cwd, env=env)
                    if 'get' in command:
                        if mutation == 'source-after-pub':
                            self.put('app/lib/main.dart', 'changed after initial check')
                        elif mutation == 'unknown-analysis-migration':
                            self.put('app/analysis_options.yaml', 'unknown migration')
                    if 'build' in command and mutation == 'source-after-compiler':
                        self.put('app/lib/main.dart', 'changed by compiler')
                with patch.object(release, 'run', side_effect=run), redirect_stdout(StringIO()):
                    with self.assertRaises(AssertionError):
                        release.build_candidate(self.root / 'app', self.env, Path('/synthetic/sdk/flutter'))
                self.assertFalse((self.root / 'app/build/candidate-web/candidate.json').exists())

    def declare_public_inputs(self, inputs, declarations=('assets/public/',)):
        # Real tracked public input and new synthetic PR head/merge, no source
        # admission override. Never modify the actual worktree or SDK.
        self._public_source_base_head = getattr(self, '_public_source_base_head', self.head)
        self.git('checkout', '-q', '--detach', self._public_source_base_head)
        self.git('clean', '-fdxq')
        for path, raw in inputs.items():
            self.put('app/' + path, raw)
        pubspec = (self.root / 'app/pubspec.yaml').read_text()
        self.put('app/pubspec.yaml', pubspec + 'flutter:\n  assets:\n' + ''.join('    - ' + item + '\n' for item in declarations))
        self.commit()
        self.head = self.sha()
        self.git('checkout', '-q', '--detach', self.base)
        self.git('merge', '-q', '--no-ff', '--no-edit', self.head)
        self.checkout = self.sha()
        self.event['pull_request']['head']['sha'] = self.head
        self.event['pull_request']['merge_commit_sha'] = self.checkout
        self.env['GITHUB_SHA'] = self.checkout
        self.event_path.write_text(json.dumps(self.event))

    def test_normal_closed_compiler_layout_and_source_bound_public_assets(self):
        inputs = {'assets/public/logo.png': b'\x89PNG\r\n\x1a\nSYNTHETIC',
                  'assets/public/font.ttf': b'\0\x01\0\0SYNTHETIC_FONT',
                  'assets/public/data.json': b'{"label":"public"}',
                  'assets/public/logo.svg': b'<svg xmlns="http://www.w3.org/2000/svg"></svg>',
                  'assets/public/photo.jpg': b'\xff\xd8\xffSYNTHETIC',
                  'assets/public/image.gif': b'GIF89aSYNTHETIC',
                  'assets/public/image.webp': b'RIFF1234WEBPSYNTHETIC',
                  'assets/public/icon.ico': b'\0\0\x01\0SYNTHETIC',
                  'assets/public/other.otf': b'OTTOSYNTHETIC',
                  'assets/public/web.woff': b'wOFFSYNTHETIC',
                  'assets/public/web.woff2': b'wOF2SYNTHETIC',
                  'assets/public/license.txt': b'Synthetic public font license.',
                  'web/manifest.json': b'{"name":"synthetic app"}',
                  'web/icons/app.png': b'\x89PNG\r\n\x1a\nSYNTHETIC_ICON'}
        self.declare_public_inputs(inputs)
        allowed, source_hashes, revision = release._candidate_public_payload(self.root / 'app')
        self.assertTrue(source_hashes)
        self.assertEqual(revision, self.checkout)
        key = b'assets/public/logo.png'
        packed_key = b'\x07' + bytes([len(key)]) + key
        packed = b'\x0d\x01' + packed_key + b'\x0c\x01\x0d\x02\x07\x05asset' + packed_key + b'\x07\x03dpr\x06'
        import struct
        packed += b'\0' * (-len(packed) % 8) + struct.pack('<d', 2.0)
        values = {'code': b'const publicValue = "synthetic";', 'html': b'<html>synthetic</html>',
                  'text': b'Synthetic public metadata.', 'json': b'[]', 'font-manifest': b'[]',
                  'font': b'\0\x01\0\0SYNTHETIC_FONT', 'asset-manifest': packed,
                  'asset-manifest-json': json.dumps(base64.b64encode(packed).decode()).encode(),
                  'version': json.dumps({'app_name': 'app', 'package_name': 'app', 'version': VERSION,
                                         'build_number': str(VERSION_CODE)}).encode(),
                  'shader': json.dumps({'format_version': 2, 'sksl': {'entrypoint': 'synthetic_shader',
                       'shader': '// This SkSL shader is autogenerated by spirv-cross.\nvoid main() {}',
                       'stage': 1, 'uniforms': []}}).encode(),
                  'build-id': b'0' * 32, 'symbols': b'0:synthetic_function\n',
                  'notices': b'_synthetic_package\n\nCopyright synthetic author.\n',
                  'wasm': b'\0asm\x01\0\0\0', 'png': b'\x89PNG\r\n\x1a\nSYNTHETIC'}

        def extra():
            for path, (kind, digest) in allowed.items():
                if digest:
                    source = path[7:] if path.startswith('assets/assets/') else 'web/' + path
                    self.put('app/build/web/' + path, inputs[source])
                else:
                    self.put('app/build/web/' + path, values[kind])
            # Compiled public defines may contain both names AND their public
            # values. This is JS, not a retained raw configuration asset.
            self.put('app/build/web/main.dart.js', 'const defines = ' + json.dumps(release.client_config(self.env)) + ';')
        with patch.object(release, 'run', side_effect=self.fake_compile(extra)), redirect_stdout(StringIO()):
            manifest = release.build_candidate(self.root / 'app', self.env, Path('/synthetic/sdk/flutter'))
        self.assertEqual(set(manifest['files']), {'web/' + path for path in allowed})
        self.assertEqual(manifest['payloadPolicy'], 'flutter-3.47.9-dart2js-public-v1')
        self.assertFalse(self.config_path.exists())

    def test_unknown_payload_and_declared_source_mismatch_reject(self):
        self.declare_public_inputs({'assets/public/data.json': b'{"label":"public"}'})
        for path, raw in (('assets/unlisted.json', b'{}'), ('canvaskit/not-a-compiler-file.wasm', b'\0asm\x01\0\0\0'),
                          ('.hidden', b'private'), ('assets/assets/public/data.json', b'{"changed":true}')):
            with self.subTest(path=path):
                self.reset_fixture()
                with patch.object(release, 'run', side_effect=self.fake_compile(lambda: self.put('app/build/web/' + path, raw))), redirect_stdout(StringIO()):
                    with self.assertRaisesRegex(AssertionError, 'Unexpected candidate payload|differs from immutable'):
                        release.build_candidate(self.root / 'app', self.env, Path('/synthetic/sdk/flutter'))

    def test_reviewer_representations_and_key_magic_reject_in_authorized_payload_roles(self):
        cfg = release.client_config(self.env)
        pretty = json.dumps(cfg, indent=2)
        escaped = pretty.replace('SUPABASE', r'\u0053UPABASE')
        cases = [json.dumps({'payload': escaped}).encode(),
                 json.dumps({'payload': base64.urlsafe_b64encode(escaped.encode()).decode().rstrip('=')}).encode(),
                 base64.b64encode(pretty.encode()), json.dumps({'payload': pretty}).encode(),
                 json.dumps(pretty).encode(), '\n'.join(k + '=' + v for k, v in cfg.items()).encode(),
                 b'-----BEGIN PRIVATE KEY-----\nSYNTHETIC_NOT_A_KEY\n-----END PRIVATE KEY-----',
                 b'\xfe\xed\xfe\xedSYNTHETIC_NOT_A_KEYSTORE',
                 b'\xce\xce\xce\xceSYNTHETIC_NOT_A_KEYSTORE',
                 b'storeFile=SYNTHETIC.jks\nstorePassword=SYNTHETIC\n',
                 json.dumps({'settings': {'storePassword': 'SYNTHETIC'}}).encode(),
                 json.dumps({'payload': base64.b64encode(pretty.encode()).decode()}).encode()]
        for raw in cases:
            with self.subTest(case=cases.index(raw)):
                with self.assertRaises(AssertionError):
                    release._candidate_private_content(raw, code=True)
                self.reset_fixture()
                # A real generated, authorized opaque payload name: content,
                # not just the rejection of the reviewer's eight filenames.
                with patch.object(release, 'run', side_effect=self.fake_compile(lambda: self.put('app/build/web/assets/AssetManifest.bin', raw))), redirect_stdout(StringIO()):
                    with self.assertRaises(AssertionError):
                        release.build_candidate(self.root / 'app', self.env, Path('/synthetic/sdk/flutter'))

    def test_candidate_json_duplicates_reject_across_composed_paths(self):
        duplicates = (b'{"x":1,"x":2}', b'{"x":1,"\\u0078":2}',
                      b'[{"outer":{"x":1,"x":2}}]', b'{"x":{"y":1,"y":2}}')
        for raw in duplicates:
            with self.subTest(raw=raw):
                with self.assertRaises(release._CandidateJsonError):
                    release._candidate_json(raw)
                with self.assertRaises(release._CandidateJsonError):
                    release._candidate_public_type(raw, 'json')
                for wrapped in (raw, json.dumps(raw.decode()).encode(),
                                base64.b64encode(raw),
                                base64.urlsafe_b64encode(json.dumps(raw.decode()).encode()).rstrip(b'='),
                                json.dumps({'payload': base64.b64encode(raw).decode()}).encode()):
                    for code in (False, True):
                        with self.assertRaises(release._CandidateJsonError):
                            release._candidate_private_content(wrapped, code=code)

    def test_candidate_json_profile_preserves_roots_and_rejects_ambiguity(self):
        for raw, value in ((b'null', None), (b'true', True), (b'3', 3), (b'1.5', 1.5),
                           (b'"public"', 'public'), (b'[]', []), (b'{}', {}),
                           (b'[{"a":"public"}]', [{'a': 'public'}])):
            self.assertEqual(release._candidate_json(raw), value)
        for raw in (b'NaN', b'Infinity', b'-Infinity', b'1e400', b'{"a":NaN}',
                    b'"\\ud800"', b'[{"a":1,"\\u0061":2}]'):
            with self.assertRaises(release._CandidateJsonError):
                release._candidate_json(raw)
            # Arrays exercise a nested scalar through the same classifier.
            with self.assertRaises(release._CandidateJsonError):
                release._candidate_private_content(b'[' + raw + b']')
        for raw in (b'{"x":1} trailing', b'{"x":1}{"y":2}', b'[1,',
                    json.dumps('{"x":1,').encode(), base64.b64encode(b'{"x":1} trailing')):
            with self.assertRaises(release._CandidateJsonError):
                release._candidate_private_content(raw, code=True)
        for raw in (b'public license text.', b'\xef\xbb\xbf<svg></svg>',
                    b'\0asm\x01\0\0\0', b'OTTOSYNTHETIC_FONT'):
            release._candidate_private_content(raw)
        defines = ('const defines = ' + json.dumps(release.client_config(self.env)) + ';').encode()
        for raw in (defines, b'"use strict"; ' + defines, b'const jsObject = {x:1,x:2};'):
            release._candidate_private_content(raw, code=True)

    def test_shadowed_generated_metadata_payloads_reject(self):
        valid = {'app_name': 'app', 'package_name': 'app', 'version': VERSION,
                 'build_number': str(VERSION_CODE)}
        payloads = (json.dumps(release.client_config(self.env)).replace('SUPABASE', r'\u0053UPABASE').encode(),
                    b'-----BEGIN PRIVATE KEY-----\nSYNTHETIC_NOT_A_KEY',
                    (release.APP / 'tool/release_contract.py').read_bytes())
        for payload in payloads:
            for field in ('app_name', 'package_name', 'version', 'build_number'):
                self.reset_fixture()
                encoded = base64.b64encode(payload).decode()
                raw = ('{' + json.dumps(field) + ':' + json.dumps(encoded) + ',' + json.dumps(valid)[1:]).encode()
                with patch.object(release, 'run', side_effect=self.fake_compile(lambda: self.put('app/build/web/version.json', raw))), redirect_stdout(StringIO()):
                    with self.assertRaises(release._CandidateJsonError):
                        release.build_candidate(self.root / 'app', self.env, Path('/synthetic/sdk/flutter'))

    def test_generated_version_metadata_binds_source_build_values(self):
        valid = {'app_name': 'app', 'package_name': 'app', 'version': VERSION,
                 'build_number': str(VERSION_CODE)}
        for field, value in (('app_name', 'synthetic_other'), ('package_name', 'synthetic_other'),
                             ('version', '9.9.9'), ('build_number', '12345')):
            self.reset_fixture()
            raw = json.dumps(dict(valid, **{field: value})).encode()
            with patch.object(release, 'run', side_effect=self.fake_compile(lambda: self.put('app/build/web/version.json', raw))), redirect_stdout(StringIO()):
                with self.assertRaisesRegex(AssertionError, 'differs from immutable source/build'):
                    release.build_candidate(self.root / 'app', self.env, Path('/synthetic/sdk/flutter'))
        self.reset_fixture()
        with patch.object(release, 'run', side_effect=self.fake_compile(lambda: self.put('app/build/web/version.json', json.dumps(valid)))), redirect_stdout(StringIO()):
            manifest = release.build_candidate(self.root / 'app', self.env, Path('/synthetic/sdk/flutter'))
        self.assertIn('web/version.json', manifest['files'])

    def test_generated_metadata_cannot_be_untyped_source_channels(self):
        for path, raw in (
            ('assets/AssetManifest.bin', b'# SYNTHETIC source data, never executed\n'),
            ('assets/shaders/ink_sparkle.frag', b'# SYNTHETIC source data, never executed\n'),
            ('version.json', b'{"source":"# SYNTHETIC source data"}'),
            ('assets/FontManifest.json', b'[{"source":"# SYNTHETIC source data"}]'),
            ('assets/FontManifest.json', b'[{"family":"Synthetic","fonts":[{"asset":"private.key"}]}]'),
            ('assets/AssetManifest.bin', b'\x0d\x00TRAILING_SOURCE'),
            ('assets/AssetManifest.bin.json', b'"H4s="'),
            ('assets/NOTICES', b'# SYNTHETIC source data, never executed\n'),
            ('canvaskit/canvaskit.js.symbols', b'# SYNTHETIC source data, never executed\n'),
            ('.last_build_id', b'# SYNTHETIC source data, never executed\n'),
        ):
            with self.subTest(path=path):
                self.reset_fixture()
                with patch.object(release, 'run', side_effect=self.fake_compile(lambda: self.put('app/build/web/' + path, raw))), redirect_stdout(StringIO()):
                    with self.assertRaises(AssertionError):
                        release.build_candidate(self.root / 'app', self.env, Path('/synthetic/sdk/flutter'))

    def test_source_and_signing_inputs_cannot_be_declared_public_by_suffix(self):
        for path, raw in (('assets/public/infrastructure.py', b'# source, not executed'),
                          ('assets/public/signing.keystore', b'\xfe\xed\xfe\xedSYNTHETIC'),
                          ('assets/public/private.key', b'SYNTHETIC_NOT_A_KEY')):
            with self.subTest(path=path):
                # Each variant is committed/declared, not an untracked file.
                self.declare_public_inputs({path: raw})
                with self.assertRaisesRegex(AssertionError, 'Unsupported public payload type'):
                    release._candidate_public_payload(self.root / 'app')

    def test_public_source_text_and_generated_output_content_are_not_privacy_exempt(self):
        raw = base64.b64encode(json.dumps(release.client_config(self.env), indent=2).encode())
        self.declare_public_inputs({'assets/public/document.txt': raw})
        with patch.object(release, 'run', side_effect=self.fake_compile(lambda: self.put('app/build/web/assets/assets/public/document.txt', raw))), redirect_stdout(StringIO()):
            with self.assertRaises(AssertionError):
                release.build_candidate(self.root / 'app', self.env, Path('/synthetic/sdk/flutter'))
        self.reset_fixture()
        # Renaming actual non-public source into an authorized SDK file also
        # rejects independently of filename or serialization form.
        source = self.git('show', 'HEAD:app/lib/main.dart')
        with patch.object(release, 'run', side_effect=self.fake_compile(lambda: self.put('app/build/web/assets/NOTICES', source))), redirect_stdout(StringIO()):
            with self.assertRaisesRegex(AssertionError, 'Renamed non-public source'):
                release.build_candidate(self.root / 'app', self.env, Path('/synthetic/sdk/flutter'))

    def test_serialization_and_payload_resource_bounds_fail_closed(self):
        raw = json.dumps(release.client_config(self.env)).encode()
        for _ in range(12):
            raw = base64.b64encode(raw)
        for value in (raw, b'[' * 1500 + b'0' + b']' * 1500,
                      b'[' + b','.join([b'0'] * 1100) + b']', b'"' + b'a' * 1048576 + b'"'):
            with self.subTest(length=len(value)):
                with self.assertRaises(AssertionError):
                    release._candidate_private_content(value)
        for raw, kind in ((b'not a font', 'font'), (b'not wasm', 'wasm'), (b'not png', 'png'),
                          (b'\xff', 'text'), (b'# Python source', 'code'), (b'not html', 'html'),
                          (b'{"truncated":', 'json'), (b'{"duplicate":1,"duplicate":2}', 'json')):
            with self.assertRaises((AssertionError, UnicodeError)):
                release._candidate_public_type(raw, kind)

        def oversized():
            path = self.root / 'app/build/web/canvaskit/canvaskit.wasm'
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('wb') as stream:
                stream.truncate(67108865)  # Sparse fixture; must reject before reading.
        with patch.object(release, 'run', side_effect=self.fake_compile(oversized)), redirect_stdout(StringIO()):
            with self.assertRaisesRegex(AssertionError, 'file too large'):
                release.build_candidate(self.root / 'app', self.env, Path('/synthetic/sdk/flutter'))
        self.reset_fixture()

        def oversized_total():
            for stem in ('canvaskit', 'chromium/canvaskit', 'webparagraph/canvaskit', 'skwasm', 'wimp'):
                path = self.root / ('app/build/web/canvaskit/' + stem + '.wasm')
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open('wb') as stream:
                    stream.write(b'\0asm\x01\0\0\0')
                    stream.truncate(67108864)  # Valid header, sparse bounded data.
        with patch.object(release, 'run', side_effect=self.fake_compile(oversized_total)), redirect_stdout(StringIO()):
            with self.assertRaisesRegex(AssertionError, 'total size exceeded'):
                release.build_candidate(self.root / 'app', self.env, Path('/synthetic/sdk/flutter'))

    def test_source_declaration_language_is_closed_and_bounded(self):
        for declaration in ('../lib/', 'lib/', '*alias', '{path: assets/public/}'):
            with self.subTest(declaration=declaration):
                self.declare_public_inputs({}, declarations=(declaration,))
                with self.assertRaises(AssertionError):
                    release._candidate_public_payload(self.root / 'app')
        self.declare_public_inputs({}, declarations=('assets/public/',) * 257)
        with self.assertRaisesRegex(AssertionError, 'declaration count exceeded'):
            release._candidate_public_payload(self.root / 'app')
        self.declare_public_inputs({'assets/public/item' + str(index) + '.txt': 'public data'
                                    for index in range(2049)})
        with self.assertRaisesRegex(AssertionError, 'input count exceeded'):
            release._candidate_public_payload(self.root / 'app')

    def test_production_cli_has_no_candidate_environment_switch_and_workflow_artifacts_are_distinct(self):
        with patch.dict(os.environ, dict(self.env, PICKTEAMS_SOURCE_POLICY='candidate'), clear=True), \
                patch.object(release, 'install_flutter') as install, patch.object(release, 'APP', self.root / 'app'), redirect_stdout(StringIO()):
            with self.assertRaisesRegex(AssertionError, 'Unapproved source differences'):
                release.main()
            install.assert_not_called()
        workflow = (release.APP.parent / '.github/workflows/main.yml').read_text()
        production = workflow.split('- name: Build configured production entrypoint with pinned SDK', 1)[1].split('- name:', 1)[0]
        self.assertIn("if: github.event_name != 'pull_request'", production)
        self.assertIn('python3 tool/build_web_release.py', production)
        candidate = workflow.split('- name: Build NONPROMOTABLE configured PR candidate', 1)[1].split('- name:', 1)[0]
        self.assertIn("if: github.event_name == 'pull_request'", candidate)
        self.assertIn('candidate_main()', candidate)
        self.assertIn('unaccepted-web-candidate-${{ github.event.pull_request.head.sha }}-${{ github.sha }}', workflow)
        self.assertIn('path: app/build/candidate-web/', workflow)


if __name__ == '__main__':
    unittest.main()
