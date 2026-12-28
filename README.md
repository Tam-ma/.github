# Shared merge and release workflows

Reusable workflows for repositories that merge through GitHub's merge queue and release right after the merge.

| Workflow | What it does |
|---|---|
| `newest-main.yml` | The check **contains newest main**. On a pull request: does it contain the newest `main`? After a merge: turns red on every open pull request that is now outdated. In the queue: fails unless `main` is unchanged and the queue's content is exactly the checked pull request. |
| `e2e-result.yml` | The check **e2e / result**. Always reports. Green on a pull request ("runs in the merge queue"). In the queue it repeats the queue check itself and is green only if every listed job succeeded. |
| `tag.yml` | After a merge: sets `v1.0.<number of commits on main>` and starts the release workflow. No tag if only files changed that are not live. |
| `release-start.yml` | May this tag be released now? An older tag does nothing. Going back needs a tag that was live before. |
| `release-finish.yml` | Records what is live. Opens an issue for a failed release and closes it after the next good one. |
| `live-check.yml` | Regular check that `main` is live. Has its own issue, which also closes by itself. |
| `update-next.yml` | After a merge: merges `main` into the oldest pull request with the label `ready` and starts its checks. A conflict gets a note and the next one is taken. |
| `report-checks.yml` | Needed for `update-next.yml`: repeats the results of the checks it started as commit statuses. |

The release itself, its secrets and its environment stay in the calling repository. These workflows need none.

## How a repository takes this over

Replace `COMMIT` with the full commit number of this repository. A newer version reaches a repository only by changing that number there.

**1. `.github/workflows/checks.yml`**

```yaml
name: Checks
on:
  pull_request:
  merge_group:
  workflow_dispatch: # used by update-next
    inputs:
      pull_request:
        description: Number of the pull request
        required: true
permissions: {}
jobs:
  newest-main:
    permissions: { contents: read, pull-requests: read, statuses: write }
    uses: Tam-ma/.github/.github/workflows/newest-main.yml@COMMIT

  unit: # fast checks: not again in the queue, the content is the same
    if: github.event_name != 'merge_group'
    # ...

  browser: # e2e jobs: only in the queue
    needs: newest-main
    if: github.event_name == 'merge_group'
    # ...

  e2e:
    needs: [newest-main, browser]
    if: always()
    permissions: { contents: read, pull-requests: read }
    uses: Tam-ma/.github/.github/workflows/e2e-result.yml@COMMIT
    with:
      jobs: newest-main browser # every e2e job, once more by name
      needs: ${{ toJSON(needs) }}

  report: # only for update-next, see below
    needs: [unit, e2e]
    if: always() && github.event_name == 'workflow_dispatch'
    permissions: { contents: read, pull-requests: read, statuses: write }
    uses: Tam-ma/.github/.github/workflows/report-checks.yml@COMMIT
    with:
      checks: | # every required check except "contains newest main"
        unit: unit
        e2e: e2e / result
      needs: ${{ toJSON(needs) }}
```

- Give this workflow no path filter.
- An e2e job must not use `continue-on-error`: GitHub then calls a failed job a success.
- If an e2e job calls another workflow, a job skipped inside it is not seen. List the real jobs where you can.

**2. `.github/workflows/after-merge.yml`**

```yaml
name: After merge
on:
  push:
    branches: [main]
permissions: {}
jobs:
  outdated:
    permissions: { contents: read, pull-requests: read, statuses: write }
    uses: Tam-ma/.github/.github/workflows/newest-main.yml@COMMIT
  tag:
    permissions: { actions: write, contents: write }
    uses: Tam-ma/.github/.github/workflows/tag.yml@COMMIT
  update-next:
    permissions: { actions: write, contents: write, pull-requests: write, statuses: read }
    uses: Tam-ma/.github/.github/workflows/update-next.yml@COMMIT
```

**3. `.github/workflows/release.yml`**

```yaml
name: Release
run-name: Release ${{ inputs.tag }}
on:
  workflow_dispatch:
    inputs:
      tag:
        description: Version tag
        required: true
      going_back:
        description: Go back to a tag that was live before
        type: boolean
        default: false
concurrency:
  group: release
  queue: max # one after the other, and no waiting release is thrown away
permissions: {}
jobs:
  start:
    permissions: { contents: read, deployments: read }
    uses: Tam-ma/.github/.github/workflows/release-start.yml@COMMIT
    with:
      tag: ${{ inputs.tag }}
      going-back: ${{ inputs.going_back }}

  deploy: # your own jobs, with your own environment
    needs: start
    if: needs.start.outputs.proceed == 'true'
    environment: production
    # ... check out ref: ${{ inputs.tag }}

  finish:
    needs: [start, deploy] # all jobs of the release
    if: always()
    permissions: { contents: read, deployments: write, issues: write }
    uses: Tam-ma/.github/.github/workflows/release-finish.yml@COMMIT
    with:
      tag: ${{ inputs.tag }}
      proceed: ${{ needs.start.outputs.proceed }}
      needs: ${{ toJSON(needs) }}
```

A part with nothing to do ends green; it is not skipped. A skipped job counts as a failed release.

**4. `.github/workflows/live-check.yml`**

```yaml
name: Live check
on:
  schedule:
    - cron: "17 * * * *"
  workflow_dispatch:
permissions: {}
jobs:
  live:
    permissions: { contents: read, deployments: read, issues: write }
    uses: Tam-ma/.github/.github/workflows/live-check.yml@COMMIT
```

**5. `.github/not-live.txt`** lists the files that are **not** live. Every other file counts as live, also one nobody thought of. `*` stays inside a folder, `**` crosses folders, `docs/` is everything below `docs`.

```
docs/
**/*.md
tests/
```

**6. Settings.** On `main`: a merge queue that takes one pull request at a time, and the required checks `contains newest main` and `e2e / result`, both from GitHub Actions. The name `e2e / result` is "calling job / job in the shared workflow", so the calling job must be named `e2e`. Tags `v*` can't be moved or deleted. The environment `production` allows only `main`. This shows what differs and changes nothing:

```sh
GH_TOKEN=$(gh auth token) python3 scripts/show_settings.py owner/repository
```

## Good to know

- The check in the queue is the real guard. The red mark on waiting pull requests only saves time.
- `update-next` does not put anything in the queue. A pull request queued with the normal workflow token gets no queue run, so it waits until the time limit and is taken out. A person or another tool has to queue it.
- After `update-next` has pushed, the pull request also shows a run that waits for approval. That is GitHub's normal guard for pushes made by a workflow. It blocks nothing. The checks that count are the ones `update-next` starts; GitHub doesn't count their job results for the pull request, so `report-checks.yml` repeats them as commit statuses.
- These checks prevent mistakes. They can't stop someone with write access who changes the workflows themselves; that is what reviews are for.
- A pull request from a fork gets no write token, so its check can't be reported. Use a branch in the repository.
- Tests: `python3 -m unittest discover -s tests`
