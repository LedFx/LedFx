<!-- What happens in LedFx, and what QLC+ gets then. -->
<script lang="ts">
	import type { QlcLink, QlcLinkDraft, QlcWidget } from '$lib/api/types';
	import { Checkbox } from '$lib/components/ui/checkbox';
	import { Label } from '$lib/components/ui/label';
	import { Switch } from '$lib/components/ui/switch';
	import { isSame, type Happening } from '$lib/happenings';
	import { m } from '$lib/paraglide/messages.js';
	import { isLettingGo, type QlcValue } from '$lib/qlc';
	import ConfirmDialog from './confirm-dialog.svelte';
	import NumberInput from './schema-form/number-input.svelte';
	import OptionControl from './schema-form/option-control.svelte';

	interface Props {
		open: boolean;
		/** Without one it is new. */
		link?: QlcLink;
		choices: { label: string; when: Happening }[];
		widgets: QlcWidget[];
		save: (link: QlcLinkDraft) => Promise<void>;
	}
	let { open = $bindable(), link, choices, widgets, save }: Props = $props();

	const uid = $props.id();
	const FULL = 255;
	const PRESSES = [
		{ label: m.qlc_link_dialog_press(), value: 'press' },
		{ label: m.qlc_link_dialog_let_go(), value: 'release' }
	];
	/** What it gets unless somebody says otherwise. */
	const FIRST = { slider: FULL, button: 'press', audio_triggers: 'on' } as const;
	let changes = $state.raw<Partial<QlcLinkDraft>>({});
	const values = $derived(changes.values ?? link?.values ?? {});
	const when = $derived(changes.when ?? link?.when);
	/** The same object as its option has: a select compares them. */
	const chosen = $derived(choices.find((choice) => when && isSame(choice.when, when))?.when);

	function set(id: string, value: QlcValue | undefined) {
		const next = { ...values };
		if (value === undefined) delete next[id];
		else next[id] = value;
		changes = { ...changes, values: next };
	}
</script>

<ConfirmDialog
	bind:open
	title={link ? m.qlc_link_dialog_title_change() : m.qlc_link_dialog_title_add()}
	description={m.qlc_link_dialog_about()}
	action={m.action_save()}
	variant="default"
	canConfirm={when !== undefined && Object.keys(values).length > 0}
	confirm={() => save({ when: when!, values })}
	onclosed={() => (changes = {})}
>
	<div class="grid gap-2">
		<Label for="{uid}-when">{m.qlc_link_dialog_when()}</Label>
		<OptionControl
			id="{uid}-when"
			placeholder={m.qlc_link_dialog_choose()}
			options={choices.map(({ label, when }) => ({ label, value: when }))}
			value={chosen}
			onchange={(value) => (changes = { ...changes, when: value as Happening })}
		/>
	</div>
	<fieldset class="min-w-0">
		<legend class="mb-2 text-sm font-medium">{m.qlc_link_dialog_gets()}</legend>
		<ul class="max-h-72 divide-y overflow-y-auto rounded-lg border">
			{#each widgets as { id, name, kind, canLetGo } (id)}
				<li class="flex min-h-11 items-center gap-3 px-3">
					<Label class="min-w-0 flex-1 font-normal">
						<Checkbox
							bind:checked={() => id in values, (isIn) => set(id, isIn ? FIRST[kind] : undefined)}
						/>
						<span class="truncate">{name}</span>
					</Label>
					{#if id in values}
						{#if kind === 'slider'}
							<NumberInput
								aria-label={m.qlc_link_dialog_slider({ name, max: FULL })}
								value={Number(values[id])}
								min={0}
								max={FULL}
								step={1}
								class="w-18"
								onchange={(value) => set(id, Math.min(FULL, Math.max(0, Math.round(value ?? 0))))}
							/>
						{:else if kind === 'button' && !canLetGo}
							<span class="text-muted-foreground">{m.qlc_link_dialog_press()}</span>
						{:else if kind === 'button'}
							<div class="w-28">
								<OptionControl
									id="{uid}-{id}"
									aria-label={m.qlc_link_dialog_button({ name })}
									options={PRESSES}
									value={isLettingGo(values[id]!) ? 'release' : 'press'}
									onchange={(value) => set(id, value as QlcValue)}
								/>
							</div>
						{:else}
							<Switch
								aria-label={m.qlc_link_dialog_on({ name })}
								bind:checked={() => !isLettingGo(values[id]!), (on) => set(id, on ? 'on' : 'off')}
							/>
						{/if}
					{/if}
				</li>
			{:else}
				<li class="p-3 text-sm text-muted-foreground">
					{m.qlc_link_dialog_none()}
				</li>
			{/each}
		</ul>
		{#if widgets.some(({ id, kind }) => kind === 'button' && id in values)}
			<p class="mt-2 text-sm text-muted-foreground">
				{m.qlc_link_dialog_toggle()}
			</p>
		{/if}
	</fieldset>
</ConfirmDialog>
