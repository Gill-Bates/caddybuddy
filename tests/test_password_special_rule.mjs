//
// tests/test_password_special_rule.mjs
// Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
// SPDX-License-Identifier: MPL-2.0
//

import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';

const source = readFileSync(new URL('../app/static/js/app-core.js', import.meta.url), 'utf8');
const line = source.split('\n').find((entry) => entry.includes('App.hasSpecialCharacter = '));
const App = {};
runInNewContext(line, { App });

// Python's str.isalnum() is the server rule; letters and numbers of any script are not special.
test('hasSpecialCharacter follows the server isalnum rule', () => {
    for (const value of ['abc123', 'é', 'ü', 'ß', '²', '漢字']) {
        assert.equal(App.hasSpecialCharacter(value), false, value);
    }
    for (const value of ['a!', 'a b', '_', 'a-b', 'é!']) {
        assert.equal(App.hasSpecialCharacter(value), true, value);
    }
});

test('both password modules use the shared helper', () => {
    const forms = readFileSync(new URL('../app/static/js/app-forms.js', import.meta.url), 'utf8');
    assert.match(forms, /App\.hasSpecialCharacter\(rawValue\)/u);
    assert.match(source, /special: \(p\) => App\.hasSpecialCharacter\(p\)/u);
});
