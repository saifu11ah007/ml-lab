"""Pushes the module that build.py just finished to the project's own repo.

Creates the repo the first time. A repo that already exists under the same name
is never touched; the new one gets a number added to its name instead.
"""
import base64
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

import build

API = os.environ.get("GITHUB_API") or "https://api.github.com"


def create_repo(name, about, token):
    """Returns (name, default branch) of a brand new public repo."""
    about = " ".join(about.split())[:300]
    for candidate in [name] + [f"{name}-{n}" for n in range(2, 8)]:
        req = urllib.request.Request(
            f"{API}/user/repos",
            json.dumps({"name": candidate, "description": about, "private": False}).encode(),
            {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
             "Content-Type": "application/json", "User-Agent": "ml-lab/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=60) as response:
                repo = json.load(response)
            return repo["name"], repo.get("default_branch") or "main"
        except urllib.error.HTTPError as error:
            detail = error.read().decode(errors="replace")[:300]
            if error.code == 422 and "already exists" in detail:
                print(f"{candidate} already exists, trying another name")
                continue
            raise build.CannotRun(f"GitHub refused to create {candidate}: HTTP {error.code} {detail}")
        except OSError as error:
            raise build.CannotRun(f"Could not reach GitHub: {error}")
    raise build.CannotRun(f"No free repo name found for {name}.")


def git(folder, *args, token=None):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    if token:  # passed through the environment so it is never written to disk
        login = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        env |= {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"http.{build.GITHUB}/.extraheader",
                "GIT_CONFIG_VALUE_0": f"Authorization: Basic {login}"}
    result = subprocess.run(["git", *args], cwd=folder, env=env, capture_output=True, text=True)
    if result.returncode:
        raise build.CannotRun(f"git {args[0]} failed: {result.stderr.strip()[-400:]}")


def main():
    token = os.environ.get("REPO_TOKEN", "").strip()
    if not token:
        raise build.CannotRun("No REPO_TOKEN secret found, so project repos cannot be created or updated.")
    slug, message = build.MESSAGE_FILE.read_text(encoding="utf-8").split("\n", 1)
    state = build.load_state()
    plan, folder = state[slug], build.ROOT / "projects" / slug

    if not plan.get("repo"):
        plan["repo"], branch = create_repo(slug, plan["summary"], token)
        git(folder, "init", "-q", "-b", branch)
        git(folder, "remote", "add", "origin", f"{build.GITHUB}/{build.OWNER}/{plan['repo']}.git")
    git(folder, "config", "user.name", build.OWNER)
    git(folder, "config", "user.email", f"{os.environ['OWNER_ID']}+{build.OWNER}@users.noreply.github.com")
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", message.strip())
    git(folder, "push", "-q", "-u", "origin", "HEAD", token=token)
    build.save_state(state)
    print(f"Pushed to {build.GITHUB}/{build.OWNER}/{plan['repo']}")


if __name__ == "__main__":
    try:
        main()
    except build.CannotRun as error:
        print(f"::error::{error}")
        sys.exit(1)
