"""Offline synthetic provider tests. These do not prove a hosted build."""
from contextlib import redirect_stdout
from email.message import Message
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
from urllib.error import URLError
from urllib.parse import parse_qs, urlparse

import build_web_release as release
import build_web_vercel as vercel
import release_contract as contract
import test_build_web_release as fixtures


class VercelTargetTest(unittest.TestCase):
    git = fixtures.CandidatePolicyTest.git
    sha = fixtures.CandidatePolicyTest.sha
    put = fixtures.CandidatePolicyTest.put
    commit = fixtures.CandidatePolicyTest.commit
    reset_fixture = fixtures.CandidatePolicyTest.reset_fixture
    fake_compile = fixtures.CandidatePolicyTest.fake_compile

    def setUp(self):
        network = patch.object(vercel, 'build_opener')
        self.opener = network.start()
        self.addCleanup(network.stop)
        fixtures.CandidatePolicyTest.setUp(self)
        self.git('checkout', '-q', '--detach', self.head)
        self.checkout = self.head
        self.env.update(VERCEL='1', VERCEL_ENV='preview', VERCEL_TARGET_ENV='preview',
                        VERCEL_GIT_PROVIDER='github', VERCEL_GIT_REPO_OWNER='Netherman2440',
                        VERCEL_GIT_REPO_SLUG='pickteams', VERCEL_GIT_COMMIT_SHA=self.head,
                        VERCEL_GIT_COMMIT_REF='feature/synthetic', VERCEL_GIT_PULL_REQUEST_ID='90',
                        PICKTEAMS_PREVIEW_SUPABASE_URL=fixtures.config()['SUPABASE_URL'],
                        PICKTEAMS_PREVIEW_SUPABASE_ANON_KEY=fixtures.config()['SUPABASE_ANON_KEY'])
        self.github_response()

    def pull(self):
        repo = {'full_name': release.CANDIDATE_REPOSITORY, 'fork': False}
        return {'state': 'open', 'number': 90,
                'url': 'https://api.github.com/repos/Netherman2440/pickteams/pulls/90',
                'merged_at': None, 'closed_at': None,
                'head': {'ref': self.env['VERCEL_GIT_COMMIT_REF'], 'sha': self.head, 'repo': repo},
                'base': {'ref': 'main', 'sha': self.base, 'repo': dict(repo)}}

    def github_response(self, pulls=None, *, raw=None, status=200, headers=None, redirected=False):
        raw = json.dumps([self.pull()] if pulls is None else pulls).encode() if raw is None else raw

        def respond(request, timeout):
            self.assertEqual(timeout, 20)
            response = BytesIO(raw)
            response.status = status
            response.geturl = lambda: 'https://untrusted.invalid/' if redirected else request.full_url
            response.headers = Message()
            response.headers['Content-Type'] = 'application/json'
            for name, value in (headers or {}).items():
                if name in response.headers:
                    response.headers.replace_header(name, value)
                else:
                    response.headers.add_header(name, value)
            return response
        self.opener.return_value.open.side_effect = respond

    def check(self, env=None, stage='before-sdk'):
        with redirect_stdout(StringIO()):
            return vercel.VercelPreviewSource(self.root, self.env if env is None else env).verify_stage(self.root, stage)

    def build(self, env=None, extra=None):
        env = self.env if env is None else env
        with patch.dict(os.environ, env, clear=True), \
                patch.object(release, 'install_flutter', return_value=Path('/synthetic/sdk/flutter')), \
                patch.object(release, 'run', side_effect=self.fake_compile(extra)), \
                redirect_stdout(StringIO()):
            return vercel.build_vercel(self.root / 'app', env)

    def test_present_absent_empty_provider_id_requires_one_exact_open_pr(self):
        for pr in ('90', '', None):
            self.reset_fixture()
            self.opener.reset_mock()
            env = dict(self.env)
            if pr is None:
                del env['VERCEL_GIT_PULL_REQUEST_ID']
            else:
                env['VERCEL_GIT_PULL_REQUEST_ID'] = pr
            manifest = self.build(env)
            self.assertEqual(manifest['source']['pullRequest'], 90)
            self.assertEqual(manifest['source']['pullRequestAuthority'], 'github-open-pr')
            self.assertEqual(manifest['source']['baseCommit'], self.base)
            self.assertEqual(manifest['source']['checkoutCommit'], self.head)
            self.assertIs(manifest['productionAccepted'], False)
            self.assertIs(manifest['promotable'], False)
            self.opener.return_value.open.assert_called_once()
            request = self.opener.return_value.open.call_args.args[0]
            parsed = urlparse(request.full_url)
            self.assertEqual((parsed.scheme, parsed.netloc, parsed.path),
                             ('https', 'api.github.com', '/repos/Netherman2440/pickteams/pulls'))
            self.assertEqual(parse_qs(parsed.query), {'state': ['open'], 'head': ['Netherman2440:feature/synthetic'],
                                                    'base': ['main'], 'per_page': ['2']})
            self.assertEqual(request.get_method(), 'GET')
            self.assertIsNone(request.get_header('Authorization'))
            self.assertIsInstance(self.opener.call_args.args[0], vercel._NoRedirect)

    def test_unverified_or_conflicting_provider_id_cannot_authorize_preview(self):
        self.opener.return_value.open.side_effect = URLError('offline')
        with self.assertRaisesRegex(AssertionError, 'GitHub PR evidence unavailable'):
            self.check()
        self.github_response()
        with self.assertRaisesRegex(AssertionError, 'Vercel/GitHub PR mismatch'):
            self.check(dict(self.env, VERCEL_GIT_PULL_REQUEST_ID='82'))

    def test_github_response_fails_closed(self):
        for pulls in ([], [self.pull(), self.pull()], {}, [None]):
            self.github_response(pulls)
            with self.subTest(pulls=pulls), self.assertRaises(AssertionError):
                self.check()
        for raw in (b'invalid', b'[{"state":"open","state":"closed"}]', b'[NaN]', b' ' * 1048577):
            self.github_response(raw=raw)
            with self.subTest(raw_size=len(raw)), self.assertRaises(AssertionError):
                self.check()
        for options in ({'status': 403}, {'status': 429}, {'status': 500}, {'redirected': True},
                        {'headers': {'Link': '<https://api.github.com/next>; rel="next"'}},
                        {'headers': {'Content-Type': 'text/html'}}):
            self.github_response(**options)
            with self.subTest(options=options), self.assertRaises(AssertionError):
                self.check()
        for error in (URLError('do not echo private response'), TimeoutError('do not echo private response')):
            self.opener.return_value.open.side_effect = error
            with self.assertRaisesRegex(AssertionError, '^GitHub PR evidence unavailable or invalid$'):
                self.check()
        self.assertIsNone(vercel._NoRedirect().redirect_request(None, None, 302, '', {}, 'https://other.invalid'))

    def test_github_requires_exact_head_repository_and_trusted_main_base(self):
        for side, key, value in (
            ('pr', 'state', 'closed'), ('pr', 'number', True), ('pr', 'number', 0),
            ('pr', 'url', 'https://api.github.com/repos/other/repo/pulls/90'),
            ('pr', 'merged_at', '2026-01-01'), ('pr', 'closed_at', '2026-01-01'),
            ('head', 'ref', 'other'), ('head', 'sha', self.base), ('head', 'repo', None),
            ('head', 'repo', {'full_name': release.CANDIDATE_REPOSITORY, 'fork': True}),
            ('base', 'repo', {'full_name': 'other/repo', 'fork': False}),
            ('base', 'repo', {'full_name': release.CANDIDATE_REPOSITORY, 'fork': True}),
            ('base', 'ref', 'other'), ('base', 'sha', 'invalid'), ('base', 'sha', 'a' * 40),
        ):
            pr = self.pull()
            (pr if side == 'pr' else pr[side])[key] = value
            self.github_response([pr])
            with self.subTest(side=side, key=key), self.assertRaises((AssertionError, subprocess.CalledProcessError)):
                self.check()

    def test_invalid_provider_context_fails_before_sdk(self):
        for key in ('VERCEL', 'VERCEL_ENV', 'VERCEL_TARGET_ENV', 'VERCEL_GIT_PROVIDER',
                    'VERCEL_GIT_REPO_OWNER', 'VERCEL_GIT_REPO_SLUG', 'VERCEL_GIT_COMMIT_SHA',
                    'VERCEL_GIT_COMMIT_REF'):
            for value in (None, '', 'unknown'):
                env = dict(self.env)
                if value is None:
                    del env[key]
                else:
                    env[key] = 'bad branch' if key == 'VERCEL_GIT_COMMIT_REF' and value == 'unknown' else value
                with self.subTest(key=key, value=value), patch.object(release, 'install_flutter') as sdk:
                    with self.assertRaises((AssertionError, subprocess.CalledProcessError)):
                        vercel.build_vercel(self.root / 'app', env)
                    sdk.assert_not_called()
        for value in ('unknown', '0', '90\n', ' 90', '90 ', '-1', '1.0', None, True, 90):
            with self.subTest(pr=value), patch.object(release, 'install_flutter') as sdk:
                with self.assertRaisesRegex(AssertionError, 'Malformed Vercel PR ID'):
                    vercel.build_vercel(self.root / 'app', dict(self.env, VERCEL_GIT_PULL_REQUEST_ID=value))
                sdk.assert_not_called()
        for changes in ({'VERCEL_ENV': 'production'}, {'VERCEL_TARGET_ENV': 'production'},
                        {'VERCEL_GIT_COMMIT_SHA': self.base}, {'VERCEL_GIT_COMMIT_REF': 'main'}):
            with self.assertRaises(AssertionError):
                self.check(dict(self.env, **changes))

    def test_preview_configuration_never_falls_back_to_production(self):
        for key in ('PICKTEAMS_PREVIEW_SUPABASE_URL', 'PICKTEAMS_PREVIEW_SUPABASE_ANON_KEY'):
            env = dict(self.env)
            del env[key]
            with patch.object(release, 'install_flutter') as sdk:
                with self.assertRaisesRegex(ValueError, 'Missing build environment'):
                    vercel.build_vercel(self.root / 'app', env)
                sdk.assert_not_called()
        env = dict(self.env, SUPABASE_URL='production-must-not-be-used', SUPABASE_ANON_KEY='production-must-not-be-used')
        self.assertEqual(release.client_config(vercel.preview_config(env)), release.client_config(fixtures.config()))
        for value in ('sb_secret_rejected', 'invalid'):
            with self.assertRaisesRegex(ValueError, 'never a server key'):
                vercel.preview_config(dict(self.env, PICKTEAMS_PREVIEW_SUPABASE_ANON_KEY=value))

    def test_preview_payload_is_audited_hash_bound_and_never_a_release(self):
        manifest = self.build()
        output = self.root / 'app/build/vercel-web'
        self.assertEqual(json.loads((output / 'preview.json').read_bytes()), manifest)
        self.assertEqual(json.loads((self.root / 'app/build/candidate-web/candidate.json').read_bytes()), manifest)
        actual = {'web/' + path.relative_to(output).as_posix(): release.hashlib.sha256(path.read_bytes()).hexdigest()
                  for path in output.rglob('*') if path.is_file() and path.name != 'preview.json'}
        self.assertEqual(actual, manifest['files'])
        self.assertTrue((output / 'main.dart.js').is_file())
        self.assertFalse(list((self.root / 'app/build').rglob('release.json')))
        self.assertFalse((self.root / 'app/build/web').exists())
        self.assertFalse(self.config_path.exists())
        with self.assertRaises(KeyError):
            contract.validate_metadata(manifest)
        with self.assertRaisesRegex(AssertionError, 'Stale Vercel output'):
            vercel.build_vercel(self.root / 'app', self.env)
        for name, raw in (('release.json', '{}'), ('main.dart.js', '-----BEGIN PRIVATE KEY-----'),
                          ('leak.json', json.dumps(fixtures.config()))):
            self.reset_fixture()
            with self.subTest(name=name), self.assertRaises(AssertionError):
                self.build(extra=lambda: self.put('app/build/web/' + name, raw))
            self.assertFalse((self.root / 'app/build/vercel-web').exists())
            self.assertFalse(self.config_path.exists())

    def test_exact_worktree_index_origin_modes_and_full_history_guards_remain(self):
        self.git('update-index', '--assume-unchanged', 'app/lib/main.dart')
        self.put('app/lib/main.dart', 'hidden mutation')
        with self.assertRaisesRegex(AssertionError, 'Source byte mutation'):
            self.check()
        self.git('update-index', '--no-assume-unchanged', 'app/lib/main.dart')
        self.reset_fixture()
        self.put('app/lib/main.dart', 'staged mutation')
        self.git('add', 'app/lib/main.dart')
        with self.assertRaisesRegex(AssertionError, 'Staged source mutation'):
            self.check()
        self.reset_fixture()
        self.git('config', 'core.fileMode', 'false')
        (self.root / 'app/lib/main.dart').chmod(0o755)
        with self.assertRaisesRegex(AssertionError, 'Source mode mutation'):
            self.check()
        self.reset_fixture()
        (self.root / 'app/lib/main.dart').chmod(0o644)
        self.git('remote', 'set-url', 'origin', 'https://untrusted.invalid/repo')
        with self.assertRaisesRegex(AssertionError, 'Unexpected source origin'):
            self.check()
        self.git('remote', 'remove', 'origin')
        self.assertEqual(self.check(), self.head)
        self.put('.git/shallow', self.base + '\n')
        with self.assertRaisesRegex(AssertionError, 'Preview requires complete history'):
            self.check()

    def test_production_and_native_deny_feature_before_sdk_but_accepted_fixture_builds(self):
        for strict in (contract.verify_source_history, contract.verify_source, fixtures.native.verify_source):
            with self.assertRaisesRegex(AssertionError, 'Unapproved source differences'):
                strict(self.root)
        env = dict(self.env, VERCEL_ENV='production', VERCEL_TARGET_ENV='production',
                   VERCEL_GIT_COMMIT_REF='main', VERCEL_GIT_PULL_REQUEST_ID='')
        with patch.dict(os.environ, env, clear=True), patch.object(release, 'install_flutter') as sdk:
            with redirect_stdout(StringIO()), self.assertRaisesRegex(AssertionError, 'Unapproved source differences'):
                vercel.build_vercel(self.root / 'app', env)
            sdk.assert_not_called()
        self.git('checkout', '-q', '--detach', self.base)
        env['VERCEL_GIT_COMMIT_SHA'] = self.base
        self.opener.reset_mock()
        manifest = self.build(env)
        output = self.root / 'app/build/vercel-web'
        self.assertEqual(manifest['commit'], self.base)
        self.assertEqual(json.loads((output / 'release.json').read_bytes()), manifest)
        self.assertFalse((output / 'preview.json').exists())
        self.opener.assert_not_called()

    def test_source_change_during_compile_cannot_publish(self):
        for production in (False, True):
            self.reset_fixture()
            env = dict(self.env)
            if production:
                self.git('checkout', '-q', '--detach', self.base)
                env.update(VERCEL_ENV='production', VERCEL_TARGET_ENV='production',
                           VERCEL_GIT_COMMIT_REF='main', VERCEL_GIT_PULL_REQUEST_ID='',
                           VERCEL_GIT_COMMIT_SHA=self.base)
            with self.subTest(production=production), self.assertRaises(AssertionError):
                self.build(env, extra=lambda: self.git('checkout', '-q', '--detach', self.head if production else self.base))
            self.assertFalse((self.root / 'app/build/vercel-web').exists())

    def test_preview_keeps_exact_provider_control_projection(self):
        app = json.loads(self.git('show', 'HEAD:app/vercel.json'))
        self.env.update(VERCEL_PROJECT_ID='prj_SYNTHETIC', VERCEL_ORG_ID='team_SYNTHETIC')
        metadata = {'projectId': 'prj_SYNTHETIC', 'orgId': 'team_SYNTHETIC', 'settings': {
            'createdAt': 1, 'framework': app['framework'], 'installCommand': app['installCommand'],
            'buildCommand': app['buildCommand'], 'outputDirectory': app['outputDirectory'],
            'devCommand': None, 'rootDirectory': 'app', 'nodeVersion': None}}
        self.put('vercel.json', json.dumps(app))
        self.put('.vercel/project.json', json.dumps(metadata))
        for stage in ('before-sdk', 'after-sdk-before-pub-get',
                      'after-pub-get-and-checked-analysis-restore',
                      'after-compiler-and-checked-analysis-restore'):
            self.assertEqual(self.check(stage=stage), self.head)
        metadata['settings']['buildCommand'] = 'untrusted command'
        self.put('.vercel/project.json', json.dumps(metadata))
        with self.assertRaisesRegex(AssertionError, 'Project control mismatch'):
            self.check()

    def test_checked_configs_route_both_roots_to_same_isolated_output(self):
        for root, command in ((release.APP.parent, 'python3 app/tool/build_web_vercel.py'),
                              (release.APP, 'python3 tool/build_web_vercel.py')):
            data = json.loads((root / 'vercel.json').read_text())
            self.assertEqual(data['buildCommand'], command)
            self.assertTrue((root / command.split()[1]).is_file())
            self.assertEqual((root / data['outputDirectory']).resolve(), release.APP / 'build/vercel-web')
            self.assertEqual(data['installCommand'], '')
            self.assertIsNone(data['framework'])
            for name in ('preview', 'release'):
                self.assertIn({'source': '/' + name + '.json', 'headers': [{'key': 'Cache-Control', 'value': 'no-store'}]}, data['headers'])
