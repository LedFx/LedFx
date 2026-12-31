# Release publication and Discord recovery

release-please owns the version, the changelog, the tag and the draft of the GitHub release.
The tag's CI run builds and smoke-tests everything, and one approval of the environment
`production` promotes what it tested. The job `publish-release` in
[`ci.yml`](../../.github/workflows/ci.yml) checks the files, publishes the Python package and
the versioned Docker images, verifies the signed provenance, uploads the archives and makes the
GitHub release public last. `release: published` then starts the messages to Discord in a
workflow of their own, so a fault there can't publish anything again. A final version also
starts the release of [LedFx's app for Home Assistant](https://github.com/LedFx/home-assistant-app),
with [`home-assistant-app.yml`](../../.github/workflows/home-assistant-app.yml).

## Before merging the release PR

The release PR stays a draft until its release. release-please pushes to it
after every merge to main, and CI runs nothing for those pushes. The required
check `CI passed` is then missing, and GitHub doesn't merge a draft.

To release:

1. Run the full CI on main, as described below.
2. Mark the PR ready for review. That starts the full CI on its newest commit,
   with the macOS jobs. A merge to main pushes to the PR again, and CI then
   starts again too, so hold other merges back until the release PR is merged.
3. Once `CI passed` is green on its newest commit, and nothing else waits in the
   merge queue, choose **Merge when ready**. The queue tests the PR on top of
   main and merges it. release-please then makes the tag, and the tag run tests
   and builds everything again.

release-please looks at the newest 500 commits only. If main has more since the last release, the
older ones are missing in the changelog and in the notes, breaking changes too. The log of its run
then says `Expected 1 commits, only found 0`. `commit-search-depth` in
`release-please-config.json` raises that number, but GitHub refuses a release whose text is longer
than 125,000 characters.

To write the notes yourself, change the PR's description between its two lines `---`, and leave
the heading with the version: that text becomes the release. The next merge to main overwrites it,
and what you changed in `CHANGELOG.md` too, so do this last.

To put the release off, convert the PR back to a draft. Other pull requests run
CI as drafts too, and once more when they are marked ready: GitHub looks for
`CI passed` only in the newest run on the commit.

## Release a candidate

A candidate, such as `3.0.0rc1`, lets people try a version before it is final. At its first candidate,
a version gets a branch of its own: `release/3.0` for 3.0.0. All its candidates come from there, and so
does the final version. **Main stays open** and goes on to the next version, so nobody's work has to wait.
A version without candidates needs no branch.

### Cut the branch

Take a commit of main that has passed the full CI:

```bash
git fetch origin
git push origin COMMIT:refs/heads/release/3.0
```

release-please opens a release PR for the new branch by itself. It stays a draft until 3.0.0. Leave out
[`always-bump-patch`](releasing_a_patch.md#configure-release-please-for-the-maintenance-branch) until then,
or it would be 2.2.1.

On main, release-please has to begin its next list of changes here. Without that it would offer 3.0.0 a
second time. In a pull request to main, `.release-please-manifest.json` gets `"3.0.0"`, and
`release-please-config.json` gets `"last-release-sha": "COMMIT"`. Without this block at the end of its
description, main would offer 3.0.1 until its first `feat`:

```
BEGIN_COMMIT_OVERRIDE
chore: main goes on to 3.1

Release-As: 3.1.0
END_COMMIT_OVERRIDE
```

`Release-As` alone is lost, as GitHub adds `Co-authored-by` after it. release-please reads the block from the
pull request, so it can be mended after the merge too. The release PR of main is then the one of 3.1.0. It
stays a draft too.

The same pull request gives main the version that comes next. `-dev0` says that it isn't out:

```bash
python3 .github/scripts/release_commit.py --write 3.1.0-dev0
```

A pull request to the new branch does the same there with `3.0.0`, **without** `-dev0`. The release PR then
changes only `CHANGELOG.md` and the manifest, and can be copied back to main.

Then make the label for [the copies](#copy-fixes-to-it):

```bash
gh label create "copy to release/3.0" --description "Gets a copy on release/3.0 once it is on main"
```

An admin gives the new branch a merge queue like main's. The rules for `release/*` can't have one: GitHub
wants the whole name of the branch. This copies main's settings:

```bash
QUEUE=$(gh api repos/LedFx/LedFx/rulesets --jq '.[] | select(.name == "main: merge queue") | .id')
gh api repos/LedFx/LedFx/rulesets/$QUEUE --jq '{target, enforcement, bypass_actors, rules,
    name: "release/3.0: merge queue",
    conditions: {ref_name: {include: ["refs/heads/release/3.0"], exclude: []}}}' |
  gh api -X POST repos/LedFx/LedFx/rulesets --input -
```

Docker's `edge` and [the docs of "latest"](https://docs.ledfx.app/en/latest/) follow main. From now on they
show the next version, not the candidate.

### Copy fixes to it

After the first candidate only fixes and texts go into the version. **Each goes to main first**, then is
copied, so that the next version can't lack it. Give its pull request to main the label
`copy to release/3.0`, before the merge or after it. Once it is merged,
[`copy.yml`](../../.github/workflows/copy.yml) opens a pull request with that one change to `release/3.0`. It
goes into that branch's merge queue by itself when `CI passed` is green.

What can't be copied gets the label `copy by hand`, and a comment there says why: it doesn't fit, or it
changes a workflow, which our app may not. Copy it as the comment says, open the pull request to
`release/3.0` yourself, and take the label off. If a fix only needed another one that wasn't there yet, take
`copy to release/3.0` off and put it on again once that one is.

Before a candidate, look at what is still open:

```bash
gh pr list --base release/3.0  # the release PR alone, or somebody has to help
gh pr list --state merged --label "copy by hand"  # nothing
```

### Make the candidate

release-please can't make one: it reads `3.0.0rc1` as `3.0.0`. So an admin makes it by hand, and the
release PR stays as it is. Change nothing but the version:

```bash
git fetch origin
git switch -c candidate/3.0.0rc1 origin/release/3.0
python3 .github/scripts/release_commit.py --write 3.0.0rc1
git commit -am "chore: release 3.0.0rc1"
git tag v3.0.0rc1
python3 .github/scripts/release_commit.py v3.0.0rc1
```

The last command is the check that the tag run makes too. It refuses a tag whose commit is neither
on main nor on `release/*`. Only a candidate may be beside them, with nothing changed but the version in
`pyproject.toml`, `ledfx/consts.py` and `uv.lock`. It guards against mistakes, not against an admin: a
tag brings its own copy of the workflow and of the check.

Don't merge the candidate's branch, not even into `release/3.0`: release-please couldn't make
`3.0.0` out of `3.0.0rc1` in `ledfx/consts.py`.

Write the notes into a file, with what to try and what may go wrong. Then push the tag, and make the
draft that release-please would make for a final release:

```bash
git push origin v3.0.0rc1
gh release create v3.0.0rc1 --repo LedFx/LedFx --verify-tag --draft --prerelease \
  --title v3.0.0rc1 --notes-file notes.md
```

The tag run then builds and tests everything, and waits for the approval, as for every release. The
candidate goes to GitHub as a prerelease, to PyPI, and to both Docker registries, where `latest`
stays and [`rc`](#dockers-tag-rc) moves to it. On Discord it gets one message in the thread for candidates.

That message takes two lists from the notes: what is new, from the heading that begins with "New since", and what to
try, from "What to try". It shows only what is **bold at the beginning of a point**, the first five and the first three.
So let those words make sense alone.

A LedFx that is a candidate finds the next candidate of the same version by itself, and the final
version once it is out. All others hear only of final versions.

### Release the final version

As [above](#before-merging-the-release-pr), with the release PR of `release/3.0`, and with `release/3.0`
wherever it says main.

Once it is published, bring its list of changes to main: give the merged release PR the label `copy to main`.
[`copy.yml`](../../.github/workflows/copy.yml) then does the rest, as for a fix. Main keeps its own version,
which is higher. Do it before main has the list of anything newer, or it doesn't fit and you do it by hand: put
the section of the version into main's `CHANGELOG.md`, above the next older one. The list of a patch, such as
3.0.1, mostly goes by hand.

The branch stays, [for patches](releasing_a_patch.md). A fix that was copied is in the lists of both
versions: take it out of the later one, in its release PR, as the last step.

## What CI runs

Pull requests to main run the macOS jobs only when they change macOS packaging,
macOS-only code, the macOS jobs in `ci.yml` or a dependency with a macOS wheel or
macOS code, because GitHub's macOS runners are scarce. The merge queue and main
leave jobs out as well:

| Run | Jobs |
| --- | --- |
| [Merge queue](developer.md#the-merge-queue) | Lint, OpenAPI spec, the web UI's tests, Home Assistant's, tests on Ubuntu (Python 3.11 and 3.15) and Windows (3.14), and a Docker build that publishes nothing |
| Merge to main | Docker, which publishes `edge`. The queue's other jobs run too if the queue hasn't tested that very commit |
| Once a night, if main has changed, and on Sundays in any case | Lint, all macOS jobs, tests on Ubuntu (3.12 as a candidate, 3.13 as a final release, and 3.14) and Windows (3.11 and 3.15), the web UI's browser tests in Firefox and WebKit (Safari's engine), the Windows build, the Python package and the install script |
| Tag, manual run, release PR marked ready | Everything |

A release branch has the same for its pull requests and its merge queue, but no nightly run and no `edge`.
Its pull requests never run the macOS jobs, as what they bring was in main first. Macs, the other Pythons and
the packages are tried there only by the run of a tag, or by hand with `--ref release/3.0`.

If the nightly run fails, an issue named "The nightly CI run on main fails" is
opened or updated. The next nightly run that passes closes it. A run that failed
only because GitHub had no machine for some jobs opens no issue: the summary of
its **Runner retry** run lists them. The third nightly run in a row that fails
opens one all the same.

So a fault on macOS can be up to a day old when you want to release. Run the full
CI on main first, and merge the release PR only once it passes:

```bash
gh workflow run ci.yml --repo LedFx/LedFx --ref main
```

The tag run then builds every platform again, and nothing is published unless
all of them pass.

Before a release, in its pull request and in a manual run, an installed LedFx also updates itself to the new
build, as with the button on its page: `.github/scripts/check_update.py`. First it is offered what it must
refuse, such as a wrong signature. It is the newest release before this one that can update itself. No
release gets a dev version such as `3.1.0-dev0`, so on main it is an older LedFx made from the same code. The run's notice says which.

`CI passed` compares each job with what the run planned, and its log lists every
result. It also fails when a job got no machine and GitHub cancelled it.
`runner-retry.yml` re-runs such jobs up to twice. After that, choose **Re-run
failed jobs** on the run's page. Pull requests other than the release PR don't
wait for a macOS machine that never comes, and their macOS jobs aren't re-run once
`CI passed` is green. A macOS job that failed still stops them.

## The install script

`installer/install.sh` installs and updates LedFx on Raspberry Pi OS, Debian and Ubuntu, for people who
type `curl -sSL https://install.ledfx.app/ | bash`. It runs with `sudo` on their computers, so a merge
to main must not reach them. The docs carry a copy, and Read the Docs moves its version `stable` to the
newest release: [docs.ledfx.app/en/stable/install.sh](https://docs.ledfx.app/en/stable/install.sh) is that
release's script, and [latest](https://docs.ledfx.app/en/latest/install.sh) is main's.

**So far `install.ledfx.app` leads to an older copy, `installers/ledfx-pypi.sh` on the main branch of
[ledfx-tools](https://github.com/LedFx/ledfx-tools).** That one stays as it is: make changes here. Once a
release has the script, the owner changes the redirect at Cloudflare to
`https://docs.ledfx.app/en/stable/install.sh`, and the other copy goes.

CI installs the newest LedFx from PyPI with it in Debian, and updates that to the wheel it has just
built: `.github/scripts/check_install.sh`.

## Credentials and approvals

The workflows act as the GitHub App `ledfx-automation`. Each job asks for only the permissions
that it needs. For a release the App needs these:

| Repository permission | Access | Used for |
| --- | --- | --- |
| Contents | Read/write | release-please's tag and draft, the publication, the state of the Discord messages, the branches of copies |
| Attestations | Read/write | Store and verify the provenance |
| Pull requests | Read/write | The release PR, the copies |
| Issues | Read/write | release-please's labels |
| Metadata | Read (automatic) | |

What strangers can start acts as a second App, `ledfx-helper` (LedFx Helper): the answers to `/assign`
and the reminders on issues. It can read and write Issues and Pull requests, nothing else. It is
installed on all repositories of the organization. Each token that these workflows make is for
`LedFx/LedFx` alone. [LedFx Helper on Discord](https://github.com/LedFx/discord-bot) acts as the same App,
with a key of its own: it makes issues for people without a GitHub account. When one of them takes a
report down, `take-down-report.yml` moves it to the private repository `LedFx/taken-down`, as
`ledfx-automation`.

The job `publish-release` also gives its workflow token `id-token: write`, for signing and for
PyPI, and `packages: write`, for GHCR.

GitHub blocks the event `pull_request_target` in public repositories. `copy.yml` needs it, for the pull requests
of forks. So an admin has made a policy for it under **Settings > Actions > Policies**. It allows only that event,
and only for that file. **Don't widen it:** in a workflow that runs the code of a pull request, the event would
give our tokens away.

These are secrets of the organization:

- `AUTOMATION_APP_CLIENT_ID` and `AUTOMATION_APP_PRIVATE_KEY`, those of `ledfx-automation`
- `HELPER_APP_CLIENT_ID` and `HELPER_APP_PRIVATE_KEY`, those of `ledfx-helper`
- `DISCORD_ANNOUNCEMENTS_WEBHOOK` and `DISCORD_RELEASETHREAD_WEBHOOK`. The second has to be the
  webhook of a forum or media channel. Both have to be on the same Discord server, as the
  announcement links to the thread (`<#thread-id>`)
- `SHAUNS_OPENROUTER_KEY`, for the summary. Without it the announcement has a fixed text

The repository variable `OPENROUTER_MODEL` chooses another model than `openrouter/auto`.
`DISCORD_CANDIDATES_THREAD` is the id of the Discord thread for candidates. Make that thread once, in
the channel of `DISCORD_RELEASETHREAD_WEBHOOK`. To copy its id, turn on Discord's developer mode.
Docker Hub's login, `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN`, is in the repository's secrets.

`UPDATE_SIGNING_KEY` signs updates: [see below](#the-signature-of-an-update). It is a secret of the
environment `production`, so no job gets it before the approval, and only one step of
`publish-release` sees it.

PyPI has no token: its Trusted Publishing trusts the workflow `ci.yml` of `LedFx/LedFx` in the
environment `production`. It doesn't take a reusable workflow, so the upload has to stay in
`ci.yml` itself.

`production` takes only `v*` tags, and one of its reviewers has to approve, also for an admin. A
ruleset keeps everyone but admins from moving or deleting a `v*` tag.

## Publication and retries

The action [LedFx/release-ci](https://github.com/LedFx/release-ci) checks identity, checksums and
provenance, and what a retry finds. `[tool.release-ci]` in
[`pyproject.toml`](../../pyproject.toml) names the four archives, the update for the Windows app with its signed list, the file with the
checksums, and the Docker images. The builds, the approval, the tokens, the upload to PyPI and the
signing stay in `ci.yml`. `ci.yml` uses the action four times, by commit: `tests/test_release_workflows.py` holds
that it is the same one each time.

Its phases are `prepare`, `check-upload`, `promote` and `finalize`. They share a snapshot of the
release's identity and of the hashes of its files, which `prepare` makes. `check-upload` reads the
checksums at PyPI again right before the upload, as that skips files that are there. The job keeps
the snapshot and the signed attestations as an artifact of the run.

The action needs release-please's draft with release notes, a tag that leads to the tested commit,
exactly the files that `pyproject.toml` names, and the wheel and the sdist. It never makes a tag
or release notes. Files that are missing in the draft are uploaded. A file that is already at
GitHub or PyPI must have the checksum of the local one, or the publication stops: nothing is
deleted or replaced. A versioned Docker image must consist of the tested AMD64 and ARM64 images. A
failed login or network is an error, not a missing file.

Rerun failed publication jobs from the **same tag run**, so that they use the tested files. GitHub,
PyPI and the registries have no transaction in common: a failed run can leave files in the draft
or a published package, and the rerun goes on from what it finds. Once the GitHub release is public,
a rerun only verifies. If it finds other content under a version that is out, look for the cause.
Don't move the tag or replace a published file.

A rerun doesn't help when zizmor, in the job Lint (prek), names a fault in an action that became
known after the tag: the tag keeps the old action. That version stays unpublished. Update the
action on main in a pull request titled `fix(deps): ...`. Then:

- **A version from main:** release the next one, which release-please proposes.
- **A candidate:** [copy the update](#copy-fixes-to-it) to its branch by hand, as it changes a
  workflow, and [make the next candidate](#make-the-candidate), such as `3.0.0rc2` after `3.0.0rc1`.
- **A final version or a patch from a branch such as `release/3.0`:** copy the update there in the
  same way, and release the next patch, which release-please proposes for that branch.

The notes of the next version begin at the tag of the unpublished one. So, as the last step before
you merge its release PR, copy the notes from the unpublished draft into the PR's description,
between its two lines `---`. For a candidate you write the notes yourself.

Publications of several tags wait for each other. A version `vMAJOR.MINOR.PATCH` becomes "latest"
at GitHub and Docker only when no newer stable release exists, not even as a draft. So `v2.2.2`
stays without "latest" once `v3.0.0` has a draft, and still gets its downloads and Docker tags. An
abandoned draft of a newer version holds "latest" back until somebody deletes it. Prereleases never
become "latest", and don't hold it back.

Don't edit the draft, move the tag or push these Docker tags while a publication runs. The action
checks again before each step, but neither GitHub nor the registries can check and write in one.

### Docker's tag `rc`

`rc` is for testers. In both registries it is the newest version that is out, candidates included:
`3.0.0rc2`, then `3.0.0rc3`, then `3.0.0`. A patch of an older version doesn't move it back.

[`docker-rc.yml`](../../.github/workflows/docker-rc.yml) moves it once the GitHub release is public. It
builds nothing: `rc` gets the digest of that version's image, so the image's provenance holds for it too.
If the run fails, the release is out all the same, but `rc` may still be the version before, in one registry
or in both. Then start it by hand. It finds the version itself, and moves `rc` in both:

```bash
gh workflow run docker-rc.yml --repo LedFx/LedFx --ref main
```

## The signature of an update

LedFx for Windows updates itself only with what we signed. A release has two files for that:

- `LedFx-<version>-full.nupkg`, the package that LedFx installs. The Windows build makes it.
- `LedFx-<version>-update.json`, the list that names it: version, size and SHA-256, with two
  signatures, ECDSA with P-384 and ML-DSA-87. LedFx asks for both to be valid.
  `ledfx/update_list.py` describes the format.

After the approval, `publish-release` signs with `.github/ci_scripts/sign_update.py`, before any action
that isn't GitHub's own runs in that job. The script installs nothing: Python and OpenSSL of Ubuntu 26.04
are enough. Without a valid signature by a key that LedFx knows, the job stops, and nothing is published.
A rerun signs again and gives the same file.

Every build of the Windows app tries that in the job `try-signing`: the same steps on the same kind of
machine, with a key that is made there and thrown away, and then LedFx's own check. To try it without a
release, run the full CI on a branch:

```bash
gh workflow run ci.yml --repo LedFx/LedFx --ref BRANCH
```

### See whether the secret is the right key

GitHub shows nobody a secret, so only a signature tells whether `UPDATE_SIGNING_KEY` belongs to a key in
`ledfx/update_source.json`. The workflow **Check the signing key** makes one, before a release needs it. It
signs a made-up update of version 0.0.1, which no LedFx takes, lets LedFx check it, and publishes nothing.

`production` takes only `v*` tags, so an admin lets main in for this one run:

1. Open **Settings > Environments > production**. Under **Deployment branches and tags**, add the branch
   `main`.
2. Start the workflow:

   ```bash
   gh workflow run check-signing-key.yml --repo LedFx/LedFx --ref main
   ```

3. Open the run under **Actions**, approve it, and wait until it has ended.
4. Take `main` out of the list again, whatever came of the run. Only the `v*` tags may stay in it.

With a release tag that has this workflow, only steps 2 and 3 are needed, with `--ref v3.0.0rc1` for example.

The run's last step says which key signed. If it is the spare, that one isn't offline any more: replace it. If
the step **Sign it** fails with "The signing key is not in ledfx/update_source.json", the secret is of
another key.

### The keys

There are two, and their public halves are in `ledfx/update_source.json`. LedFx takes an update that one of
them signed. The first signs the releases. The second is the spare: it stays offline, with whoever
publishes LedFx, for the day when the first is lost or stolen.

`tools/new_update_key.py` makes a key and says where each half goes. It needs only uv, not a checkout. Do
that on your own computer, never in a workflow. `--check` says whether a copy of a key is whole: do that
with the spare now and then.

- **The first key is lost.** Put the spare into `UPDATE_SIGNING_KEY`: it signs from then on, and every LedFx
  knows it. Make a new key, which is the next spare, and put its public half in the place of the lost one's.
- **The first key is stolen.** Do the same at once. LedFx from before that release still trusts the stolen
  key, so say in the notes that people should update soon.
- **Both are lost.** No LedFx out there can update itself any more. Everybody needs a new setup.

## Verify provenance

The job `publish-release` signs the provenance of every file of the release, the wheel, the sdist, and the image in both registries. Before Docker's `latest` moves and
the GitHub release goes public, it verifies for each of them the repository, the workflow, the tag,
the commit, and that a machine of GitHub's signed it. PyPI has attestations of its own too. Releases
up to 2.2.1 have neither provenance nor the file with the checksums.

`LedFx-<version>-SHA256SUMS.txt` has the SHA-256 of each file. It shows that a
download is complete and unchanged; who built it is what the provenance shows. On
Linux or in Git Bash, next to the downloaded file:

```bash
sha256sum --check --ignore-missing LedFx-3.0.0-SHA256SUMS.txt
```

On Windows, `Get-FileHash LedFx-3.0.0-win-x64.zip` prints the number to compare.

For the provenance of a downloaded file, substitute the tag and commit of the release:

```bash
gh attestation verify LedFx-3.0.0-win-x64.zip \
  --repo LedFx/LedFx \
  --signer-workflow LedFx/LedFx/.github/workflows/ci.yml \
  --source-ref refs/tags/v3.0.0 \
  --source-digest RELEASE_COMMIT_SHA \
  --deny-self-hosted-runners
```

For an image, use its digest. A tag such as `latest` can move:

```bash
gh attestation verify oci://ghcr.io/ledfx/ledfx@sha256:IMAGE_DIGEST \
  --repo LedFx/LedFx \
  --signer-workflow LedFx/LedFx/.github/workflows/ci.yml \
  --source-ref refs/tags/v3.0.0 \
  --source-digest RELEASE_COMMIT_SHA \
  --deny-self-hosted-runners
```

The attestations show which workflow published these bytes from which commit, not that the source or its
dependencies are good. More is in [GitHub's guide](https://docs.github.com/en/actions/how-tos/secure-your-work/use-artifact-attestations/use-artifact-attestations)
and at the [command](https://cli.github.com/manual/gh_attestation_verify).

## Notification delivery

`release-notifications.yml` reads the published release and runs
`.github/ci_scripts/announce_release.py` from main. That posts the release notes to a new thread,
in several messages if it is long. Then it asks OpenRouter for the highlights, and posts them as the
announcement with links to the release and the thread. If OpenRouter fails, the announcement has a
fixed text. The messages can't ping anybody.

A candidate gets one short message instead, in the thread that `DISCORD_CANDIDATES_THREAD` names: that
it is for testing, to export the settings first, and where to download it and to report faults. If the
variable is missing, the workflow fails and nothing is sent. Set it, and retry as below.

What was delivered is kept on the branch `automation/release-notifications`, in
`releases/<GitHub-release-id>.json`: ids, hashes, the text of the announcement and the progress, but
no secrets. The script makes the branch if it isn't there, so no ruleset may keep the App from
writing to it.

The script saves what it is about to send **before** it sends, and the id of the message **after**
Discord has confirmed it. A retry skips what is confirmed. What Discord clearly refused can be sent
again. After a timeout, a lost confirmation or an error in saving, the script stops, because the
message may be there.

:::{warning}
Don't change the notes of a release, or its list of files, until it is announced. Their hash is in
the state, and a retry refuses a release that has another one.
:::

To retry, from main:

```bash
gh workflow run release-notifications.yml --repo LedFx/LedFx --ref main \
  -f tag=v3.0.0
```

If the retry says that a delivery is pending, look in Discord whether the message is there, and
edit the state file on the branch. Discord's developer mode shows the ids of messages and threads.

- `pending.kind` is `chunk`, and the message is there: append its id to `message_ids`. If
  `pending.index` is 0, also set `thread_id` to the id of the new thread. Set `pending` to
  `null`.
- `pending.kind` is `announcement`, and it is there: set `announcement.id` to its id, and
  `pending` to `null`.
- The message isn't there: set only `pending` to `null`. The next run sends it.

Then start the workflow again. Change nothing else in the file, as the script refuses a state that
doesn't fit the release, and don't delete it: everything would be sent again.

To see the messages without sending them:

```bash
git show v3.0.0:pyproject.toml > pyproject-3.0.0.toml
gh api repos/LedFx/LedFx/releases/tags/v3.0.0 > release.json
GITHUB_REPOSITORY=LedFx/LedFx python3 .github/ci_scripts/announce_release.py \
  release.json pyproject-3.0.0.toml --dry-run
```

With `SHAUNS_OPENROUTER_KEY` in the environment, this asks OpenRouter too.

## Maintenance branches

A tag runs the workflows of its own commit, `release-notifications.yml` included. What a maintenance
branch needs from main before its next tag is in [Releasing a patch](releasing_a_patch.md).
