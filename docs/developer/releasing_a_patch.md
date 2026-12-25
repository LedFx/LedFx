# Releasing a patch

A patch release ships selected fixes for a stable release while main goes on to the next one. It comes from a maintenance branch, such as `release/2.2`, and goes through the same tag run as every release. It keeps the format of the config and the API of the release before it. The examples are for 2.2.2, after 2.2.1.

## Select and backport fixes

```bash
git fetch origin --prune --tags
git log --reverse --oneline v2.2.1..origin/main
git worktree add -b release/2.2.2 ../ledfx-2.2.2 origin/release/2.2
cd ../ledfx-2.2.2
```

Look at each candidate with `git show <commit>`, and write into the pull request what you took and what you left out. Backport with `git cherry-pick -x <commit>`, with the tests of the fix. If a fix uses parts that only main has, adapt it to the older code or leave it out. Don't bring over a refactor to make a cherry-pick apply.

### What `release/2.2` lacks

2.2.1 was published by older jobs, and `release/2.2` still has them. Its job `docker-latest` moves Docker's `latest` to whatever it publishes, also when a newer release is out. Before the next tag there, bring over from main:

- the job `publish-release` of `ci.yml`, in place of `github-release`, `pypi` and `docker-latest`. The artifacts that it reads are there already
- `[tool.release-ci]` in `pyproject.toml`
- `release-notifications.yml`. The scripts that it runs come from main

A tag runs the workflows of its own commit, so main's don't help.

## Configure release please for the maintenance branch

`release/2.2` is set up. The first patch of another version needs a branch from its tag:

```bash
git branch release/3.0 v3.0.0
git push origin release/3.0
```

Its first backport pull request also changes two files, on that branch only:

- `.github/workflows/release-please.yml` names the branches twice, in `push.branches` and in the `if` of the job. Both need the new one: for any other branch the job is skipped, also in a manual run.
- `release-please-config.json` gets `"versioning": "always-bump-patch"`. Main keeps the default. This only sets the number: it doesn't make a breaking change safe.

Leave `draft: true`, `force-tag-creation: true` and the token of the GitHub App as they are. The tag has to be there while the release is still a draft, and what the default `GITHUB_TOKEN` creates starts no other workflow, so neither CI for the release PR nor the tag run. More is in the documentation of release-please on [several branches](https://github.com/googleapis/release-please-action#supporting-multiple-release-branches).

## Prepare the frontend and release notes

Leave the version alone in the backport pull request: release-please writes it, into `pyproject.toml`, `ledfx/consts.py`, `uv.lock` and `.release-please-manifest.json`. Change dependencies only if a fix needs it, then check with `uv lock --check`.

The page in `ledfx_frontend/`, the classic one from 3.0.0 on, has a version of its own, which release-please doesn't touch. If it stays behind, the page shows the old version and offers the patch as an update. When nothing else in the page changes, relabel it in the backport pull request:

```bash
python3 tools/bump_frontend_version.py 2.2.1 2.2.2
```

The tool changes the checkout it lies in, or the one that `--root` names. It also gives the main script a new name and puts that into `index.html`, `asset-manifest.json` and `service-worker.js`. That is needed: `service-worker.js` lists the script without a revision, so a browser that had the page before would keep the old script under the old name. From 3.0.0 on it also sets `label` in `BUILD_INFO.json`, and `tools/update_frontend.py check` fails when the two differ. If the tool doesn't find the version in the script, look at how the new bundle has it.

Afterwards the old name must be nowhere in `ledfx_frontend/`. Open the page in a browser that had the old one, and look at the version in its header.

If the page has other changes, and the branch has the workflow **Frontend update** (from 3.0.0 on): push the patch branch, run the workflow from it, and give its `label` input the new version. It opens a pull request into the branch that it ran from. Merge that one first, and get it with `git pull --ff-only`.

## Validate the maintenance branch

Run the branch's own hooks and tests:

```bash
uv sync --frozen --python 3.12 --group dev
uv run --frozen prek run --all-files
uv run --frozen pytest -v --timeout=120
```

Then open the pull request against the maintenance branch:

```bash
git push -u origin release/2.2.2
gh pr create --base release/2.2 --head release/2.2.2 \
  --title 'fix: backport fixes for 2.2.2' --body-file pr.txt
```

Wait for its CI, which tests every Python and builds for every platform. No ruleset covers `release/*`: GitHub also merges there without `CI passed`, so look yourself. A push to the branch starts no CI. To test it without a pull request:

```bash
gh workflow run ci.yml --ref release/2.2.2
```

## Merge the release please PR

After the merge, release-please opens a release PR into `release/2.2`. To start it by hand:

```bash
gh workflow run release-please.yml --ref release/2.2
gh pr list --base release/2.2
```

Check that the version is right in all four files, and that the page has it already.

GitHub squashes the backport pull request into one commit, so release-please has one line for all fixes. Write them out by hand, in two places: `CHANGELOG.md` on the branch of the release PR, and the description of that PR, from which the notes of the GitHub release come. Do it last, as the next push to `release/2.2` can write both again. Leave the PR's labels as they are: release-please finds it by them.

If the PR is a draft, mark it ready for review: CI runs for it only then (see [Before merging the release PR](release_automation.md#before-merging-the-release-pr)). Once `CI passed` is green, merge it. release-please then makes the tag `v2.2.2` and the draft of the release. Don't make a tag, raise the manifest or publish the draft by hand.

## Publish the tested artifacts

The tag starts `ci.yml`, whatever branch its commit is on. The run stops if the tag isn't the version in `pyproject.toml`. Wait for `CI passed`, then approve the deployment to `production`.

What is published in which order, what becomes "latest" and how to retry is in [Release publication and Discord recovery](release_automation.md#publication-and-retries). A patch of an older version leaves "latest" where it is. A patch doesn't move Docker's `edge`.

## Verify the published release

- The GitHub release is public. It has the portable Windows version, the Windows setup, macOS for ARM64 and for Intel, and the file with their checksums.
- PyPI has the version, and both registries have its image for AMD64 and ARM64.
- The page from `ledfx_frontend/` in the packaged LedFx shows the version.

If a job failed, rerun the failed jobs of the same tag run, so that they use the tested files. Never move a tag to other code.
