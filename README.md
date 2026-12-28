# Shared merge and release workflows

Reusable workflows for repositories that merge through GitHub's merge queue and release right after the merge.

| Workflow | What it does |
|---|---|
| `newest-main.yml` | The check **contains newest main**. On a pull request: does it contain the newest `main`? After a merge: turns red on every open pull request that is now outdated. In the queue: fails unless `main` is unchanged and the queue's content is exactly the checked pull request. |
| `e2e-result.yml` | The check **e2e / result**. Always reports. Green on a pull request ("runs in the merge queue"). In the queue it repeats the queue check itself and is green only if every listed job succeeded. |
| `tag.yml` | After a merge: sets `v1.0.<number of commits on main>` and starts the release workflow. Works one after the other and always on the newest `main`. A version tag is on a merge on `main`, and its number is the number of commits up to it; other tags are ignored and named in the log. No tag if only files changed that are not live. |
| `release-start.yml` | May this tag be released now? If so, records that the release has started. An older tag, or the one that is already live, does nothing and is green. Going back needs a tag that was live before. |
| `release-finish.yml` | Records how the release ended. Red if a release failed or an expected job is missing. Opens an issue for a failed release and closes it after a good release of the newest tag, also if a later start finds that tag already live. |
| `live-check.yml` | Regular check that `main` is live. Has its own issue, which also closes by itself. |
| `update-next.yml` | After a merge: merges `main` into the oldest pull request with the label `ready` and starts its checks. A conflict gets a note and the next one is taken. |
| `report-checks.yml` | Needed for `update-next.yml`: reports the checks it started as commit statuses, first as pending, then with their results. |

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

  announce: # only for update-next: sets the checks to pending
    if: github.event_name == 'workflow_dispatch'
    permissions: { contents: read, pull-requests: read, statuses: write }
    uses: Tam-ma/.github/.github/workflows/report-checks.yml@COMMIT
    with:
      checks: &reported | # every required check except "contains newest main"
        unit: unit
        e2e: e2e / result

  report: # only for update-next: replaces pending by the results
    needs: [announce, unit, e2e] # announce and every job of the list, no other
    if: always() && github.event_name == 'workflow_dispatch'
    permissions: { contents: read, pull-requests: read, statuses: write }
    uses: Tam-ma/.github/.github/workflows/report-checks.yml@COMMIT
    with:
      checks: *reported
      needs: ${{ toJSON(needs) }}
```

- Give this workflow no path filter.
- Only `report` waits for `announce`. A check never does: GitHub skips a job if one it waits for fails, and a skipped required check counts as passed.
- The list has each job and each name once, it is the same in `announce` and `report`, and `report` waits for `announce` and exactly the jobs of the list. Otherwise it is red and every name in either list counts as failed.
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
    permissions: { actions: read, contents: read, deployments: write }
    uses: Tam-ma/.github/.github/workflows/release-start.yml@COMMIT
    with:
      tag: ${{ inputs.tag }}
      going-back: ${{ inputs.going_back }}

  deploy: # your own jobs, with your own environment
    needs: start
    if: needs.start.outputs.proceed == 'true' && needs.start.outputs.attempt == github.run_attempt
    environment: production
    permissions: { contents: read }
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@FULL_COMMIT
        with:
          ref: ${{ needs.start.outputs.commit }}
          persist-credentials: false
      # ...

  finish:
    needs: [start, deploy] # all jobs of the release
    if: always()
    permissions: { actions: read, contents: read, deployments: write, issues: write }
    uses: Tam-ma/.github/.github/workflows/release-finish.yml@COMMIT
    with:
      tag: ${{ inputs.tag }}
      jobs: deploy # every release job except start, once more by name
      needs: ${{ toJSON(needs) }}
```

- The first job must be named `start`. Every other release job needs the same `if:` as `deploy`.
- Check out the commit that `start` gives out.
- `finish` compares the results with the list `jobs`. A job that is missing, not in the list or not successful makes the release bad. A part with nothing to do ends green; it is not skipped.
- **Always use "Re-run all jobs", never "Re-run failed jobs".** The answer of `start` holds for one attempt of the run. After a partial re-run `finish` is red and records nothing.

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
    permissions: { actions: read, contents: read, deployments: read, issues: write }
    uses: Tam-ma/.github/.github/workflows/live-check.yml@COMMIT
