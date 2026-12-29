<script lang="ts">
	import PageSection from '$lib/components/page-section.svelte';
	import BookOpenIcon from '@lucide/svelte/icons/book-open';
	import BugIcon from '@lucide/svelte/icons/bug';
	import CodeIcon from '@lucide/svelte/icons/code-xml';
	import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';
	import FileArchiveIcon from '@lucide/svelte/icons/file-archive';
	import ExternalLinkIcon from '@lucide/svelte/icons/external-link';
	import MessagesSquareIcon from '@lucide/svelte/icons/messages-square';
	import ScaleIcon from '@lucide/svelte/icons/scale';
	import SparklesIcon from '@lucide/svelte/icons/sparkles';
	import { AUTHORS, type Author } from '$lib/authors';
	import BrandMark from '$lib/components/brand-mark.svelte';
	import CopyButton from '$lib/components/copy-button.svelte';
	import OutsideLink from '$lib/components/outside-link.svelte';
	import PageHeader from '$lib/components/page-header.svelte';
	import UpdateCheck from '$lib/components/update-check.svelte';
	import { ParaglideMessage } from '@inlang/paraglide-js-svelte';
	import { docsUrl } from '$lib/docs';
	import { m } from '$lib/paraglide/messages.js';
	import { knownOf, reportUrl } from '$lib/problem-report';
	import { href } from '$lib/router.svelte';
	import { useLedFx } from '$lib/state/ledfx.svelte';

	const ledfx = useLedFx();
	const system = $derived(ledfx.system!); // read before any page shows

	const known = $derived(knownOf(system, ledfx.updates));

	const GITHUB = 'https://github.com/LedFx/LedFx';
	const links = $derived([
		{
			icon: BookOpenIcon,
			name: m.about_link_guide(),
			about: m.about_link_guide_about(),
			url: docsUrl(system)
		},
		{
			icon: MessagesSquareIcon,
			name: m.about_link_discord(),
			about: m.about_link_discord_about(),
			url: 'https://discord.gg/xyyHEquZKQ'
		},
		{
			icon: BugIcon,
			name: m.about_link_problem(),
			about: m.about_link_problem_about(),
			url: reportUrl(known)
		},
		{
			icon: FileArchiveIcon,
			name: m.page_report_file(),
			about: m.about_link_report_file_about(),
			url: href({ name: 'report-file' }),
			isHere: true
		},
		{
			icon: SparklesIcon,
			name: m.shared_whats_new(),
			about: system.is_release
				? m.about_link_news_about({ version: system.version })
				: m.about_link_news_about_unreleased(),
			url: `${GITHUB}/releases${system.is_release ? `/tag/v${system.version}` : ''}`
		},
		{
			icon: CodeIcon,
			name: m.about_link_code(),
			about: m.about_link_code_about(),
			url: GITHUB
		}
	]);

	/** What it is, its value, and whether that is the same in every language. */
	const details = $derived<[string, string, boolean?][]>([
		[m.about_version(), known.version],
		[m.about_commit(), system.github_sha?.slice(0, 9) ?? m.about_unknown(), !!system.github_sha],
		[m.about_system(), known.system, true],
		[m.about_installed(), known.install ?? m.about_unknown()],
		[m.about_python(), system.python_version, true],
		[m.about_sendspin(), system.features.sendspin ? m.about_available() : m.about_not_available()],
		[m.about_flac(), system.features.snapcast_flac ? m.about_available() : m.about_not_available()],
		[m.about_browser(), navigator.userAgent, true]
	]);
</script>

