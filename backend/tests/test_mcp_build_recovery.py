"""Exact-SHA recovery after a failed pre-deployment MCP build."""
import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / 'scripts/ci'))
import mcp_build_recovery as r
from local_delivery import meta


@pytest.fixture
def setup(tmp_path, monkeypatch):
    sha = 'a' * 40
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT)')
    c = {'state': str(tmp_path / 'state'), 'production': str(tmp_path / 'prod')}
    root = Path(c['state'])
    receipt = root / 'integrations/1/ci.json'
    receipt.parent.mkdir(parents=True)
    receipt.write_text(json.dumps({
        'sha': sha, 'status': 'success', 'cleanup': 'success',
        'checks': [{'id': gate, 'sha': sha, 'conclusion': 'success'} for gate in r.GATES],
    }))
    control = Path(c['production']) / '.aigcnews-deploy'
    control.mkdir(parents=True)
    (control / 'state.json').write_text(json.dumps({'active_release': 'b' * 40, 'in_progress': None}))
    release = {'sha': sha, 'status': 'failed', 'attempt': 3, 'finished_at': 'fixed'}
    meta(db, 'release', release)
    meta(db, 'validated_main', {'sha': sha, 'receipt': str(receipt)})
    log = root / 'releases' / sha / 'release.log'
    log.parent.mkdir(parents=True)
    log.write_text('go mod download && go mod verify\nunable to resolve git version')
    (log.parent / 'progress.json').write_text(json.dumps(
        {'sha': sha, 'stage': 'build', 'status': 'failed', 'completed': [], 'log_offset': 0}))
    monkeypatch.setattr(r, 'git', lambda *args: sha)
    monkeypatch.setattr(r, 'ancestor', lambda *args: True)
    return c, db, sha, receipt, log, control


def test_valid_request_queues_one_extra_attempt(setup):
    c, db, sha, *_ = setup
    calls = []
    assert r.request(c, db, sha, check=lambda *args: calls.append(args))
    assert len(calls) == 1
    assert meta(db, 'release')['status'] == 'retrying'
    assert meta(db, 'release')['attempt'] == 3
    assert meta(db, 'release')['recovery_stage'] == 'mcp-build'
    assert meta(db, 'mcp_build_recovery:' + sha)['prior_attempt'] == 3
    meta(db, 'release', {'sha': sha, 'status': 'failed', 'attempt': 3, 'finished_at': 'next'})
    assert not r.request(c, db, sha, check=lambda *args: pytest.fail('budget exhausted'))


@pytest.mark.parametrize('case', [
    'bad_sha', 'wrong_main', 'wrong_candidate', 'bad_receipt', 'preflight', 'missing_gate',
    'deploy_stage', 'deploy_completed', 'in_progress', 'active_sha', 'bad_origin',
    'not_dependency_failure', 'checksum', 'not_exhausted', 'already_retrying',
])
def test_reject_unsafe_request(setup, monkeypatch, case):
    c, db, sha, receipt, log, control = setup
    if case == 'bad_sha':
        sha = '../bad'
    elif case == 'wrong_main':
        monkeypatch.setattr(r, 'git', lambda *args: 'c' * 40)
    elif case == 'wrong_candidate':
        meta(db, 'validated_main', {'sha': 'c' * 40})
    elif case in ('bad_receipt', 'preflight', 'missing_gate'):
        value = json.loads(receipt.read_text())
        if case == 'bad_receipt':
            value['checks'][0]['conclusion'] = 'failure'
        elif case == 'preflight':
            value['preflight'] = True
        else:
            value['checks'].pop()
        receipt.write_text(json.dumps(value))
    elif case in ('deploy_stage', 'deploy_completed'):
        progress = log.parent / 'progress.json'
        value = json.loads(progress.read_text())
        if case == 'deploy_stage':
            value['stage'] = 'deploy'
        else:
            value['completed'] = ['build', 'deploy']
        progress.write_text(json.dumps(value))
    elif case in ('in_progress', 'active_sha'):
        origin = {'active_release': sha if case == 'active_sha' else 'b' * 40,
                  'in_progress': case == 'in_progress'}
        (control / 'state.json').write_text(json.dumps(origin))
    elif case == 'bad_origin':
        monkeypatch.setattr(r, 'ancestor', lambda *args: False)
    elif case == 'not_dependency_failure':
        log.write_text('compiler failed: timeout')
    elif case == 'checksum':
        log.write_text('go mod download && go mod verify\nchecksum mismatch\nconnection reset')
    elif case in ('not_exhausted', 'already_retrying'):
        value = meta(db, 'release')
        if case == 'not_exhausted':
            value['attempt'] = 2
        else:
            value['status'] = 'retrying'
        meta(db, 'release', value)
    assert not r.request(c, db, sha, check=lambda *args: pytest.fail('unsafe probe'))
    assert not meta(db, 'mcp_build_recovery:' + sha)


