'use strict';
const assert = require('node:assert/strict');
const Module = require('node:module');
let text = '';
let handler;
const sent = [];
const original = Module._load;
Module._load = function (id, ...args) {
    if (id === 'vscode') return {
        commands: { registerCommand: (_, callback) => { handler = callback; return { dispose() {} }; } },
        env: { clipboard: { readText: async () => text } },
        window: { activeTerminal: { sendText: (...args) => sent.push(args) } }
    };
    return original.call(this, id, ...args);
};
require('../code_helper/extension.js').activate({ subscriptions: [] });
Module._load = original;
(async () => {
    for (text of ['😀', '🫠', '👩‍💻', '🇰🇿', '1️⃣']) {
        await handler();
        assert.deepEqual(sent.pop(), [text + ' ', false]);
    }
    for (text of ['', 'echo test', '😀;echo test', '😀\n', '😀\r', '\x1b[31m😀', '😀😀']) {
        await handler();
        assert.equal(sent.length, 0, 'must reject non-emoji/multiline clipboard data');
    }
    console.log('VS Code emoji adapter: Unicode preserved; one space; no Enter; rejects commands and controls.');
})().catch(error => { console.error(error); process.exitCode = 1; });
