#!/usr/bin/env python3
"""Check the promises a repository's workflows make to each other.

Each of these fails silently, so a comment next to the setting is not enough:

  renovate     Renovate merges only while it runs, and it runs when a workflow on one of
               its branches completes, for every workflow named in renovate.yml's
               workflow_run list. A workflow that runs on pull requests but is missing
               from the list never wakes it, so the merge waits for the hourly schedule,
               which can start hours late. A listed name that no workflow has any more
               triggers nothing.

  release      Every labelled merge must get its own release. That takes a concurrency
               group, so two releases cannot derive one version from the same latest
               tag; cancel-in-progress: false, so a newer push does not kill a release
               that is building; and queue: max, because the pending slot otherwise
               defaults to queue: single and cancels the waiting run to make room for a
               newer one, silently dropping the middle merge's release.

  permissions  Every workflow states its token's permissions, at the top or on every job,
               rather than inherit whatever the repository's default is at the time.

Run from the repository's root. Exits non-zero, with one annotation per problem, if any
promise is broken.
"""

import os
import pathlib
import sys

import yaml

WORKFLOWS = pathlib.Path(".github/workflows")
RELEASE_WORKFLOW = "Build and Release"
RELEASE_CONCURRENCY = {"cancel-in-progress": False, "queue": "max"}


def load(path):
    workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(workflow, dict):
        return {}
    # YAML 1.1, which PyYAML speaks, reads the bare key `on` as the boolean true.
    if True in workflow and "on" not in workflow:
        workflow["on"] = workflow.pop(True)
    return workflow


def triggers(workflow):
    on = workflow.get("on")
    if isinstance(on, str):
        return {on: None}
    if isinstance(on, list):
        return {event: None for event in on}
    if isinstance(on, dict):
        return on
    return {}


def as_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


class Report:
    def __init__(self):
        self.problems = 0

    def error(self, path, message):
        self.problems += 1
        if os.environ.get("GITHUB_ACTIONS") == "true":
            print(f"::error file={path}::{message}")
        else:
            print(f"{path}: {message}", file=sys.stderr)


def check_renovate(workflows, report):
    names = {workflow.get("name", str(path)) for path, workflow in workflows.items()}
    on_pull_requests = {
        workflow.get("name", str(path))
        for path, workflow in workflows.items()
        if "pull_request" in triggers(workflow)
    }

    for path, workflow in workflows.items():
        workflow_run = triggers(workflow).get("workflow_run")
        if not isinstance(workflow_run, dict):
            continue
        branches = [str(branch) for branch in as_list(workflow_run.get("branches"))]
        if not any(branch.startswith("renovate/") for branch in branches):
            continue

        listed = {str(name) for name in as_list(workflow_run.get("workflows"))}
        for name in sorted(on_pull_requests - listed):
            report.error(
                path,
                f'"{name}" runs on pull requests but is not in workflow_run.workflows, '
                "so its result never wakes Renovate to merge.",
            )
        for name in sorted(listed - names):
            report.error(
                path,
                f'workflow_run.workflows lists "{name}", which no workflow here is called.',
            )


def check_release(workflows, report):
    for path, workflow in workflows.items():
        if workflow.get("name") != RELEASE_WORKFLOW:
            continue
        concurrency = workflow.get("concurrency")
        if not isinstance(concurrency, dict) or not concurrency.get("group"):
            report.error(
                path,
                "has no concurrency group, so two releases can derive one version from "
                "the same latest tag.",
            )
            continue
        for key, expected in RELEASE_CONCURRENCY.items():
            actual = concurrency.get(key)
            if actual != expected:
                report.error(
                    path,
                    f"concurrency.{key} is {actual!r}, expected {expected!r}: a labelled "
                    "merge can be left without its release.",
                )


def check_permissions(workflows, report):
    for path, workflow in workflows.items():
        if "permissions" in workflow:
            continue
        jobs = workflow.get("jobs") or {}
        unstated = sorted(
            job_id
            for job_id, job in jobs.items()
            if not isinstance(job, dict) or "permissions" not in job
        )
        if unstated:
            report.error(
                path,
                "states no permissions for "
                + ", ".join(unstated)
                + "; add a top-level permissions block.",
            )


def main():
    if not WORKFLOWS.is_dir():
        print(f"No {WORKFLOWS} here; nothing to check.")
        return 0

    workflows = {
        path: load(path)
        for path in sorted([*WORKFLOWS.glob("*.yml"), *WORKFLOWS.glob("*.yaml")])
    }

    report = Report()
    check_renovate(workflows, report)
    check_release(workflows, report)
    check_permissions(workflows, report)

    if report.problems:
        return 1
    print(f"{len(workflows)} workflows keep their promises to each other.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
