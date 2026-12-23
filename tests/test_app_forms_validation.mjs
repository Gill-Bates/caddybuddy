//
// tests/test_app_forms_validation.mjs
// Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
// SPDX-License-Identifier: MPL-2.0
//

import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
const source = readFileSync(new URL('../app/static/js/app-forms.js', import.meta.url), 'utf8');
const lines = source.split('\n');
const pick = (name) => lines.find((entry) => entry.includes(`const ${name} = `));
const ctx = {};
runInNewContext(`${pick('domainTokenPattern')}\n${pick('explicitPortPattern')}\nthis.d = domainTokenPattern; this.p = explicitPortPattern;`, ctx);
// app/utils/domains.py accepts only an alphabetic TLD, so the client must not accept xn--.
test('domain token pattern follows the backend rule', () => {
    assert.equal(ctx.d.test('example.com'), true);
    assert.equal(ctx.d.test('example.xn--p1ai'), false);
});
// URL.port is empty for a default port; the backend accepts an explicit :80/:443.
test('explicit port is detected in the raw URL', () => {
    assert.equal(ctx.p.exec('http://localhost:80')[1], '80');
    assert.equal(ctx.p.exec('https://localhost:443/')[1], '443');
    assert.equal(ctx.p.exec('http://[::1]:2019')[1], '2019');
    assert.equal(ctx.p.test('http://localhost'), false);
    assert.equal(ctx.p.test('http://[::1]'), false);
});
