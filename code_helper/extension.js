'use strict';
const vscode = require('vscode');

function activate(context) {
    context.subscriptions.push(vscode.commands.registerCommand('winvClipboard.pasteTerminalEmoji', async () => {
        const terminal = vscode.window.activeTerminal;
        if (!terminal) return;
        const text = await vscode.env.clipboard.readText();
        // This command is exclusively for one emoji. Never forward arbitrary
        // clipboard commands, control characters or multiline text to a shell.
        if (!text || text.length > 64 || /[\u0000-\u001f\u007f]/u.test(text)) return;
        if ([...new Intl.Segmenter(undefined, { granularity: 'grapheme' }).segment(text)].length !== 1) return;
        if (!/[\p{Extended_Pictographic}\p{Regional_Indicator}\u20e3]/u.test(text)) return;
        terminal.sendText(text + ' ', false);
    }));
}

module.exports = { activate };
