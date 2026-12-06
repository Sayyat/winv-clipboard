import json
import unittest

from vscode_config import (RULE, MARKER, EMOJI_RULE, EMOJI_MARKER, EMOJI_EDITOR_MARKER,
                           with_terminal_paste, with_terminal_emoji_gap, without_terminal_paste)


class VSCodeConfigTests(unittest.TestCase):
    def test_editor_bindings_preserved_and_install_idempotent(self):
        original = '[{"key":"shift+alt+f","command":"editor.action.formatDocument"}]'
        changed = with_terminal_paste(original)
        parsed = json.loads(changed.replace(MARKER, ''))
        self.assertEqual(parsed[0], json.loads(original)[0])
        self.assertEqual(parsed[-1], RULE)
        self.assertEqual(with_terminal_paste(changed), changed)
        self.assertEqual(json.loads(without_terminal_paste(changed)), json.loads(original))

    def test_empty_array_and_trailing_comments(self):
        for content in ('[]', '[\n// comment containing ]\n]', '[/* ] */] // trailing comment'):
            changed = with_terminal_paste(content)
            self.assertIn(MARKER, changed)
            self.assertNotIn(MARKER, without_terminal_paste(changed))

    def test_uninstall_preserves_subsequently_added_binding(self):
        changed = with_terminal_paste('[]')
        changed = changed[:changed.rfind(']')] + ', {"key":"f5","command":"custom"}]'
        self.assertEqual(json.loads(without_terminal_paste(changed)), [{'key': 'f5', 'command': 'custom'}])

    def test_emoji_gap_is_terminal_scoped_and_uninstall_removes_both_rules(self):
        original = '[{"key":"f5","command":"custom"}]'
        changed = with_terminal_emoji_gap(with_terminal_paste(original))
        parsed = json.loads(changed.replace(MARKER, '').replace(EMOJI_MARKER, '').replace(EMOJI_EDITOR_MARKER, ''))
        self.assertEqual(parsed[-2], EMOJI_RULE)
        self.assertEqual(parsed[-2]['when'], 'terminalFocus')
        self.assertEqual(parsed[-2]['args']['commands'], ['winvClipboard.pasteTerminalEmoji'])
        self.assertEqual(parsed[-1]['when'], '!terminalFocus')
        self.assertEqual(with_terminal_emoji_gap(changed), changed)
        self.assertEqual(json.loads(without_terminal_paste(changed)), json.loads(original))