def test_probe_failure_leaves_terminal_state(setup):
    c, db, sha, *_ = setup
    def failed(*args):
        raise TimeoutError('cache incomplete')
    assert not r.request(c, db, sha, check=failed)
    assert meta(db, 'release')['status'] == 'failed'
    assert not meta(db, 'mcp_build_recovery:' + sha)


def test_origin_changes_during_probe(setup):
    c, db, sha, _, _, control = setup
    def changed(*args):
        (control / 'state.json').write_text(json.dumps({'active_release': 'c' * 40}))
    assert not r.request(c, db, sha, check=changed)
    assert meta(db, 'release')['status'] == 'failed'


def test_probe_uses_same_cache_and_fresh_offline_step(monkeypatch):
    digest = 'a' * 64
    content = f'FROM golang:1.26-alpine@sha256:{digest} AS build\nRUN --mount={r.CACHE} {r.GO_STEP}'
    monkeypatch.setattr(r, 'git', lambda *args: content)
    monkeypatch.setattr(r.subprocess, 'check_output', lambda *args, **kwargs: b'locked\n')
    calls = []
    def run(args, **kwargs):
        if 'buildx' not in args:
            return
        folder = Path(args[-1])
        assert (folder / 'mcp-go/go.mod').read_bytes() == b'locked\n'
        dockerfile = (folder / 'Dockerfile').read_text()
        assert r.CACHE in dockerfile and r.GO_STEP in dockerfile
        assert '--network' in args and args[args.index('--network')+1] == 'none'
        assert 'GOPROXY=off' in args and '--no-cache' not in args
        calls.append(next(arg for arg in args if arg.startswith('RECOVERY_PROBE_NONCE=')))
    monkeypatch.setattr(r.subprocess, 'run', run)
    r.probe({'bare': '/fake'}, 'b' * 40)
    r.probe({'bare': '/fake'}, 'b' * 40)
    assert len(calls) == 2 and calls[0] != calls[1]

def test_frontend_recovery_requires_its_own_failure_and_budget(setup):
    c, db, sha, _, log, _ = setup
    assert not r.request(c, db, sha, component='frontend',
                         check=lambda *args: pytest.fail('wrong component'))
    log.write_text(r.NPM_STEP + '\nExit handler never called!\nfrontend/Dockerfile')
    assert not r.request(c, db, sha, check=lambda *args: pytest.fail('wrong component'))
    assert r.request(c, db, sha, component='frontend', check=lambda *args: None)
    assert meta(db, 'release')['recovery_stage'] == 'frontend-build'
    assert meta(db, 'frontend_build_recovery:' + sha)['prior_attempt'] == 3
    meta(db, 'release', {'sha': sha, 'status': 'failed', 'attempt': 3, 'finished_at': 'again'})
    log.write_text(r.GO_STEP + '\nunable to resolve git version')
    assert not r.request(c, db, sha, check=lambda *args: pytest.fail('shared budget exhausted'))


def test_frontend_integrity_failure_never_recovers(setup):
    c, db, sha, _, log, _ = setup
    log.write_text(r.NPM_STEP + '\nExit handler never called!\nfrontend/Dockerfile\nEINTEGRITY')
    assert not r.request(c, db, sha, component='frontend',
                         check=lambda *args: pytest.fail('integrity failure'))


def test_frontend_probe_preserves_lock_and_cache(monkeypatch):
    digest = 'a' * 64
    content = f'FROM node:22-alpine@sha256:{digest} AS builder\nRUN --mount={r.NPM_CACHE} {r.NPM_STEP}'
    monkeypatch.setattr(r, 'git', lambda *args: content)
    monkeypatch.setattr(r.subprocess, 'check_output', lambda *args, **kwargs: b'locked\n')
    calls = []
    def run(args, **kwargs):
        if 'buildx' not in args:
            return
        folder = Path(args[-1])
        assert (folder / 'package-lock.json').read_bytes() == b'locked\n'
        dockerfile = (folder / 'Dockerfile').read_text()
        assert r.NPM_CACHE in dockerfile and 'npm ci --offline' in dockerfile
        assert '--ignore-scripts' not in dockerfile
        assert args[args.index('--network')+1] == 'none' and '--no-cache' not in args
        calls.append(next(arg for arg in args if arg.startswith('RECOVERY_PROBE_NONCE=')))
    monkeypatch.setattr(r.subprocess, 'run', run)
    r.probe_frontend({'bare': '/fake'}, 'b' * 40)
    r.probe_frontend({'bare': '/fake'}, 'b' * 40)
    assert len(calls) == 2 and calls[0] != calls[1]
