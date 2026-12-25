#!/usr/bin/env python3
"""Retry only proven transient build failures in the original GitHub Actions run."""
import argparse
import json
import os
import re
import subprocess
import time

WORKFLOWS = {'.github/workflows/follow-upstream-releases.yml',
             '.github/workflows/sync-build-release.yml'}
MAX_ATTEMPTS = 5  # Includes the initial run and any manual reruns.
NO_RUNNER = 'The job was not acquired by Runner of type hosted even after multiple attempts'
MAVEN_LIMIT = re.compile(
    r"Could not (?:GET|HEAD) 'https://repo\.maven\.apache\.org/maven2/[^'\r\n]+"
    r"'\. Received status code 429 from server"
)


def eligible(run, repo, attempt):
    return (run['status'] == 'completed' and run['conclusion'] == 'failure'
            and run['run_attempt'] == attempt and 1 <= attempt < MAX_ATTEMPTS
            and run['path'] in WORKFLOWS and run['head_branch'] == 'main'
            and (run.get('head_repository') or {}).get('full_name') == repo
            and run['event'] in ('schedule', 'workflow_dispatch'))


def reason(job, api):
    name = job['name'].rsplit(' / ', 1)[-1]
    if not name.startswith(('Build ', 'Package and sign macOS ', 'Sign and notarize macOS ', 'Sign Android APKs')):
        return None
    if not job.get('runner_id') and not job.get('steps'):
        annotations = json.loads(api(f"check-runs/{job['id']}/annotations"))
        if any(a['annotation_level'] == 'failure' and NO_RUNNER in a['message']
               for a in annotations):
            return 'hosted runner unavailable'
    if job['conclusion'] == 'failure' and name.startswith('Build android '):
        failed = [s['name'] for s in job['steps'] if s['conclusion'] == 'failure']
        if failed == ['Build Bettbox (Android, macOS, Linux)']:
            # Ignore 429s from earlier local attempts when the final error changed.
            log = api(f"actions/jobs/{job['id']}/logs")
            final = log.rsplit('Transient Android dependency download failure, retrying after', 1)[-1]
            _, marker, cause = final.rpartition('* What went wrong:')
            if marker and MAVEN_LIMIT.search(cause.split('* Try:', 1)[0]):
                return 'Maven Central HTTP 429'
    return None


def retry(repo, run_id, attempt, api, apply=False, delay=0):
    path = f'actions/runs/{run_id}'
    run = json.loads(api(path))
    if not eligible(run, repo, attempt):
        print('Ineligible run, stale attempt or retry limit reached.')
        return False
    pages = json.loads(api(f'{path}/jobs?filter=latest&per_page=100', '--paginate', '--slurp'))
    jobs = [job for page in pages for job in page['jobs']]
    if not jobs or len(jobs) != pages[0]['total_count']:
        raise RuntimeError('Incomplete job list')
    count = 0
    for job in jobs:
        if job['conclusion'] in ('success', 'skipped', 'neutral'):
            continue
        why = reason(job, api) if job['conclusion'] in ('failure', 'cancelled') else None
        if not why:
            print(f"Job {job['id']} has no approved transient cause. Stopping.")
            return False
        print(f"Job {job['id']}: {why}")
        count += 1
    if not count:
        return False
    if apply:
        # Give a constrained macOS runner pool time to recover before asking again.
        time.sleep(delay)
        # A manual retry might have started while waiting or inspecting logs.
        if not eligible(json.loads(api(path)), repo, attempt):
            return False
        api(f'{path}/rerun-failed-jobs', '--method', 'POST')
        print(f'Requested attempt {attempt + 1} for run {run_id}.')
    else:
        print(f'Dry run: {count} eligible jobs, no request sent.')
    return True


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_id', type=int)
    parser.add_argument('attempt', type=int)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--delay', type=int, default=0, help='seconds to wait before rerunning')
    args = parser.parse_args()
    repository = os.environ['GITHUB_REPOSITORY']

    def github(path, *options):
        return subprocess.check_output(
            ['gh', 'api', f'repos/{repository}/{path}', *options],
            encoding='utf-8', errors='replace', timeout=90)

    retry(repository, args.run_id, args.attempt, github, args.apply, max(0, min(args.delay, 1200)))
