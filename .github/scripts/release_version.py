#!/usr/bin/env python3
"""Choose a stable release version for a commit; no GitHub writes."""
import argparse
import json
import re
import subprocess

PATTERN = re.compile(r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)\Z")

def versions(tags):
    return [tuple(map(int, m.groups())) for tag in tags if (m := PATTERN.fullmatch(tag))]

def choose_version(tags, current_tags, branches):
    existing = versions(current_tags)
    if existing:
        return "v%d.%d.%d" % max(existing)
    major, minor, patch = max(versions(tags), default=(0, 0, 0))
    if any(b.startswith(("major/", "breaking/")) for b in branches):
        major, minor, patch = major + 1, 0, 0
    elif any(b.startswith(("feature/", "features/")) for b in branches):
        minor, patch = minor + 1, 0
    else:
        patch += 1
    return f"v{major}.{minor}.{patch}"

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sha", required=True)
    parser.add_argument("--branches", required=True)
    args = parser.parse_args()
    def git(*args):
        return subprocess.check_output(["git", *args], text=True).splitlines()
    tag = choose_version(git("tag", "--list"), git("tag", "--points-at", args.sha), json.loads(args.branches))
    print(f"tag={tag}")

if __name__ == "__main__":
    main()
