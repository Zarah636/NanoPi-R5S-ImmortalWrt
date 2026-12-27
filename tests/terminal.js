'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const source = fs.readFileSync('patches/ttyd/term.js', 'utf8');
const page = new Function('view', 'fs', 'uci', 'ui', 'window', 'E', source);
const events = [];
let confirm = false, fail = '', running = false, enabled = false;

function element(tag, attrs, text) {
	return { tag, attrs, text, children: [], appendChild(child) { this.children.push(child); } };
}
const app = page({ extend: v => v }, {
	async exec(path, [action]) {
		assert.equal(path, '/etc/init.d/ttyd');
		events.push(action);
		if (action === 'running') return { code: running ? 0 : 1 };
		if (action === 'enabled') return { code: enabled ? 0 : 1 };
		return { code: Number(action === fail) };
	}
}, { load() {}, get_first() {} }, {
	addNotification() { events.push('error'); }
}, { confirm: () => confirm, location: {
	hostname: 'router.test', protocol: 'https:', href: 'https://router.test/',
	reload() { events.push('reload'); }
}}, element);

async function test() {
	const off = app.render(await app.load());
	assert.deepEqual(events.splice(0), ['running', 'enabled']);
	assert.deepEqual(off.children.map(c => c.tag), ['p', 'button']);
	const start = off.children[1].attrs;
	await start.click();
	assert.deepEqual(events.splice(0), []);
	confirm = true;
	await start.click();
	assert.deepEqual(events.splice(0), ['enable', 'start', 'reload']);
	fail = 'start';
	await start.click();
	assert.deepEqual(events.splice(0), ['enable', 'start', 'disable', 'error']);
	fail = '';
	running = enabled = true;
	const on = app.render(await app.load());
	assert.equal(on.children.at(-1).attrs.href, 'http://router.test:7681/');
	await on.children[1].attrs.click();
	assert.deepEqual(events.splice(0), ['running', 'enabled', 'disable', 'stop', 'reload']);
	running = false;
	const waiting = app.render(await app.load());
	assert.equal(waiting.children.filter(c => c.tag === 'button').length, 2);
	console.log('Terminal confirmation, cancellation, autostart, shutdown and error fixtures passed');
}
test().catch(error => { console.error(error); process.exitCode = 1; });
