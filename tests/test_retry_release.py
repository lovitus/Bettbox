"""Exercise the release recovery policy without a GitHub token."""
import json
import unittest
from unittest.mock import Mock

from scripts.retry_release import NO_RUNNER, retry


class RetryReleaseTest(unittest.TestCase):
    def setUp(self):
        self.run = dict(status='completed', conclusion='failure', run_attempt=1,
                        path='.github/workflows/follow-upstream-releases.yml',
                        head_branch='main', head_repository={'full_name': 'org/repo'},
                        event='schedule')
        self.android = dict(id=1, name='v1 / Build android arm slim', conclusion='failure',
                            runner_id=1, steps=[dict(name='Build Bettbox (Android, macOS, Linux)',
                                                     conclusion='failure')])
        self.mac = dict(id=2, name='v1 / Build macos arm64 slim', conclusion='cancelled',
                        runner_id=0, steps=[])
        self.log = ("* What went wrong:\nCould not HEAD 'https://repo.maven.apache.org/"
                    "maven2/x.jar'. Received status code 429 from server\n* Try:")
        self.annotations = [dict(annotation_level='failure', message=NO_RUNNER)]
        self.jobs = [self.android, self.mac, dict(conclusion='success'), dict(conclusion='skipped')]
        self.api = Mock(side_effect=self.respond)

    def respond(self, path, *args):
        if path == 'actions/runs/42':
            return json.dumps(self.run)
        if path.endswith('/jobs?filter=latest&per_page=100'):
            return json.dumps([dict(total_count=len(self.jobs), jobs=page)
                               for page in (self.jobs[:1], self.jobs[1:])])
        if path == 'actions/jobs/1/logs':
            return self.log
        if path == 'check-runs/2/annotations':
            return json.dumps(self.annotations)
        if path == 'check-runs/3/annotations':
            return json.dumps(self.annotations)
        if path == 'actions/runs/42/rerun-failed-jobs' and args == ('--method', 'POST'):
            return ''
        self.fail(path)

    def check(self, expected=False, apply=True, attempt=1):
        self.api.reset_mock()
        self.assertEqual(retry('org/repo', 42, attempt, self.api, apply), expected)
        posts = [args for args, _ in self.api.call_args_list if 'POST' in args]
        self.assertEqual(len(posts), int(expected and apply))

    def test_mixed_transient_jobs(self):
        self.check(True, apply=False)
        self.check(True)
        self.run.update(run_attempt=2, event='workflow_dispatch',
                        path='.github/workflows/sync-build-release.yml')
        self.check(True, attempt=2)

    def test_signing_runner_unavailable(self):
        for job_name in (
            'v1 / Build and sign macOS DMGs',
            'v1 / Package and sign macOS arm64 slim',
            'v1 / Sign and notarize macOS arm64 slim',
            'v1 / Sign Android APKs',
        ):
            with self.subTest(job_name=job_name):
                self.jobs[:] = [dict(id=2, name=job_name,
                                     conclusion='cancelled', runner_id=0, steps=[])]
                self.check(True)
                self.jobs[0]['conclusion'] = 'failure'
                self.jobs[0].update(runner_id=1, steps=[dict(name='Sign', conclusion='failure')])
                self.check()

    def test_manual_cancellation(self):
        self.annotations = []
        self.check()

    def test_signing_failure_prevents_whole_retry(self):
        self.jobs.append(dict(
            id=3, name='Sign Android APKs', conclusion='failure',
            runner_id=1, steps=[dict(name='Sign and verify all Android APKs', conclusion='failure')],
        ))
        self.check()

    def test_last_failure_wins(self):
        self.log += 'Transient Android dependency download failure, retrying after 180s'
        self.log += '\n* What went wrong:\nCompilation failed'
        self.check()

    def test_wrong_host_or_code(self):
        original = self.log
        self.log = original.replace('429', '403')
        self.check()
        self.log = original.replace('repo.maven.apache.org', 'example.org')
        self.check()

    def test_ineligible_runs(self):
        for change in [dict(head_branch='dev'), dict(head_repository=None),
                       dict(event='pull_request'), dict(conclusion='cancelled'),
                       dict(status='in_progress'), dict(run_attempt=2), dict(path='other')]:
            original = self.run
            self.run = dict(original, **change)
            self.check()
            self.api.assert_called_once_with('actions/runs/42')
            self.run = original
        self.run.update(run_attempt=5)
        self.check(attempt=5)

    def test_manual_rerun_during_inspection(self):
        def changed(path, *args):
            if path.endswith('/logs'):
                self.run.update(run_attempt=2)
            return self.respond(path, *args)
        self.api.side_effect = changed
        self.check()
