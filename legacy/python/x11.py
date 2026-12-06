"""X11 focus restoration and paste. Does not send Enter or touch PRIMARY."""
import ctypes as C
import re


class ClientMessage(C.Structure):
    _fields_ = [('type', C.c_int), ('serial', C.c_ulong), ('send_event', C.c_int),
                ('display', C.c_void_p), ('window', C.c_ulong),
                ('message_type', C.c_ulong), ('format', C.c_int), ('data', C.c_long * 5)]


class Event(C.Union):
    _fields_ = [('client', ClientMessage), ('pad', C.c_long * 24)]


class ClassHint(C.Structure):
    _fields_ = [('name', C.c_void_p), ('klass', C.c_void_p)]


TERMINALS = re.compile(r'(^|[. /_-])(gnome-terminal|terminal|kgx|konsole|kitty|'
                       r'alacritty|wezterm|tilix|terminator|xterm|uxterm|rxvt|'
                       r'urxvt|foot|ghostty|guake|tilda|terminology|sakura)([. /_-]|$)', re.I)


def paste_keys(wm_class):
    return ('Control_L', 'Shift_L', 'v') if TERMINALS.search(wm_class) else ('Control_L', 'v')


def is_terminal(wm_class):
    return bool(TERMINALS.search(wm_class))


def is_vscode(wm_class):
    return bool(re.search(r'(^|[ ._-])code([ ._-]|$)', wm_class, re.I))


