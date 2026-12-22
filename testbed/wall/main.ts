// A wall of lights that only exist here: it takes what LedFx sends to devices, shows it on a page,
// and tells tests what arrived.
//
// node main.ts [address…]: a WLED at each of these addresses. Without any there is one, at every address.
import { existsSync, readFileSync } from 'node:fs';
import { createServer } from 'node:net';
import { type Asked, serveJson } from './json-server.ts';
import { Lights } from './lights.ts';
import { receive, send } from './network.ts';
import * as adalight from './protocols/adalight.ts';
import * as artnet from './protocols/artnet.ts';
import * as govee from './protocols/govee.ts';
import * as hue from './protocols/hue.ts';
import * as nanoleaf from './protocols/nanoleaf.ts';
import * as opc from './protocols/opc.ts';
import * as osc from './protocols/osc.ts';
import * as twinkly from './protocols/twinkly.ts';
import * as zengge from './protocols/zengge.ts';
import { remembered } from './remembered.ts';
import { serveWall } from './web.ts';
import { wledDevice } from './wled-device.ts';
import { announceWled, identityOf } from './wled.ts';

const lights = new Lights();

receive(artnet.PORT, (packet) => artnet.artnet(lights, packet));
receive(osc.PORT, (packet) => osc.osc(lights, packet));
receive(opc.PORT, (packet) => opc.opc(lights, packet));
receive(adalight.PORT, adalight.adalight(lights));

// Each brand at its own port, except that WLED and Twinkly both want 80.
const squares = twinkly.twinkly(lights);
const forTwinkly = (asked: Asked) =>
	asked.path.startsWith(twinkly.PATH) ? (squares.answer(asked) ?? { status: 404 }) : undefined;
const addresses = process.argv.slice(2);
const wleds = (addresses.length > 0 ? addresses : [undefined]).map((at, i) => {
	const identity = identityOf(i + 1, at);
	announceWled(identity);
	return wledDevice(lights, identity, at, forTwinkly);
});
receive(twinkly.PORT, squares.take);

const panels = nanoleaf.nanoleaf(lights, remembered('nanoleaf', nanoleaf.makeToken));
serveJson(nanoleaf.HTTP_PORT, panels.answer);
receive(nanoleaf.PORT, panels.take);

// The Dockerfile makes its certificate. Outside of Docker there is no bridge.
const file = (name: string) => `/srv/bridge/${name}.pem`;
let bridge: hue.Bridge | undefined;
if (existsSync(file('key'))) {
	const [key, cert] = ['key', 'cert'].map((name) => readFileSync(file(name)));
	bridge = hue.hue(lights, remembered('hue', hue.pairing));
	serveJson(443, bridge.answer, { secure: { key: key!, cert: cert! } });
	hue.announceHue();
}

const strip = govee.govee(lights);
receive(govee.PORT, (packet, from) => {
	const answer = strip(packet);
	if (answer) send(answer, govee.REPLY_PORT, from.address);
});

createServer((bulb) => {
	const talk = zengge.zengge(lights);
	bulb.on('data', (bytes) => talk(Buffer.from(bytes)).forEach((answer) => bulb.write(answer)));
	bulb.on('error', () => bulb.destroy()); // LedFx has gone
}).listen(zengge.PORT);

serveWall(lights, wleds, 8080, bridge);
