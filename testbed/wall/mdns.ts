// How a device says on the network that it is there: DNS-SD over multicast (RFC 6763).
import multicastDns from 'multicast-dns';
import { OWN_ADDRESS } from './network.ts';

export interface Service {
	/** Such as "_hue._tcp.local". */
	type: string;
	/** What people read. */
	name: string;
	/** Its own name on the network, without ".local". */
	host: string;
	ip: string;
	port: number;
	/** What it says of itself, each as "key=value". */
	says: string[];
}

export function announce({ type, name, host, ip, port, says }: Service): void {
	const target = `${host}.local`;
	const instance = `${name}.${type}`;
	const records = [
		{ name: type, type: 'PTR' as const, ttl: 120, data: instance },
		{ name: instance, type: 'SRV' as const, ttl: 120, data: { target, port } },
		{ name: instance, type: 'TXT' as const, ttl: 120, data: says },
		{ name: target, type: 'A' as const, ttl: 120, data: ip }
	];
	// Bound to its own address, it would get no multicast.
	const mdns = multicastDns({ interface: OWN_ADDRESS, bind: '0.0.0.0' });
	mdns.on('query', ({ questions }) => {
		const isAsked = questions.some(({ name, type }) =>
			records.some(
				(record) =>
					record.name.toLowerCase() === name.toLowerCase() &&
					((type as string) === 'ANY' || type === record.type)
			)
		);
		if (isAsked) mdns.respond(records);
	});
}
