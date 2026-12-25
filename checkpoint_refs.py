#!/usr/bin/env python3
"""Persist only public, per-tool benchmark checkpoints on isolated Git refs."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

TOOLS = {"gitar-v2", "cubic-v2", "coderabbit", "bugbot", "copilot-v2", "greptile-v4-1", "promplate", "raw-codex", "claude-code"}
SHA = re.compile(r"[0-9a-f]{40}")


def git(*args, **kwargs):
    return subprocess.check_output(["git", "--no-replace-objects", *args], **kwargs)


def allowed(tool):
    paths = {
        "candidates.json", "dedup_groups.json", "evaluations.json", "deferred-cases.json", "coverage.json",
        f"fingerprints-{tool}.json", f"pair-checkpoints-{tool}.jsonl",
    }
    if tool in {"raw-codex", "claude-code"}:
        paths.add(f"strict-receipts-{tool}.jsonl")
        paths.add(f"strict-attempt-{tool}.json")
    return paths


def ref_for(tool):
    if tool not in TOOLS:
        raise ValueError("invalid benchmark tool")
    return f"refs/heads/checkpoints/{tool}"


def remote_tip(ref):
    result = subprocess.run(["git", "ls-remote", "--refs", "--exit-code", "origin", ref], capture_output=True, check=False)
    if result.returncode == 2:
        return None
    result.check_returncode()
    sha, name = result.stdout.decode("ascii").strip().split("\t")
    if not SHA.fullmatch(sha) or name != ref:
        raise ValueError("checkpoint ref did not return exactly one SHA")
    return sha


def tree_entries(sha, tool):
    entries = {}
    for row in git("ls-tree", "-rz", "--full-tree", sha).split(b"\0"):
        if not row:
            continue
        metadata, raw_name = row.split(b"\t", 1)
        mode, kind, blob = metadata.decode("ascii").split()
        name = raw_name.decode("ascii")
        if mode != "100644" or kind != "blob" or not SHA.fullmatch(blob) or name not in allowed(tool) or name in entries:
            raise ValueError("unexpected checkpoint tree entry")
        entries[name] = blob
    return entries


def checkpoint_path(output, name):
    path = output / name
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("checkpoint file must be a regular file")
    return path


def restore(tool, output, state):
    ref = ref_for(tool)
    if output.is_symlink():
        raise ValueError("checkpoint output must not be a symlink")
    output.mkdir(parents=True, exist_ok=True)
    tip = remote_tip(ref)
    if tip is not None:
        git("fetch", "--no-tags", "--depth=1", "origin", ref)
        if git("rev-parse", "FETCH_HEAD").decode("ascii").strip() != tip:
            raise ValueError("checkpoint ref changed during restore")
        if git("cat-file", "-t", tip).strip() != b"commit":
            raise ValueError("checkpoint ref is not a commit")
        for name, blob in tree_entries(tip, tool).items():
            checkpoint_path(output, name).write_bytes(git("cat-file", "blob", blob))
        print(f"Restored {ref} at {tip}", flush=True)
    else:
        seed = Path("seed") / tool / "checkpoint.json"
        if seed.exists():
            bundle = json.loads(seed.read_text())
            if not isinstance(bundle, dict) or set(bundle) - allowed(tool):
                raise ValueError("unexpected public seed checkpoint entry")
            for name, value in bundle.items():
                checkpoint_path(output, name).write_text(value if name.endswith(".jsonl") else json.dumps(value, indent=2))
            print(f"Restored seed for {tool}", flush=True)
    # Written only after the full checkpoint/seed restore succeeds.
    state.write_text(tip or "")


def save(tool, output, state, *, update_state=False):
    ref = ref_for(tool)
    if output.is_symlink():
        raise ValueError("checkpoint output must not be a symlink")
    old = state.read_text()
    if old and not SHA.fullmatch(old):
        raise ValueError("invalid expected checkpoint SHA")
    if remote_tip(ref) != (old or None):
        raise ValueError("checkpoint ref changed since restore; refusing to overwrite")
    files = {name: path for name in allowed(tool) if (path := checkpoint_path(output, name)).is_file()}
    if old and set(tree_entries(old, tool)) - files.keys():
        raise ValueError("checkpoint lost a previously restored file; refusing to overwrite")
    if not files:
        print("::warning::No public benchmark checkpoint files were produced.")
        return
    with tempfile.TemporaryDirectory() as temporary:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(temporary) / "index")}
        git("read-tree", "--empty", env=env)
        for name, path in sorted(files.items()):
            blob = git("hash-object", "-w", "--no-filters", "--", str(path)).decode("ascii").strip()
            git("update-index", "--add", "--cacheinfo", f"100644,{blob},{name}", env=env)
        tree = git("write-tree", env=env).decode("ascii").strip()
    if old and git("rev-parse", f"{old}^{{tree}}").decode("ascii").strip() == tree:
        if remote_tip(ref) != old:
            raise ValueError("checkpoint ref changed while checking its tree")
        print(f"Checkpoint unchanged: {ref} at {old}", flush=True)
        return
    run, attempt = os.environ["GITHUB_RUN_ID"], os.environ["GITHUB_RUN_ATTEMPT"]
    if not re.fullmatch(r"[0-9]+", run) or not re.fullmatch(r"[0-9]+", attempt):
        raise ValueError("invalid workflow run identity")
    args = ["-p", old] if old else []
    commit = git(
        "-c", "commit.gpgSign=false", "commit-tree", tree, *args,
        input=f"checkpoint {tool} run {run} attempt {attempt}\n".encode(),
        env={
            **os.environ,
            "GIT_AUTHOR_NAME": "github-actions[bot]",
            "GIT_AUTHOR_EMAIL": "41898282+github-actions[bot]@users.noreply.github.com",
            "GIT_COMMITTER_NAME": "github-actions[bot]",
            "GIT_COMMITTER_EMAIL": "41898282+github-actions[bot]@users.noreply.github.com",
        },
    ).decode("ascii").strip()
    git("push", "--atomic", f"--force-with-lease={ref}:{old}", "origin", f"{commit}:{ref}")
    if remote_tip(ref) != commit:
        raise ValueError("published checkpoint ref did not match its commit")
    if update_state:state.write_text(commit)
    print(f"Saved {ref} at {commit}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("restore", "save"))
    parser.add_argument("--tool", choices=sorted(TOOLS), required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    args = parser.parse_args()
    (restore if args.command == "restore" else save)(args.tool, args.output, args.state)
