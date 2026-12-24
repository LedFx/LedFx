// Every kind of light on the wall that LedFx can send to over the network.
/** Of one that takes any number. */
export const COUNT = 200; // more than one universe holds
const MORE = 500; // more than one packet of DDP or DNRGB holds

export interface Device {
	light: string;
	type: string;
	config: object;
	how?: string;
	/** How many pixels it has. */
	count?: number;
	/** It says itself how many, and takes no pixel_count. */
	saysCount?: true;
}

export const DEVICES: Device[] = [
	{ light: 'ddp', type: 'ddp', config: { ip_address: 'wall' }, count: MORE },
	{ light: 'sacn', type: 'e131', config: { ip_address: 'wall' }, how: 'to one address' },
	{ light: 'sacn', type: 'e131', config: { transmission: 'multicast' }, how: 'to everyone' },
	{ light: 'artnet', type: 'artnet', config: { ip_address: 'wall' } },
	...['DRGB', 'WARLS', 'DRGBW', 'DNRGB'].map((udp_packet_type) => ({
		light: 'wled-udp',
		type: 'udp',
		config: { ip_address: 'wall', port: 21324, udp_packet_type },
		how: udp_packet_type,
		count: udp_packet_type === 'DNRGB' ? MORE : COUNT
	})),
	...['One_Argument', 'Three_Arguments', 'Three_Addresses', 'All_To_One'].map((send_type) => ({
		light: 'osc',
		type: 'osc',
		config: { ip_address: 'wall', send_type },
		how: send_type,
		count: 20 // each pixel is up to three packets
	})),
	...['TCP', 'UDP'].map((sync_mode) => ({
		light: 'opc',
		type: 'open_pixel_control',
		config: { ip_address: 'wall', sync_mode },
		how: sync_mode
	})),
	...['UDP', 'TCP'].map((sync_mode) => ({
		light: 'nanoleaf',
		type: 'nanoleaf',
		config: { ip_address: 'wall', sync_mode },
		how: sync_mode,
		count: 9, // what the panel says it has
		saysCount: true as const
	})),
	{
		light: 'govee',
		type: 'govee',
		config: { ip_address: 'wall' },
		count: 20
	},
	{
		light: 'twinkly',
		type: 'twinkly_squares',
		config: { ip_address: 'wall', panel_count: 5 },
		count: 320,
		saysCount: true
	},
	{ light: 'zengge', type: 'zengee', config: { ip_address: 'wall' }, count: 1 },
	{
		light: 'hue',
		type: 'hue',
		config: { ip_address: 'wall', group_name: 'Testbed' },
		count: 3,
		saysCount: true
	}
];