```

If the release workflow has another file name than `release.yml`, give it here and in `tag.yml` as `release-workflow`.

**5. `.github/not-live.txt`** lists the files that are **not** live. Every other file counts as live, also one nobody thought of. A change of the list itself counts as live, and a file is only not live if both the old and the new list say so. `*` stays inside a folder, `**` crosses folders, `docs/` is everything below `docs`.

```
docs/
**/*.md
tests/
```

**6. Settings.**

- `main`: a merge queue that takes one pull request at a time, and an empty bypass list.
- Required checks on `main`, each from GitHub Actions: `contains newest main`, `e2e / result` and **every check in the list of the jobs `announce` and `report`**, here `unit`. The name `e2e / result` is "calling job / job in the shared workflow", so the calling job must be named `e2e`.
- Tags `v*` can't be moved or deleted. No branch may be created with a name `v*`.
- The environment `production` allows only `main`.

This shows what differs and changes nothing. If the required checks have other names than here, keep your own copy of `scripts/wanted-settings.json` and give it as a second argument.

```sh
GH_TOKEN=$(gh auth token) python3 scripts/show_settings.py owner/repository
```

How a required check behaves in the queue:

| In the queue | GitHub's answer | So |
|---|---|---|
| The job is skipped by its own `if:` | counts as passed | right for fast checks: the queue lands exactly the content they passed on |
| The job is skipped because a job in `needs` failed | counts as passed | a required job with `needs` has `if: always()` and looks at the results itself, like `e2e` |
| Its workflow doesn't run for `merge_group` | stays pending and holds up the queue | every workflow with a required check has `merge_group:` under `on:` and no path or branch filter |

**7. First set-up.** The first tag is always made, whatever changed: it is the starting point, and its release records the first live version. Until then the live check has nothing to compare with and opens its issue after the waiting time.

## Releases

- **What the record means.** `start` records a release as a deployment that is in progress, before any other job runs. `finish` turns that into success or failure. If the end can't be written, the release is red and its record stays in progress; "Re-run all jobs" goes on with the same record. A record says what was released, not whether production is healthy. Checking that is the job of your own release jobs.
- **Which records count.** A record is for the commit of its tag, which is a version tag on `main`, it is written by GitHub Actions, and its success points to the same run as the record, a run of the release workflow on `main`. A record counts as long as GitHub keeps that run.
- **What is live** is what the newest record says, whatever it looks like:

  | The newest record | The live check says |
  |---|---|
  | a success that counts | that tag is live |
  | in progress, for less than `grace-minutes` | waiting |
  | in progress for longer | what is live can't be confirmed, and opens its issue |
  | a failure, or anything else | what is live can't be confirmed, and opens its issue |

  A good release or a good way back ends the last two.
- **A missed start.** If the tag job fails, run it again, or wait for the next merge: it compares with the last tag. If something live differs, everything since then is released together under the number of that later merge; the merge that was missed gets no tag of its own. If the later merge brings the live files back to what the last tag has, there is no tag and nothing to release. A tag that is there but whose release never ran is not started by the next merge: start the release workflow by hand on `main` with that tag, or wait for the next merge with a live change, whose tag contains it. The live check finds both cases. It waits (120 minutes, `grace-minutes`) from the first merge that made `main` differ from what is live, so later merges don't restart the wait. If `main` has the same files as what is live but a newer tag was never released, it counts from the first live change after the live tag. Before the first release it counts from the newest commit that changed something live, and it opens its issue also if there is no tag and no record at all.
- **Going back** releases an earlier tag again. The tag must have a success that counts among the newest 100 records, and only the newest 10 records of that tag are looked at, whether they count or not. An older one is not confirmed, and there is no going back to it. Start the release workflow on `main` with that tag and `going_back`. It is also the way after a release that failed halfway, with the tag that was live before it. `main` stays as it is, so the live check opens its issue, and an issue for a failed release stays open until the newest tag is released well. Going back never closes it, whatever tag it goes to. The next merge with a live change releases `main` again, so the fault must be fixed or reverted there first.
- **Waiting releases.** With `queue: max` at most 100 runs wait; GitHub cancels any more. The same holds for the tag jobs.

## Good to know

- In the merge queue's settings, the limit for merging is not the limit for building. "Maximum pull requests to merge" only says how many land together. For one at a time, "Build concurrency" must be 1 as well.
- The check in the queue decides. The red mark on waiting pull requests is an early notice.
- Put pull requests in the queue as a person or with an app's token. `update-next` doesn't queue anything.
- After `update-next` has pushed, the pull request also shows a run that waits for approval. The checks that count are the ones `update-next` starts; `report-checks.yml` reports them as commit statuses.
- A status refers to the newest run that could report for this commit. An older run, or an older attempt of the same run, is red and changes nothing. If a run was cancelled, its checks stay pending or failed: start them again.
- Use branches in the repository. The checks can't be reported for a pull request from a fork.
- Jobs that run a repository's own code get no write access to statuses, checks, deployments or contents.
- Release secrets belong in the environment, not in the repository.
- Changes to workflow files get a review of their own.
- Tests: `python3 -m unittest discover -s tests`
