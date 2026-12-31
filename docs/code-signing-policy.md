# Code signing policy

:::{important}
LedFx's Windows downloads are not signed yet, so Windows may warn you about them. We are preparing to have them signed for free through the SignPath Foundation. This page explains how that will work.
:::

Once the releases are signed: Free code signing provided by [SignPath.io](https://about.signpath.io), certificate by [SignPath Foundation](https://signpath.org). Windows will then show "SignPath Foundation" as the publisher.

## What will be signed

- `LedFx.exe` and its installer, for each release.
- Only files that [GitHub Actions](https://github.com/LedFx/LedFx/actions/workflows/ci.yml) builds from a version tag of [LedFx's repository](https://github.com/LedFx/LedFx), on GitHub's own computers. Nobody will be able to submit a file from their own computer.
- Not builds of pull requests or of the main branch. Their file properties in Windows say "test build".
- Not the libraries of other projects that LedFx needs. They keep their makers' signatures, if they have any.

## Updates

LedFx for Windows can [update itself](installing.md#update-ledfx-on-windows). From 3.0.0 on, each release has a list naming its update, signed with our own keys. LedFx has the public halves of these keys, and only installs what the list names. This doesn't depend on the signature that Windows checks.

## Who does what

- **Committers and reviewers:** the [members of the LedFx organization](https://github.com/orgs/LedFx/people). They can change LedFx's code. When somebody else proposes a change, a member reviews it before it is merged. Renovate, a bot, proposes updates to other projects' packages. Small ones are merged automatically when all tests pass; a member reviews the rest.
- **Approvers:** [Shaun Eccles-Smith](https://github.com/shauneccles). Each release has to be approved before it is signed.

The organization requires two-factor authentication from all of them.

## Privacy

Our privacy policy is the [Privacy](privacy.md) page: it covers what LedFx sends over the internet, to whom, and how to turn it off. It links to the privacy policies of the services that LedFx uses.

## Check a download

From 3.0.0 on, every release will have a file with the checksums of its downloads. It comes with proof from GitHub of which commit they were built from. [How to check them](developer/release_automation.md#verify-provenance) works with and without a signature.

## Report a problem

Does a file claim to be from LedFx, but you have doubts, or does it do something it shouldn't? Please [open an issue](https://github.com/LedFx/LedFx/issues), or [report it privately](https://github.com/LedFx/LedFx/security/advisories/new) if it is a security problem.
