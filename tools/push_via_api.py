#!/usr/bin/env python3
"""通过 GitHub REST API 同步本地 HEAD 到远端 main。

用途：当环境代理拦截 github.com 的 git 传输端口、导致 `git push` 失败时，
走 api.github.com 通道上传 blob/tree/commit 并更新 ref。仓库首次初始化与
增量更新都支持。要求已 `gh auth login` 且有 repo 权限。

用法： python3 tools/push_via_api.py
"""
from __future__ import annotations

import base64
import datetime
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OWNER_REPO = os.environ.get("TERMLOGCN_REPO", "bobwei192-star/term-log-cn")
BASE = "https://api.github.com"
TOKEN = subprocess.check_output(["gh", "auth", "token"], text=True).strip()
HEADERS = {
    "Authorization": f"Bearer {TOKEN}",
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
    "User-Agent": "term-log-cn-push",
}


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", "-C", ROOT] + list(args))


def api(method: str, path: str, body: dict | None = None, retries: int = 4):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    last: Exception | None = None
    for attempt in range(retries):
        req = urllib.request.Request(BASE + path, data=data, headers=HEADERS, method=method)
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt + 1 < retries:
                import time

                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"API {method} {path} 失败: {last}")


def parse_identity(line: str) -> dict:
    m = re.search(r"^(.*?)\s*<([^>]+)>\s+(\d+)\s+([+-]\d{4})$", line)
    if not m:
        raise ValueError(f"无法解析 identity: {line!r}")
    name, email, ts, tz = m.groups()
    sign = 1 if tz[0] == "+" else -1
    offset = datetime.timezone(sign * datetime.timedelta(hours=int(tz[1:3]), minutes=int(tz[3:5])))
    iso = datetime.datetime.fromtimestamp(int(ts), offset).isoformat()
    return {"name": name.strip(), "email": email, "date": iso}


def commit_meta(rev: str):
    raw = git("cat-file", "commit", rev).decode("utf-8")
    header, _, message = raw.partition("\n\n")
    lines = header.splitlines()
    tree = next(l.split()[1] for l in lines if l.startswith("tree "))
    author = parse_identity(next(l for l in lines if l.startswith("author "))[7:])
    committer = parse_identity(next(l for l in lines if l.startswith("committer "))[10:])
    return tree, author, committer, message


def bootstrap() -> None:
    api("PUT", f"/repos/{OWNER_REPO}/contents/README.md", {
        "message": "chore: bootstrap repository",
        "content": base64.b64encode(b"# term-log-cn\n").decode("ascii"),
    })


def main() -> int:
    head = git("rev-parse", "HEAD").decode().strip()
    try:
        remote = git("rev-parse", "origin/main").decode().strip()
    except subprocess.CalledProcessError:
        remote = ""
    print(f"本地 HEAD={head[:12]}  origin/main={remote[:12] or '(无)'}")

    if not remote:
        bootstrap()
        tree, author, committer, message = commit_meta(head)
        entries = []
        listing = git("-c", "core.quotePath=false", "ls-files", "-s", "-z").decode("utf-8")
        for rec in listing.split("\0"):
            if not rec:
                continue
            meta, path = rec.split("\t", 1)
            mode, blob_sha, _ = meta.split()
            content = git("cat-file", "blob", blob_sha)
            r = api("POST", f"/repos/{OWNER_REPO}/git/blobs", {
                "content": base64.b64encode(content).decode("ascii"), "encoding": "base64"})
            entries.append({"path": path, "mode": mode, "type": "blob", "sha": r["sha"]})
        tree_r = api("POST", f"/repos/{OWNER_REPO}/git/trees", {"tree": entries})
        commit_r = api("POST", f"/repos/{OWNER_REPO}/git/commits", {
            "message": message.rstrip("\n") + "\n", "tree": tree_r["sha"],
            "parents": [], "author": author, "committer": committer})
        api("POST", f"/repos/{OWNER_REPO}/git/refs", {"ref": "refs/heads/main", "sha": commit_r["sha"]})
        print(f"初始提交完成: {commit_r['sha'][:12]}")
    elif head != remote:
        revs = git("rev-list", "--reverse", f"{remote}..{head}").decode().split()
        print(f"待同步 {len(revs)} 个提交")
        parent = remote
        for rev in revs:
            tree, author, committer, message = commit_meta(rev)
            parent_tree = git("rev-parse", f"{parent}^{{tree}}").decode().strip()
            changed = git("diff-tree", "--no-commit-id", "--name-status", "-r", parent_tree, tree).decode().splitlines()
            entries = []
            for row in changed:
                parts = row.split("\t")
                status, path = parts[0], parts[-1]
                if status.startswith("D"):
                    entries.append({"path": path, "mode": "100644", "type": "blob", "sha": None})
                    continue
                new_sha = git("rev-parse", f"{tree}:{path}").decode().strip()
                content = git("cat-file", "blob", new_sha)
                r = api("POST", f"/repos/{OWNER_REPO}/git/blobs", {
                    "content": base64.b64encode(content).decode("ascii"), "encoding": "base64"})
                ls = git("ls-tree", tree, "--", path).decode().strip()
                mode = ls.split()[0] if ls else "100644"
                entries.append({"path": path, "mode": mode, "type": "blob", "sha": r["sha"]})
                print(f"  blob: {path}")
            tree_r = api("POST", f"/repos/{OWNER_REPO}/git/trees", {"tree": entries, "base_tree": parent_tree})
            commit_r = api("POST", f"/repos/{OWNER_REPO}/git/commits", {
                "message": message.rstrip("\n") + "\n", "tree": tree_r["sha"],
                "parents": [parent], "author": author, "committer": committer})
            parent = commit_r["sha"]
            print(f"  提交 {rev[:12]} -> {parent[:12]} (一致={parent == rev})")
        api("PATCH", f"/repos/{OWNER_REPO}/git/refs/heads/main", {"sha": parent})
    else:
        print("已同步，无需操作")

    final = head
    subprocess.run(["git", "-C", ROOT, "update-ref", "refs/remotes/origin/main", final], check=True)
    print(f"完成: main -> {final[:12]}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001
        print(f"失败: {exc}", file=sys.stderr)
        sys.exit(1)