{#snippet person({ name, url }: Author)}
	<li>
		<a
			href={url}
			target="_blank"
			rel="noreferrer"
			translate="no"
			class="inline-flex min-h-9 items-center rounded-full border bg-card px-3 text-sm font-medium hover:bg-accent"
		>
			{name}
		</a>
	</li>
{/snippet}

<PageHeader
	back={{ to: href({ name: 'settings' }), label: m.page_settings() }}
	title={m.page_about()}
/>

<div class="grid max-w-4xl grid-cols-1 gap-6">
	<section class="flex flex-wrap items-center gap-6 panel p-5 md:p-6" aria-label={m.shared_ledfx()}>
		<BrandMark large class="size-28" />
		<div class="grid min-w-56 flex-1 gap-3">
			<div>
				<p class="text-lg font-semibold tabular-nums">
					{m.shared_ledfx_version({ version: system.version })}
				</p>
				<p class="text-sm text-muted-foreground">{m.about_slogan()}</p>
			</div>
			<UpdateCheck />
		</div>
	</section>

	<div class="grid items-start gap-6 md:grid-cols-2">
		<PageSection title={m.about_links()}>
			<ul class="divide-y overflow-hidden panel">
				{#each links as { icon: Icon, name, about, url, isHere } (name)}
					{const Beside = $derived(isHere ? ChevronRightIcon : ExternalLinkIcon)}
					<li>
						<a
							href={url}
							target={isHere ? undefined : '_blank'}
							rel="noreferrer"
							class="flex min-h-14 items-center gap-3 px-4 py-2.5 hover:bg-accent focus-visible:bg-accent"
						>
							<Icon class="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
							<span class="min-w-0 flex-1 text-sm">
								<span class="block font-medium">{name}</span>
								<span class="block text-muted-foreground">{about}</span>
							</span>
							<Beside class="size-3.5 text-muted-foreground" aria-hidden="true" />
						</a>
					</li>
				{/each}
			</ul>
		</PageSection>

		<PageSection title={m.about_details()}>
			{#snippet actions()}
				<CopyButton
					label={m.about_details_copy()}
					text={details.map(([name, value]) => `${name}: ${value}`).join('\n')}
				/>
			{/snippet}
			<dl class="divide-y panel px-4 text-sm">
				{#each details as [name, value, isFixed] (name)}
					<div class="flex gap-4 py-2.5">
						<dt class="w-20 shrink-0 text-muted-foreground">{name}</dt>
						<dd
							translate={isFixed ? 'no' : undefined}
							class="min-w-0 flex-1 break-words tabular-nums"
						>
							{value}
						</dd>
					</div>
				{/each}
			</dl>
		</PageSection>
	</div>

	<PageSection title={m.about_made_by()}>
		<div class="grid gap-4 panel p-4 md:p-5">
			<div>
				<h3 class="mb-2 text-sm text-muted-foreground">{m.about_started_by()}</h3>
				<ul class="flex flex-wrap gap-2">
					{#each AUTHORS.creator as author (author.url)}{@render person(author)}{/each}
				</ul>
			</div>
			<div>
				<h3 class="mb-2 text-sm text-muted-foreground">{m.about_developed_by()}</h3>
				<ul class="flex flex-wrap gap-2">
					{#each AUTHORS.developers as author (author.url)}{@render person(author)}{/each}
				</ul>
			</div>
			<p class="text-sm">
				<ParaglideMessage message={m.about_everyone}>
					{#snippet link({ children })}
						<OutsideLink href="{GITHUB}/graphs/contributors">{@render children?.()}</OutsideLink>
					{/snippet}
				</ParaglideMessage>
			</p>
			<p class="text-sm">{m.about_earlier_page()}</p>
		</div>
	</PageSection>

	<p class="flex items-start gap-2 text-sm text-muted-foreground">
		<ScaleIcon class="mt-0.5 size-4 shrink-0" aria-hidden="true" />
		<span>
			<ParaglideMessage message={m.about_license}>
				{#snippet license({ children })}
					<OutsideLink href="{GITHUB}/blob/main/LICENSE.txt">{@render children?.()}</OutsideLink>
				{/snippet}
				{#snippet others({ children })}
					<a href={href({ name: 'licenses' })} class="text-link">{@render children?.()}</a>
				{/snippet}
			</ParaglideMessage>
		</span>
	</p>
</div>
