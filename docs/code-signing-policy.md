# Code signing policy

:::{important}
LedFx's Windows downloads are not signed yet, so Windows can warn about them. We are preparing to have them signed for free through the SignPath Foundation. This page says how that will work.
:::

Once the releases are signed: Free code signing provided by [SignPath.io](https://about.signpath.io), certificate by [SignPath Foundation](https://signpath.org). Windows will then name "SignPath Foundation" as the publisher.

## What will be signed

- `LedFx.exe` and its setup, for each release.
- Only files that [GitHub Actions](https://github.com/LedFx/LedFx/actions/workflows/ci.yml) builds from a version tag of [LedFx's repository](https://github.com/LedFx/LedFx), on GitHub's own computers. Nobody will be able to hand in a file from their own computer.
- Not the builds of pull requests and of the main branch. Their properties in Windows say "test build".
- Not the libraries of other projects that LedFx needs. They keep the signature of their makers, if they have one.

## Updates

LedFx for Windows can [update itself](installing.md#update-ledfx-on-windows). From 3.0.0 on, each release has a list that names its update, signed with our own keys. LedFx knows the public halves of these keys, and installs only what the list names. This doesn't depend on the signature that Windows looks at.

## Who does what

- **Committers and reviewers:** the [members of the LedFx organisation](https://github.com/orgs/LedFx/people). They can change LedFx's code. When somebody else proposes a change, a member reviews it before it is merged. Renovate, a bot, proposes updates of other projects' packages. Small ones are merged by themselves when all tests pass; a member looks at the others.
- **Approvers:** [Shaun Eccles-Smith](https://github.com/shauneccles). Each release has to be approved before it is signed.

The organisation requires two-factor authentication from all of them.

## Privacy

Our privacy policy is the page [Privacy](privacy.md): what LedFx sends over the internet, to whom, and how to turn it off. It links to the privacy policies of the services that LedFx uses.

## Check a download

From 3.0.0 on, every release will have a file with the checksums of its downloads. A proof from GitHub of which commit they were built from comes with it. [How to check them](developer/release_automation.md#verify-provenance) works with and without a signature.

## Report a problem

Does a file say that it is from LedFx, but you doubt it, or does it do something it shouldn't? Please [open an issue](https://github.com/LedFx/LedFx/issues), or [report it privately](https://github.com/LedFx/LedFx/security/advisories/new) if it is a security problem.
