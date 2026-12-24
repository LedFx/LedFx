import { execFileSync } from 'node:child_process';
import { expect, inside, test } from './fixtures.ts';

const docker = (...args: string[]) => execFileSync('docker', args, { encoding: 'utf8' });

test('from inside, there is nothing outside', () => {
	expect(() => inside('ledfx', ['getent', 'hosts', 'example.com'])).toThrow();
	const connect = "import socket; socket.create_connection(('192.0.2.1', 80), 3)";
	expect(() => inside('ledfx', ['python3', '-c', connect])).toThrow(/Network is unreachable/);
	// The door is on a normal network too. It asks nobody else for a service that isn't running.
	expect(inside('door', ['cat', '/etc/resolv.conf'])).toContain('ndots:1');
	expect(inside('door', ['cat', '/proc/sys/net/ipv4/ip_forward']).trim()).toBe('0');
});

test('no service can leave the network, and only the door listens on this machine', () => {
	const names = docker(
		'ps',
		'--filter',
		'label=com.docker.compose.project=ledfx-testbed',
		// Not a container someone else made from one of its images: those have the first label too.
		'--filter',
		'label=com.docker.compose.container-number',
		'--format',
		'{{.Names}}'
	);
	const services = names.trim().split('\n');
	expect(services.length).toBeGreaterThan(2);
	const ledfx = docker('inspect', 'ledfx-testbed-ledfx-1', '--format', '{{.Id}}').trim();
	for (const name of services) {
		const [{ HostConfig, NetworkSettings }] = JSON.parse(docker('inspect', name));
		const listens = Object.values(HostConfig.PortBindings ?? {}).flat() as { HostIp: string }[];
		if (name.includes('-door-')) {
			expect(listens.every(({ HostIp }) => HostIp === '127.0.0.1')).toBe(true);
			continue;
		}
		expect(listens, name).toEqual([]);
		expect(HostConfig.NetworkMode, name).not.toBe('host');
		// Something on LedFx's own computer has no network of its own.
		if (HostConfig.NetworkMode === `container:${ledfx}`) continue;
		const networks = Object.keys(NetworkSettings.Networks).sort();
		// It plays from Spotify. LedFx can't get out through it: it passes nothing on.
		if (name.includes('-soloist-')) {
			expect(networks).toEqual(['ledfx-testbed_lan', 'ledfx-testbed_outside']);
			expect(HostConfig.Sysctls['net.ipv4.ip_forward']).toBe('0');
			continue;
		}
		expect(networks, name).toEqual(['ledfx-testbed_lan']);
	}
	const [network] = JSON.parse(docker('network', 'inspect', 'ledfx-testbed_lan'));
	expect(network.Internal).toBe(true);
	// A macvlan without a parent: it has no address on this machine, and no interface of it.
	expect(network.Driver).toBe('macvlan');
	expect(network.Options.parent).toBeUndefined();
	expect(inside('ledfx', ['ip', 'route'])).not.toContain('default');
});
