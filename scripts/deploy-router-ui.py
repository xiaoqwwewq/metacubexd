#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deploy the router-ui agent (and optionally the built UI) over SSH.

Replaces the ad-hoc "sftp a file, mv, restart" routine with one command that
always does the same five steps:

  1. consistency gate   two router-ui copies must be identical (unless --no-gate)
  2. backup             agent/ + ui/ + config.json -> /opt/router-ui/backup/<stamp>
  3. upload             agent/*.py (+ UI build when --with-ui)
  4. swap + marker      atomic mv, then write /opt/router-ui/DEPLOYED
  5. restart + verify   /etc/init.d/router-ui restart, poll /api/health

Usage:
  export ROUTER_SSH_PASSWORD=...
  python scripts/deploy-router-ui.py --host 10.10.10.1
  python scripts/deploy-router-ui.py --host 10.10.10.1 --with-ui
  python scripts/deploy-router-ui.py --host 10.10.10.1 --rollback 20261225-190301

Exit codes: 0 ok, 1 mismatch/verify failure, 2 usage or connection error.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tarfile
import time

AGENT_FILES = (
    "__init__.py",
    "__main__.py",
    "access.py",
    "cloudflare.py",
    "config.py",
    "configcenter.py",
    "db.py",
    "engine.py",
    "engine_admin.py",
    "engine_cf.py",
    "engine_common.py",
    "engine_egress.py",
    "engine_passive.py",
    "engine_rules.py",
    "engine_scoring.py",
    "identity.py",
    "mihomo.py",
    "nodestats.py",
    "notify.py",
    "passive.py",
    "rules.py",
    "version.py",
    "web.py",
)
REMOTE_ROOT = "/opt/router-ui"
REMOTE_AGENT = REMOTE_ROOT + "/agent"
REMOTE_BACKUP = REMOTE_ROOT + "/backup"
REMOTE_UI = "/cus/mihomo/ui"


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(262144), b""):
            digest.update(chunk)
    return digest.hexdigest()


def git(*args, cwd=None):
    try:
        out = subprocess.check_output(
            ["git"] + list(args), cwd=cwd, stderr=subprocess.DEVNULL
        )
        return out.decode("utf-8", "replace").strip()
    except Exception:
        return ""


def check_ui_base(ui_public):
    """mihomo serves external-ui under /ui/, so the shell must use relative
    ./_nuxt/ asset URLs. An absolute /_nuxt/ build renders a blank page."""
    index = os.path.join(ui_public, "index.html")
    try:
        with open(index, encoding="utf-8") as f:
            html = f.read()
    except OSError:
        return
    if '/_nuxt/' in html and './_nuxt/' not in html:
        raise SystemExit(
            "[gate] UI index.html uses absolute /_nuxt/ paths; rebuild with "
            "NUXT_APP_BASE_URL=./ (or ./pnpm --filter @metacubexd/ui generate), "
            "otherwise the page is blank under /ui/"
        )


def build_ui_tar(ui_public, target):
    if not os.path.isdir(ui_public):
        raise SystemExit("UI build not found: %s (run pnpm --filter @metacubexd/ui generate)" % ui_public)
    check_ui_base(ui_public)
    with tarfile.open(target, "w:gz") as tar:
        for name in sorted(os.listdir(ui_public)):
            tar.add(os.path.join(ui_public, name), arcname=name)
    return target


class Remote:
    def __init__(self, host, port, user, password, timeout):
        import paramiko

        self.paramiko = paramiko
        self.host = host
        self.client = paramiko.SSHClient()
        self.client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        self.client.connect(
            host,
            port=port,
            username=user,
            password=password,
            timeout=timeout,
            banner_timeout=timeout,
            auth_timeout=timeout,
        )
        self.sftp = self.client.open_sftp()

    def run(self, command, timeout=180, check=True):
        _, stdout, stderr = self.client.exec_command(command, timeout=timeout)
        out = stdout.read().decode("utf-8", "replace")
        err = stderr.read().decode("utf-8", "replace")
        code = stdout.channel.recv_exit_status()
        if check and code != 0:
            raise SystemExit("remote command failed (%d): %s\n%s%s" % (code, command, out, err))
        return code, out.strip(), err.strip()

    def put(self, local, remote):
        self.sftp.put(local, remote)

    def close(self):
        try:
            self.sftp.close()
        finally:
            self.client.close()


def gate_consistency(repo_root, skip):
    script = os.path.join(repo_root, "scripts", "sync-router-ui.py")
    if skip or not os.path.exists(script):
        print("[gate] skipped")
        return
    code = subprocess.call([sys.executable, script, "--check", "--quiet"], cwd=repo_root)
    if code != 0:
        raise SystemExit("[gate] the two router-ui copies differ; run scripts/sync-router-ui.py --sync")
    print("[gate] router-ui copies identical")


def local_unit_tests(repo_root):
    router_ui = os.path.join(repo_root, "router-ui")
    code = subprocess.call(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
        cwd=router_ui,
    )
    if code != 0:
        raise SystemExit("[gate] router-ui unit tests failed")
    print("[gate] router-ui unit tests passed")


def prune_backups(remote, keep_agent=10, keep_config=10, keep_ui=3):
    """Keep only the newest N backups so /opt does not fill up over time."""
    cmds = (
        "ls -1t %s/agent-*.tar.gz 2>/dev/null | tail -n +%d | xargs -r rm -f"
        % (REMOTE_BACKUP, keep_agent + 1),
        "ls -1t %s/config.json.bak-* 2>/dev/null | tail -n +%d | xargs -r rm -f"
        % (REMOTE_ROOT, keep_config + 1),
        "ls -1dt /cus/mihomo/ui.bak-* 2>/dev/null | tail -n +%d | xargs -r rm -rf"
        % (keep_ui + 1),
    )
    for cmd in cmds:
        try:
            remote.run(cmd, check=False)
        except Exception:
            pass
    print("[backup] pruned old backups (agent<=%d, config<=%d, ui<=%d)" % (
        keep_agent, keep_config, keep_ui))


def do_deploy(args, repo_root):
    stamp = args.stamp or time.strftime("%Y%m%d-%H%M%S")
    agent_dir = os.path.join(repo_root, "router-ui", "agent")
    ui_public = os.path.join(repo_root, "packages", "ui", ".output", "public")
    commit = git("rev-parse", "--short", "HEAD", cwd=repo_root)
    hashes = {}
    payload = []
    for name in AGENT_FILES:
        local = os.path.join(agent_dir, name)
        if not os.path.exists(local):
            raise SystemExit("missing agent file: %s" % local)
        hashes[name] = sha256_file(local)[:16]
        payload.append(local)

    gate_consistency(repo_root, args.no_gate)
    if not args.no_tests:
        local_unit_tests(repo_root)

    tar_path = os.path.join(os.environ.get("TEMP", "/tmp"), "ui-deploy-%s.tar.gz" % stamp)
    ui_tar = build_ui_tar(ui_public, tar_path) if args.with_ui else None

    remote = Remote(args.host, args.port, args.user, args.password, args.timeout)
    try:
        print("[backup] %s" % stamp)
        remote.run(
            "mkdir -p %s && tar -czf %s/agent-%s.tar.gz -C %s agent"
            % (REMOTE_BACKUP, REMOTE_BACKUP, stamp, REMOTE_ROOT)
        )
        if args.with_ui:
            remote.run(
                "tar -czf %s/ui-%s.tar.gz -C /cus/mihomo ui && cp %s/config.json %s/config.json.bak-%s"
                % (REMOTE_BACKUP, stamp, REMOTE_ROOT, REMOTE_ROOT, stamp)
            )
        else:
            remote.run("cp %s/config.json %s/config.json.bak-%s" % (REMOTE_ROOT, REMOTE_ROOT, stamp))

        print("[upload] %d agent files" % len(payload))
        for local, name in zip(payload, AGENT_FILES):
            staged = "%s/%s.new-%s" % (REMOTE_AGENT, name, stamp)
            remote.put(local, staged)
        for name in AGENT_FILES:
            remote.run("mv %s/%s.new-%s %s/%s" % (REMOTE_AGENT, name, stamp, REMOTE_AGENT, name))
        remote.run("find %s -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true" % REMOTE_AGENT)

        if ui_tar:
            print("[upload] UI build")
            remote.put(ui_tar, "/tmp/ui-deploy-%s.tar.gz" % stamp)
            remote.run(
                "rm -rf /cus/mihomo/ui_new && mkdir -p /cus/mihomo/ui_new"
                " && tar -xzf /tmp/ui-deploy-%s.tar.gz -C /cus/mihomo/ui_new"
                " && mv %s %s.bak-%s && mv /cus/mihomo/ui_new %s"
                " && rm -f /tmp/ui-deploy-%s.tar.gz"
                % (stamp, REMOTE_UI, REMOTE_UI, stamp, REMOTE_UI, stamp)
            )

        marker = {
            "stamp": stamp,
            "commit": commit,
            "deployed_at": int(time.time()),
            "deployed_local": time.strftime("%Y-%m-%d %H:%M:%S"),
            "ui": bool(ui_tar),
            "agent_sha256": hashes,
        }
        remote.run(
            "cat > %s/DEPLOYED <<'EOF'\n%s\nEOF"
            % (REMOTE_ROOT, json.dumps(marker, ensure_ascii=False, indent=2))
        )

        if not args.no_restart:
            print("[restart] router-ui")
            remote.run("/etc/init.d/router-ui restart", timeout=90)
            healthy = False
            for _ in range(20):
                time.sleep(1.0)
                code, out, _ = remote.run(
                    "curl -s -m 3 http://127.0.0.1:51890/api/health", check=False
                )
                if code == 0 and '"ok": true' in out.replace("'", '"'):
                    healthy = True
                    print("[verify] loopback health ok")
                    break
            if not healthy:
                raise SystemExit("[verify] agent did not become healthy; rollback with --rollback %s" % stamp)

        prune_backups(remote)
        print("[done] stamp=%s commit=%s" % (stamp, commit or "(no git)"))
        return stamp
    finally:
        remote.close()
        if ui_tar and os.path.exists(ui_tar):
            os.remove(ui_tar)


def do_rollback(args, repo_root):
    stamp = args.rollback
    remote = Remote(args.host, args.port, args.user, args.password, args.timeout)
    try:
        agent_tar = "%s/agent-%s.tar.gz" % (REMOTE_BACKUP, stamp)
        remote.run("test -f %s" % agent_tar)
        remote.run("rm -rf %s && tar -xzf %s -C %s" % (REMOTE_AGENT, agent_tar, REMOTE_ROOT))
        code, _, _ = remote.run("test -d %s.bak-%s" % (REMOTE_UI, stamp), check=False)
        if code == 0:
            remote.run("rm -rf %s && mv %s.bak-%s %s" % (REMOTE_UI, REMOTE_UI, stamp, REMOTE_UI))
            print("[rollback] UI restored from .bak-%s" % stamp)
        config_bak = "%s/config.json.bak-%s" % (REMOTE_ROOT, stamp)
        code, _, _ = remote.run("test -f %s" % config_bak, check=False)
        if code == 0:
            remote.run("cp %s %s/config.json" % (config_bak, REMOTE_ROOT))
            print("[rollback] config.json restored")
        remote.run("/etc/init.d/router-ui restart", timeout=90)
        time.sleep(5)
        _, out, _ = remote.run("curl -s -m 5 http://127.0.0.1:51890/api/health", check=False)
        print("[rollback] health: %s" % out[:200])
        print("[rollback] done for stamp %s" % stamp)
    finally:
        remote.close()


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.dirname(here)

    parser = argparse.ArgumentParser(description="deploy router-ui agent to the router")
    parser.add_argument("--host", default="10.10.10.1")
    parser.add_argument("--port", type=int, default=22)
    parser.add_argument("--user", default="root")
    parser.add_argument(
        "--password",
        default=os.environ.get("ROUTER_SSH_PASSWORD", ""),
        help="or set ROUTER_SSH_PASSWORD",
    )
    parser.add_argument("--stamp", default="", help="deploy stamp (default: now)")
    parser.add_argument("--with-ui", action="store_true", help="also upload the built UI")
    parser.add_argument("--no-restart", action="store_true")
    parser.add_argument("--no-gate", action="store_true", help="skip copy-consistency gate")
    parser.add_argument("--no-tests", action="store_true", help="skip local unit tests")
    parser.add_argument("--timeout", type=float, default=20.0)
    parser.add_argument("--rollback", default="", help="restore a previous stamp")
    args = parser.parse_args()

    if not args.password:
        raise SystemExit("password required: --password or ROUTER_SSH_PASSWORD")

    try:
        import paramiko  # noqa: F401
    except ImportError:
        raise SystemExit("paramiko is required: pip install paramiko")

    if args.rollback:
        do_rollback(args, repo_root)
        return 0
    do_deploy(args, repo_root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