class X11:
    def __init__(self):
        self.lib = C.CDLL('libX11.so.6')
        self.test = C.CDLL('libXtst.so.6')
        signatures = {
            'XOpenDisplay': ([C.c_char_p], C.c_void_p),
            'XDefaultRootWindow': ([C.c_void_p], C.c_ulong),
            'XInternAtom': ([C.c_void_p, C.c_char_p, C.c_int], C.c_ulong),
            'XGetSelectionOwner': ([C.c_void_p, C.c_ulong], C.c_ulong),
            'XGetWindowProperty': ([C.c_void_p, C.c_ulong, C.c_ulong, C.c_long,
                C.c_long, C.c_int, C.c_ulong, C.POINTER(C.c_ulong), C.POINTER(C.c_int),
                C.POINTER(C.c_ulong), C.POINTER(C.c_ulong), C.POINTER(C.c_void_p)], C.c_int),
            'XGetClassHint': ([C.c_void_p, C.c_ulong, C.POINTER(ClassHint)], C.c_int),
            'XGetInputFocus': ([C.c_void_p, C.POINTER(C.c_ulong), C.POINTER(C.c_int)], C.c_int),
            'XQueryTree': ([C.c_void_p, C.c_ulong, C.POINTER(C.c_ulong), C.POINTER(C.c_ulong),
                           C.POINTER(C.c_void_p), C.POINTER(C.c_uint)], C.c_int),
            'XStringToKeysym': ([C.c_char_p], C.c_ulong),
            'XKeysymToKeycode': ([C.c_void_p, C.c_ulong], C.c_uint),
            'XQueryKeymap': ([C.c_void_p, C.c_void_p], C.c_int),
            'XSendEvent': ([C.c_void_p, C.c_ulong, C.c_int, C.c_long, C.POINTER(Event)], C.c_int),
            'XFlush': ([C.c_void_p], C.c_int),
            'XFree': ([C.c_void_p], C.c_int),
            'XSync': ([C.c_void_p, C.c_int], C.c_int),
            'XCloseDisplay': ([C.c_void_p], C.c_int),
        }
        for name, (args, result) in signatures.items():
            function = getattr(self.lib, name)
            function.argtypes, function.restype = args, result
        self.display = self.lib.XOpenDisplay(None)
        if not self.display:
            raise RuntimeError('X11 display is unavailable')
        self.root = self.lib.XDefaultRootWindow(self.display)
        self.test.XTestFakeKeyEvent.argtypes = [C.c_void_p, C.c_uint, C.c_int, C.c_ulong]
        # A target can close between selection and paste. Ignore BadWindow instead
        # of letting Xlib terminate the clipboard service.
        self._error_handler = C.CFUNCTYPE(C.c_int, C.c_void_p, C.c_void_p)(lambda *_: 0)
        self.lib.XSetErrorHandler.argtypes = [C.c_void_p]
        self.lib.XSetErrorHandler(self._error_handler)

    def atom(self, name):
        return self.lib.XInternAtom(self.display, name.encode(), False)

    def clipboard_owner(self):
        return self.lib.XGetSelectionOwner(self.display, self.atom('CLIPBOARD'))

    def active(self):
        actual, count, left = C.c_ulong(), C.c_ulong(), C.c_ulong()
        fmt, data = C.c_int(), C.c_void_p()
        self.lib.XGetWindowProperty(self.display, self.root, self.atom('_NET_ACTIVE_WINDOW'),
            0, 1, False, 0, C.byref(actual), C.byref(fmt), C.byref(count),
            C.byref(left), C.byref(data))
        try:
            return C.cast(data, C.POINTER(C.c_ulong))[0] if data and count.value and fmt.value == 32 else 0
        finally:
            if data:
                self.lib.XFree(data)

    def wm_class(self, window):
        hint = ClassHint()
        if not window or not self.lib.XGetClassHint(self.display, window, C.byref(hint)):
            return ''
        try:
            return ' '.join(C.string_at(p).decode('utf-8', 'replace')
                            for p in (hint.name, hint.klass) if p)
        finally:
            for p in (hint.name, hint.klass):
                if p:
                    self.lib.XFree(p)

    def focus_is_within(self, window):
        """EWMH active-window metadata alone does not prove keyboard focus."""
        focus, revert = C.c_ulong(), C.c_int()
        self.lib.XGetInputFocus(self.display, C.byref(focus), C.byref(revert))
        current = focus.value
        for _ in range(32):
            if current == window:
                return True
            if current <= 1 or current == self.root:
                return False
            root, parent, children, count = C.c_ulong(), C.c_ulong(), C.c_void_p(), C.c_uint()
            valid = self.lib.XQueryTree(self.display, current, C.byref(root), C.byref(parent),
                                       C.byref(children), C.byref(count))
            if children:
                self.lib.XFree(children)
            if not valid or parent.value == current:
                return False
            current = parent.value
        return False

    def activate(self, window):
        event = Event()
        event.client = ClientMessage(33, 0, True, self.display, window,
            self.atom('_NET_ACTIVE_WINDOW'), 32, (C.c_long * 5)(2, 0, self.active(), 0, 0))
        self.lib.XSendEvent(self.display, self.root, False, (1 << 20) | (1 << 19), C.byref(event))
        self.lib.XFlush(self.display)

    def keycode(self, name):
        return self.lib.XKeysymToKeycode(self.display, self.lib.XStringToKeysym(name.encode()))

    def modifiers_held(self):
        state = (C.c_ubyte * 32)()
        self.lib.XQueryKeymap(self.display, state)
        for name in ('Super_L', 'Super_R', 'Control_L', 'Control_R',
                     'Alt_L', 'Alt_R', 'Shift_L', 'Shift_R'):
            key = self.keycode(name)
            if key and state[key // 8] & (1 << (key % 8)):
                return True
        return False

    def paste(self, wm_class):
        self.chord(paste_keys(wm_class))

    def paste_code_emoji(self):
        # VS Code resolves terminalFocus itself: atomic text+space in terminals,
        # ordinary unmodified clipboard paste in editor and other input fields.
        self.chord(('Control_L', 'Alt_L', 'Shift_L', 'F12'))

    def chord(self, names):
        codes = [self.keycode(name) for name in names]
        if not all(codes):
            raise RuntimeError('Paste key is unavailable')
        pressed = []
        try:
            for code in codes:
                self.test.XTestFakeKeyEvent(self.display, code, True, 0)
                pressed.append(code)
        finally:
            for code in reversed(pressed):
                self.test.XTestFakeKeyEvent(self.display, code, False, 0)
            self.lib.XFlush(self.display)
