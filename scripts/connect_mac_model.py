#!/usr/bin/env python3
"""Connect a running Mac model gateway to an already deployed staging release."""

import argparse
import json
import re
import shlex
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from mac_model import CONFIG, endpoint

# Credentials travel through SSH stdin, never through arguments, shell history or logs.
REMOTE = r"""
import datetime, fcntl, json, os, pathlib, re, subprocess, sys
os.umask(0o077)
data = json.load(sys.stdin)
root = pathlib.Path('/opt/ai-household')
os.chdir(root)
with (root / 'deployment.lock').open('a') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    sha = (root / 'current').read_text().strip()
    assert re.fullmatch(r'[0-9a-f]{40}', sha), 'Invalid release receipt'
    release = root / 'releases' / sha
    assert 'AI_LOCAL_REMOTE_ORIGIN' in (release / 'compose.yaml').read_text(), 'Deploy the gateway-compatible release first'
    env = root / '.env'
    original = env.read_bytes()
    stat = env.stat()
    updates = {
        'AI_LOCAL_BASE_URL': data['origin'] + '/v1',
        'AI_LOCAL_REMOTE_ORIGIN': data['origin'],
        'AI_LOCAL_API_KEY': data['token'],
        'AI_LOCAL_MODELS': data['model'],
    }
    lines = [line for line in original.decode().splitlines()
             if line.strip().split('=', 1)[0].removeprefix('export ').strip() not in updates]
    candidate = root / '.env.mac-model-candidate'
    candidate.write_text('\n'.join(lines) + '\n' + ''.join(k + '=' + v + '\n' for k, v in updates.items()))
    os.chmod(candidate, 0o600)
    os.chown(candidate, stat.st_uid, stat.st_gid)
    def compose(envfile):
        return ['docker', 'compose', '--project-name', 'ai-household-staging', '--env-file', str(envfile),
                '--env-file', str(release / 'release.env'), '-f', str(release / 'compose.yaml'),
                '-f', str(release / 'deploy/compose.staging.yaml'), '--profile', 'production', '--profile', 'voice']
    try:
        result = subprocess.run(compose(candidate) + ['config', '--format', 'json'], capture_output=True, check=True)
        services = json.loads(result.stdout)['services']
        for service in ('api', 'worker'):
            for key, value in updates.items():
                assert services[service]['environment'][key] == value, 'Release does not forward gateway settings'
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        backup = root / ('.env.before-mac-model-' + stamp)
        backup.write_bytes(original)
        os.chown(backup, stat.st_uid, stat.st_gid)
        candidate.replace(env)
        command = ['up', '-d', '--no-deps', '--no-build', '--force-recreate', '--wait', '--wait-timeout', '180', 'api', 'worker']
        result = subprocess.run(compose(env) + command, capture_output=True)
        if result.returncode:
            candidate.write_bytes(original)
            os.chown(candidate, stat.st_uid, stat.st_gid)
            candidate.replace(env)
            restored = subprocess.run(compose(env) + command, capture_output=True)
            print(json.dumps({'connected': False, 'previous_environment_restored': True, 'services_restored': restored.returncode == 0}))
            sys.exit(1)
        print(json.dumps({'connected': True, 'release': sha, 'services': 'healthy', 'environment_backup': str(backup)}))
    finally:
        candidate.unlink(missing_ok=True)
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, help="SSH destination, e.g. root@your-staging-host")
    parser.add_argument("--identity", type=Path, help="Optional SSH private key")
    args = parser.parse_args()
    if args.host.startswith("-") or not re.fullmatch(r"[a-zA-Z0-9_.@:-]+", args.host):
        raise SystemExit("Invalid SSH destination")
    if CONFIG.stat().st_mode & 0o077:
        raise SystemExit("Gateway configuration must have mode 600")
    config = json.loads(CONFIG.read_text())
    origin = endpoint()  # Read the running tunnel, not a potentially stale saved URL.
    parsed = urlsplit(origin)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        raise SystemExit("An exact HTTPS tunnel origin is required")
    model, token = config["models"][0], config["token"]
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token) or model not in ("qwen3:4b", "qwen3:8b"):
        raise SystemExit("Invalid private gateway configuration")
    with httpx.Client(timeout=15, trust_env=False, follow_redirects=False) as client:
        if client.get(origin + "/api/tags").status_code != 401:
            raise SystemExit("Gateway must reject anonymous access")
        response = client.get(origin + "/api/tags", headers={"Authorization": "Bearer " + token})
        if response.status_code != 200 or model not in [
            m.get("name") for m in response.json().get("models", [])
        ]:
            raise SystemExit("Selected model is unavailable through the gateway")
    command = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=10"]
    if args.identity:
        command += ["-i", str(args.identity)]
    command += [args.host, "python3 -c " + shlex.quote(REMOTE)]
    result = subprocess.run(
        command,
        input=json.dumps({"origin": origin, "model": model, "token": token}),
        text=True,
        capture_output=True,
    )
    # Remote subprocess output is deliberately captured: Compose config contains secrets.
    if result.returncode:
        raise SystemExit(
            "Staging connection failed. Verify SSH access, the deployed release and service health. Credentials were not printed."
        )
    receipt = json.loads(result.stdout)
    print(json.dumps({**receipt, "model": model, "origin": origin}))
    print("Select Local / " + model + " in the household's More → Connections settings.")


if __name__ == "__main__":
    main()
