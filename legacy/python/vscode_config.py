"""Add a terminal-only paste rule without changing editor shortcuts."""
import json

RULE = {'key': 'ctrl+v', 'command': 'workbench.action.terminal.paste', 'when': 'terminalFocus'}
MARKER = '// WinV Clipboard: paste CLIPBOARD in the integrated terminal'
EMOJI_MARKER = '// WinV Clipboard: emoji gap only in the integrated terminal'
EMOJI_RULE = {'key': 'ctrl+alt+shift+f12', 'command': 'runCommands',
              'args': {'commands': ['winvClipboard.pasteTerminalEmoji']}, 'when': 'terminalFocus'}
EMOJI_EDITOR_MARKER = '// WinV Clipboard: unmodified emoji paste outside the terminal'
EMOJI_EDITOR_RULE = {'key': 'ctrl+alt+shift+f12', 'command': 'editor.action.clipboardPasteAction',
                     'when': '!terminalFocus'}


def with_terminal_paste(content):
    return _append_rule(content, RULE, MARKER)


def with_terminal_emoji_gap(content):
    return _append_rule(_append_rule(content, EMOJI_RULE, EMOJI_MARKER), EMOJI_EDITOR_RULE, EMOJI_EDITOR_MARKER)


def _append_rule(content, rule_data, marker):
    if marker in content:
        return content
    # Preserve all existing comments and bindings; append to the root array.
    # Scan strings and comments so a bracket in a comment cannot be mistaken
    # for the array's closing bracket.
    state, escaped, depth, close, last_token = 'code', False, 0, None, ''
    index = 0
    while index < len(content):
        ch = content[index]
        nxt = content[index:index + 2]
        if state == 'string':
            if escaped:
                escaped = False
            elif ch == '\\':
                escaped = True
            elif ch == '"':
                state = 'code'
        elif state == 'line':
            if ch == '\n':
                state = 'code'
        elif state == 'block':
            if nxt == '*/':
                state = 'code'
                index += 1
        elif nxt == '//':
            state = 'line'
            index += 1
        elif nxt == '/*':
            state = 'block'
            index += 1
        elif ch == '"':
            state = 'string'
            last_token = ch
        elif ch in '[{':
            depth += 1
            last_token = ch
        elif ch in ']}':
            depth -= 1
            if depth == 0 and ch == ']':
                close = index
                break
            last_token = ch
        elif not ch.isspace():
            last_token = ch
        index += 1
    if close is None:
        raise ValueError('VS Code keybindings must contain a JSON array')
    separator = '' if last_token in ('[', ',') else ','
    rule = json.dumps(rule_data, ensure_ascii=False, indent=2)
    return content[:close] + separator + '\n  ' + marker + '\n  ' + rule.replace('\n', '\n  ') + '\n' + content[close:]


def without_terminal_paste(content):
    return _remove_rule(_remove_rule(_remove_rule(content, EMOJI_EDITOR_MARKER), EMOJI_MARKER), MARKER)


def _remove_rule(content, marker):
    start = content.find(marker)
    if start < 0:
        return content
    json_start = start + len(marker)
    while content[json_start].isspace():
        json_start += 1
    _, end = json.JSONDecoder().raw_decode(content, json_start)
    prefix, suffix = content[:start], content[end:]
    if suffix.lstrip().startswith(','):
        comma = suffix.index(',')
        suffix = suffix[:comma] + suffix[comma + 1:]
    elif prefix.rstrip().endswith(','):
        comma = prefix.rfind(',')
        prefix = prefix[:comma] + prefix[comma + 1:]
    return prefix + suffix
