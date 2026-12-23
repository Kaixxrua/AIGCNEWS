"""One operator-requested retry of an exhausted locked dependency build."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import uuid
from pathlib import Path

from local_delivery import SHA, ancestor, git, lock, meta, now
from release_progress import read

GATES = {'backend-tests', 'postgres-integration', 'mcp-go', 'compose-smoke', 'frontend-build'}
GO_STAGE = re.compile(r'^FROM (golang:[a-zA-Z0-9._-]+@sha256:[a-f0-9]{64}) AS build$', re.MULTILINE)
GO_STEP = 'go mod download && go mod verify'
CACHE = 'type=cache,id=aigcnews-go-mod,target=/go/pkg/mod,sharing=locked'
NPM_STEP = 'npm ci --prefer-offline --no-audit --fetch-retries=2 --fetch-timeout=30000 --registry=https://registry.npmjs.org'
NPM_CACHE = 'type=cache,id=aigcnews-npm,target=/root/.npm,sharing=locked'
NODE_STAGE = re.compile(r'^FROM (node:[a-zA-Z0-9._-]+@sha256:[a-f0-9]{64}) AS builder$', re.MULTILINE)
BLOCKERS = re.compile(r'(?i)unable to resolve git version|timeout|timed out|connection reset|temporary failure|unexpected EOF|TLS handshake|502|503|504')
UNSAFE = re.compile(r'(?i)checksum mismatch|EINTEGRITY|SECURITY ERROR|assertion failed|health check failed')


def eligible(config, db, sha, *, component='mcp'):
    """Require exact current validated main and a proven pre-deploy failure."""
    if (component not in ('mcp', 'frontend') or not SHA.fullmatch(sha or '')
            or any(meta(db, kind + '_build_recovery:' + sha) for kind in ('mcp', 'frontend'))):
        return None
    try:
        release = meta(db, 'release')
        validated = meta(db, 'validated_main')
        if (release.get('sha') != sha or release.get('status') != 'failed'
                or release.get('attempt') != 3 or not release.get('finished_at')
                or validated.get('sha') != sha
                or git(config, 'rev-parse', 'refs/heads/main') != sha):
            return None
        root = Path(config['state']).resolve()
        receipt = Path(validated['receipt']).resolve()
        if not receipt.is_relative_to(root):
            return None
        proof = json.loads(receipt.read_text())
        checks = proof.get('checks', [])
        if (proof.get('sha') != sha or proof.get('preflight') or proof.get('status') != 'success'
                or proof.get('cleanup') != 'success' or len(checks) != len(GATES)
                or {c.get('id') for c in checks} != GATES
                or any(c.get('sha') != sha or c.get('conclusion') != 'success' for c in checks)):
            return None
        progress = read(config, sha)
        if (progress.get('stage') != 'build' or progress.get('status') != 'failed'
                or set(progress.get('completed', [])) & {'deploy', 'edge'}):
            return None
        origin = json.loads((Path(config['production']) / '.aigcnews-deploy/state.json').read_text())
        active = origin.get('active_release')
        if (origin.get('in_progress') or not SHA.fullmatch(active or '') or active == sha
                or not ancestor(config, active, sha)):
            return None
        log = root / 'releases' / sha / 'release.log'
        with log.open('rb') as stream:
            stream.seek(0, 2)
            stream.seek(max(0, progress.get('log_offset', 0), stream.tell() - 65536))
            tail = stream.read().decode(errors='replace')
        if UNSAFE.search(tail):
            return None
        if component == 'mcp':
            if GO_STEP not in tail or not BLOCKERS.search(tail):
                return None
        elif (NPM_STEP not in tail or 'frontend/Dockerfile' not in tail
              or not (BLOCKERS.search(tail) or 'Exit handler never called!' in tail)):
            return None
        return release, origin, validated, progress
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError):
        return None


def probe(config, sha):
    """Generate a limited offline stage from pinned base and exact lock files."""
    content = git(config, 'show', sha + ':mcp-go/Dockerfile')
    match = GO_STAGE.search(content)
    if not match or CACHE not in content or GO_STEP not in content:
        raise ValueError('unsupported MCP dependency stage')
    image = match.group(1)
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env['GIT_TERMINAL_PROMPT'] = '0'
    subprocess.run(['docker', 'image', 'inspect', image], check=True, timeout=15,
                   stdout=subprocess.DEVNULL)
    with tempfile.TemporaryDirectory(prefix='mcp-build-recovery-') as name:
        root = Path(name)
        (root / 'mcp-go').mkdir()
        for filename in ('go.mod', 'go.sum'):
            data = subprocess.check_output(
                ['git', '--git-dir', config['bare'], 'show', sha + ':mcp-go/' + filename],
                env=env, timeout=15)
            (root / 'mcp-go' / filename).write_bytes(data)
        (root / 'Dockerfile').write_text(
            f'FROM {image} AS build\nWORKDIR /src\nCOPY mcp-go/go.mod mcp-go/go.sum ./\n'
            'ARG GOPROXY=off\nARG RECOVERY_PROBE_NONCE\n'
            f'RUN --mount={CACHE} test -n "$RECOVERY_PROBE_NONCE" && {GO_STEP}\n')
        subprocess.run(['docker', 'buildx', 'build', '--builder', 'default',
                        '--network', 'none', '--build-arg', 'GOPROXY=off',
                        '--build-arg', 'RECOVERY_PROBE_NONCE=' + uuid.uuid4().hex,
                        '--output=type=cacheonly',
                        '--progress=plain', str(root)], check=True, timeout=180)


def probe_frontend(config, sha):
    """Execute exact locked npm installation with lifecycle scripts, offline."""
    content = git(config, 'show', sha + ':frontend/Dockerfile')
    match = NODE_STAGE.search(content)
    if not match or NPM_CACHE not in content or NPM_STEP not in content:
        raise ValueError('unsupported frontend dependency stage')
    image = match.group(1)
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env['GIT_TERMINAL_PROMPT'] = '0'
    with tempfile.TemporaryDirectory(prefix='frontend-build-recovery-') as name:
        root = Path(name)
        for filename in ('package.json', 'package-lock.json'):
            data = subprocess.check_output(
                ['git', '--git-dir', config['bare'], 'show', sha + ':frontend/' + filename],
                env=env, timeout=15)
            (root / filename).write_bytes(data)
        (root / 'Dockerfile').write_text(
            f'FROM {image} AS builder\nWORKDIR /app\nCOPY package*.json ./\n'
            'ARG RECOVERY_PROBE_NONCE\n'
            f'RUN --mount={NPM_CACHE} test -n "$RECOVERY_PROBE_NONCE" && '
            'npm ci --offline --no-audit --registry=https://registry.npmjs.org\n')
        subprocess.run(['docker', 'buildx', 'build', '--builder', 'default',
                        '--network', 'none',
                        '--build-arg', 'RECOVERY_PROBE_NONCE=' + uuid.uuid4().hex,
                        '--output=type=cacheonly', '--progress=plain', str(root)],
                       check=True, timeout=180)


def request(config, db, sha, *, component='mcp', check=None):
    """Caller holds release lock. Atomically admit exactly one extra attempt."""
    evidence = eligible(config, db, sha, component=component)
    if evidence is None:
        return False
    try:
        (check or (probe if component == 'mcp' else probe_frontend))(config, sha)
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError):
        return False
    with lock(config, 'landing', wait=True):
        if eligible(config, db, sha, component=component) != evidence:
            return False
        release, origin, validated, progress = evidence
        queued = {**release, 'status': 'retrying', 'retry_at': 0,
                  'recovery_stage': component + '-build', 'reason': 'verified offline ' + component + ' dependency cache'}
        record = {'sha': sha, 'requested_at': now(), 'prior_attempt': release['attempt'],
                  'prior_finished_at': release['finished_at'], 'ci_receipt': validated['receipt'],
                  'prior_origin': origin['active_release'], 'progress': progress,
                  'check': 'default-builder offline locked ' + component + ' dependency install'}
        with db:
            db.executemany('INSERT OR REPLACE INTO metadata VALUES(?,?)',
                           [(component + '_build_recovery:' + sha, json.dumps(record)),
                            ('release', json.dumps(queued))])
    return True
