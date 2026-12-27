//! A native editor with a draft: nothing changes until Apply succeeds.
use crate::{
    model::Tab,
    preferences::{Preferences, Shortcut},
    shortcuts::KeyboardCapture,
};
use anyhow::{Context, Result};
use gtk::{gdk, glib, prelude::*};
use std::{
    cell::{Cell, RefCell},
    rc::Rc,
};

type Apply = Box<dyn Fn(Preferences) -> Result<()>>;
pub struct SettingsUi {
    pub window: gtk::ApplicationWindow,
    draft: RefCell<Preferences>,
    rebuilding: Cell<bool>,
    tabs: gtk::ListBox,
    default_tab: gtk::ComboBoxText,
    labels: [gtk::ShortcutLabel; 2],
    message: gtk::Label,
    apply: gtk::Button,
    on_apply: Apply,
    capture: RefCell<Option<Rc<KeyboardCapture>>>,
    recorder: RefCell<Option<gtk::Window>>,
}
fn margins(widget: &impl IsA<gtk::Widget>, value: i32) {
    widget.set_margin_top(value);
    widget.set_margin_bottom(value);
    widget.set_margin_start(value);
    widget.set_margin_end(value);
}
fn label(text: &str) -> gtk::Label {
    let label = gtk::Label::new(Some(text));
    label.set_xalign(0.0);
    label.set_wrap(true);
    label
}
impl SettingsUi {
    pub fn new(
        application: &gtk::Application,
        preferences: Preferences,
        on_apply: impl Fn(Preferences) -> Result<()> + 'static,
    ) -> Rc<Self> {
        let window = gtk::ApplicationWindow::builder()
            .application(application)
            .title("WinV Clipboard Settings")
            .default_width(540)
            .default_height(720)
            .build();
        let content = gtk::Box::new(gtk::Orientation::Vertical, 10);
        margins(&content, 16);
        let heading = label("Settings");
        heading.add_css_class("title-1");
        content.append(&heading);
        let shortcuts_heading = label("Keyboard shortcuts");
        shortcuts_heading.add_css_class("heading");
        content.append(&shortcuts_heading);
        let labels = [gtk::ShortcutLabel::new(""), gtk::ShortcutLabel::new("")];
        let mut change_buttons = Vec::new();
        for (index, title) in ["Open panel at the default tab", "Open Emoji directly"]
            .into_iter()
            .enumerate()
        {
            let row = gtk::Box::new(gtk::Orientation::Horizontal, 10);
            let title = label(title);
            title.set_hexpand(true);
            row.append(&title);
            row.append(&labels[index]);
            let change = gtk::Button::with_label("Change…");
            change.set_tooltip_text(Some(if index == 0 {
                "Change panel shortcut"
            } else {
                "Change Emoji shortcut"
            }));
            row.append(&change);
            change_buttons.push(change);
            content.append(&row);
        }
        let hint = label("The Emoji shortcut is inactive while its tab is hidden.");
        hint.add_css_class("dim-label");
        content.append(&hint);
        let heading = label("Tabs");
        heading.add_css_class("heading");
        content.append(&heading);
        let hint = label("Drag the handles to reorder tabs, or use the arrow buttons.");
        hint.add_css_class("dim-label");
        content.append(&hint);
        let tabs = gtk::ListBox::new();
        tabs.set_selection_mode(gtk::SelectionMode::None);
        tabs.add_css_class("boxed-list");
        content.append(&tabs);
        let default_row = gtk::Box::new(gtk::Orientation::Horizontal, 10);
        let title = label("Default tab");
        title.set_hexpand(true);
        default_row.append(&title);
        let default_tab = gtk::ComboBoxText::new();
        default_tab.set_tooltip_text(Some("Default tab"));
        default_row.append(&default_tab);
        content.append(&default_row);
        let message = label("");
        message.set_hexpand(true);
        content.append(&message);
        let actions = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        let reset = gtk::Button::with_label("Reset defaults");
        actions.append(&reset);
        let space = gtk::Box::new(gtk::Orientation::Horizontal, 0);
        space.set_hexpand(true);
        actions.append(&space);
        let close = gtk::Button::with_label("Close");
        let apply = gtk::Button::with_label("Apply");
        apply.add_css_class("suggested-action");
        actions.append(&close);
        actions.append(&apply);
        content.append(&actions);
        let scroll = gtk::ScrolledWindow::builder()
            .hscrollbar_policy(gtk::PolicyType::Never)
            .child(&content)
            .build();
        window.set_child(Some(&scroll));
        let editor = Rc::new(Self {
            window: window.clone(),
            draft: RefCell::new(preferences),
            rebuilding: Cell::new(false),
            tabs,
            default_tab: default_tab.clone(),
            labels,
            message,
            apply: apply.clone(),
            on_apply: Box::new(on_apply),
            capture: RefCell::new(None),
            recorder: RefCell::new(None),
        });
        for (index, button) in change_buttons.into_iter().enumerate() {
            let weak = Rc::downgrade(&editor);
            button.connect_clicked(move |_| {
                if let Some(s) = weak.upgrade() {
                    s.record(index);
                }
            });
        }
        let weak = Rc::downgrade(&editor);
        default_tab.connect_changed(move |combo| {
            if let Some(s) = weak.upgrade()
                && !s.rebuilding.get()
                && let Some(tab) = combo.active_id().as_deref().and_then(Tab::parse)
            {
                s.draft.borrow_mut().default_tab = tab;
                s.changed();
            }
        });
        let weak = Rc::downgrade(&editor);
        reset.connect_clicked(move |_| {
            if let Some(s) = weak.upgrade() {
                *s.draft.borrow_mut() = Preferences::default();
                s.rebuild();
                s.changed();
            }
        });
        let weak = Rc::downgrade(&editor);
        apply.connect_clicked(move |_| {
            if let Some(s) = weak.upgrade() {
                let draft = s.draft.borrow().clone();
                match (s.on_apply)(draft) {
                    Ok(()) => {
                        s.message.remove_css_class("error");
                        s.message.set_text("Settings saved.");
                        s.apply.set_sensitive(false);
                    }
                    Err(error) => s.error(&error.to_string()),
                }
            }
        });
        let weak_window = window.downgrade();
        close.connect_clicked(move |_| {
            if let Some(window) = weak_window.upgrade() {
                window.close();
            }
        });
        let weak = Rc::downgrade(&editor);
        window.connect_close_request(move |window| {
            if let Some(s) = weak.upgrade() {
                s.close_recorder();
            }
            window.set_visible(false);
            glib::Propagation::Stop
        });
        let keys = gtk::EventControllerKey::new();
        let weak_window = window.downgrade();
        keys.connect_key_pressed(move |_, key, _, _| {
            if key == gdk::Key::Escape {
                if let Some(window) = weak_window.upgrade() {
                    window.close();
                }
                glib::Propagation::Stop
            } else {
                glib::Propagation::Proceed
            }
        });
        window.add_controller(keys);
        editor.rebuild();
        editor.apply.set_sensitive(false);
        editor
    }
    pub fn present(self: &Rc<Self>, preferences: Preferences, warning: Option<&str>) {
        if !self.window.is_visible() {
            *self.draft.borrow_mut() = preferences;
            self.rebuild();
            self.message.set_text("");
            self.apply.set_sensitive(false);
        }
        if let Some(warning) = warning {
            self.error(warning);
        }
        self.window.present();
    }
    fn changed(&self) {
        self.message.set_text("");
        self.message.remove_css_class("error");
        self.apply.set_sensitive(true);
    }
    fn error(&self, message: &str) {
        self.message.add_css_class("error");
        self.message.set_text(message);
    }
    fn close_recorder(&self) {
        let window = self.recorder.borrow_mut().take();
        self.capture.borrow_mut().take();
        if let Some(window) = window {
            window.close();
        }
    }
    fn rebuild(self: &Rc<Self>) {
        self.rebuilding.set(true);
        while let Some(child) = self.tabs.first_child() {
            self.tabs.remove(&child);
        }
        let entries = self.draft.borrow().tabs.clone();
        for (index, entry) in entries.iter().enumerate() {
            let tab = entry.tab;
            let row = gtk::Box::new(gtk::Orientation::Horizontal, 8);
            margins(&row, 6);
            let grip = gtk::Image::from_icon_name("list-drag-handle-symbolic");
            grip.set_cursor_from_name(Some("grab"));
            grip.set_tooltip_text(Some("Drag to reorder"));
            row.append(&grip);
            let name = label(tab.label());
            name.set_hexpand(true);
            row.append(&name);
            for (text, direction) in [("↑", -1isize), ("↓", 1)] {
                let button = gtk::Button::with_label(text);
                button.add_css_class("flat");
                button.set_tooltip_text(Some(&format!(
                    "Move {} {}",
                    tab.label(),
                    if direction < 0 { "up" } else { "down" }
                )));
                button.set_sensitive(if direction < 0 {
                    index > 0
                } else {
                    index + 1 < entries.len()
                });
                let weak = Rc::downgrade(self);
                button.connect_clicked(move |_| {
                    if let Some(s) = weak.upgrade() {
                        let mut draft = s.draft.borrow_mut();
                        let Some(index) = draft.tabs.iter().position(|t| t.tab == tab) else {
                            return;
                        };
                        let to = (index as isize + direction) as usize;
                        if to < draft.tabs.len() {
                            draft.tabs.swap(index, to);
                        }
                        drop(draft);
                        s.rebuild();
                        s.changed();
                    }
                });
                row.append(&button);
            }
            let visible = gtk::Switch::new();
            visible.set_active(entry.visible);
            visible.set_valign(gtk::Align::Center);
            visible.set_tooltip_text(Some(&format!("Show {} tab", tab.label())));
            let weak = Rc::downgrade(self);
            visible.connect_active_notify(move |switch| {
                if let Some(s) = weak.upgrade()
                    && !s.rebuilding.get()
                {
                    if let Some(entry) = s
                        .draft
                        .borrow_mut()
                        .tabs
                        .iter_mut()
                        .find(|entry| entry.tab == tab)
                    {
                        entry.visible = switch.is_active();
                    }
                    s.refresh_default();
                    s.changed();
                }
            });
            row.append(&visible);
            let wrapper = gtk::ListBoxRow::new();
            wrapper.set_activatable(false);
            wrapper.set_selectable(false);
            wrapper.set_child(Some(&row));
            let source = gtk::DragSource::new();
            source.set_button(1);
            source.set_actions(gdk::DragAction::MOVE);
            source.connect_prepare(move |_, _, _| {
                Some(gdk::ContentProvider::for_value(
                    &format!("winv-tab:{}", tab.key()).to_value(),
                ))
            });
            wrapper.add_controller(source);
            let target = gtk::DropTarget::new(String::static_type(), gdk::DragAction::MOVE);
            let weak = Rc::downgrade(self);
            let weak_row = wrapper.downgrade();
            target.connect_drop(move |_, value, _, y| {
                let Some(s) = weak.upgrade() else {
                    return false;
                };
                let Ok(raw) = value.get::<String>() else {
                    return false;
                };
                let Some(source) = raw.strip_prefix("winv-tab:").and_then(Tab::parse) else {
                    return false;
                };
                let after = weak_row
                    .upgrade()
                    .is_some_and(|row| y > f64::from(row.height()) / 2.0);
                s.draft.borrow_mut().reorder(source, tab, after);
                s.rebuild();
                s.changed();
                true
            });
            wrapper.add_controller(target);
            self.tabs.append(&wrapper);
        }
        self.refresh_default();
        let draft = self.draft.borrow();
        for (index, value) in [&draft.panel_shortcut, &draft.emoji_shortcut]
            .iter()
            .enumerate()
        {
            self.labels[index].set_accelerator(value);
            self.labels[index].set_disabled_text("Disabled");
        }
        self.rebuilding.set(false);
    }
    fn refresh_default(&self) {
        let was = self.rebuilding.replace(true);
        self.default_tab.remove_all();
        let mut draft = self.draft.borrow_mut();
        let visible = draft.visible();
        for tab in &visible {
            self.default_tab.append(Some(tab.key()), tab.label());
        }
        if !visible.contains(&draft.default_tab)
            && let Some(first) = visible.first()
        {
            draft.default_tab = *first;
        }
        self.default_tab
            .set_active_id(Some(draft.default_tab.key()));
        drop(draft);
        self.rebuilding.set(was);
    }
    fn record(self: &Rc<Self>, index: usize) {
        self.close_recorder();
        let window = gtk::Window::builder()
            .application(&self.window.application().unwrap())
            .transient_for(&self.window)
            .modal(true)
            .title("Set keyboard shortcut")
            .default_width(420)
            .resizable(false)
            .build();
        let content = gtk::Box::new(gtk::Orientation::Vertical, 14);
        margins(&content, 24);
        content.append(&label("Press a new key combination."));
        let preview = gtk::ShortcutLabel::new("");
        preview.set_disabled_text("Waiting for a shortcut…");
        content.append(&preview);
        let hint = label("Escape cancels. Enter accepts the displayed shortcut.");
        hint.add_css_class("dim-label");
        content.append(&hint);
        let error = label("");
        error.add_css_class("error");
        content.append(&error);
        let actions = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        let clear = gtk::Button::with_label("Disable shortcut");
        let cancel = gtk::Button::with_label("Cancel");
        let accept = gtk::Button::with_label("Use shortcut");
        accept.set_sensitive(false);
        accept.add_css_class("suggested-action");
        actions.append(&clear);
        actions.append(&cancel);
        actions.append(&accept);
        content.append(&actions);
        window.set_child(Some(&content));
        let candidate = Rc::new(RefCell::new(None::<String>));
        let weak = Rc::downgrade(self);
        let weak_window = window.downgrade();
        let picked = candidate.clone();
        accept.connect_clicked(move |_| {
            if let Some(s) = weak.upgrade()
                && let Some(value) = picked.borrow().clone()
            {
                s.set_shortcut(index, value);
                if let Some(window) = weak_window.upgrade() {
                    window.close();
                }
            }
        });
        let weak = Rc::downgrade(self);
        let weak_window = window.downgrade();
        clear.connect_clicked(move |_| {
            if let Some(s) = weak.upgrade() {
                s.set_shortcut(index, String::new());
            }
            if let Some(window) = weak_window.upgrade() {
                window.close();
            }
        });
        let weak_window = window.downgrade();
        cancel.connect_clicked(move |_| {
            if let Some(window) = weak_window.upgrade() {
                window.close();
            }
        });
        let weak = Rc::downgrade(self);
        window.connect_close_request(move |_| {
            if let Some(s) = weak.upgrade() {
                s.capture.borrow_mut().take();
                s.recorder.borrow_mut().take();
            }
            glib::Propagation::Proceed
        });
        let weak_window = window.downgrade();
        let weak = Rc::downgrade(self);
        let seen_active = Cell::new(false);
        window.connect_is_active_notify(move |window| {
            if window.is_active() {
                seen_active.set(true);
                return;
            }
            if seen_active.get() && window.is_visible() {
                let weak_window = weak_window.clone();
                let weak = weak.clone();
                glib::idle_add_local_once(move || {
                    if let Some(window) = weak_window.upgrade()
                        && let Some(s) = weak.upgrade()
                        && window.is_visible()
                        && !window.is_active()
                    {
                        let own_grab = window
                            .surface()
                            .and_then(|surface| surface.downcast::<gdk_x11::X11Surface>().ok())
                            .is_some_and(|surface| {
                                s.capture
                                    .borrow()
                                    .as_ref()
                                    .is_some_and(|capture| capture.has_focus(surface.xid() as u32))
                            });
                        if !own_grab {
                            window.close();
                        }
                    }
                });
            }
        });
        *self.recorder.borrow_mut() = Some(window.clone());
        window.present();
        let on_key: Rc<dyn Fn(gdk::Key, u16)> = Rc::new({
            let weak_window = window.downgrade();
            move |key, mods| {
                if key == gdk::Key::Escape {
                    if let Some(window) = weak_window.upgrade() {
                        window.close();
                    }
                    return;
                }
                if key == gdk::Key::Return && mods == 0 && candidate.borrow().is_some() {
                    accept.emit_clicked();
                    return;
                }
                if Shortcut::is_modifier(key) {
                    return;
                }
                match Shortcut::new(key, mods) {
                    Ok(shortcut) => {
                        let value = shortcut.accelerator();
                        preview.set_accelerator(&value);
                        *candidate.borrow_mut() = Some(value);
                        accept.set_sensitive(true);
                        error.set_text("");
                    }
                    Err(e) => error.set_text(&e.to_string()),
                }
            }
        });
        let is_x11 = gdk::Display::default().is_some_and(|d| d.is::<gdk_x11::X11Display>());
        if !is_x11 {
            let keys = gtk::EventControllerKey::new();
            keys.set_propagation_phase(gtk::PropagationPhase::Capture);
            let on_key = on_key.clone();
            keys.connect_key_pressed(move |_, key, _, modifiers| {
                let mut mask = 0u16;
                if modifiers.contains(gdk::ModifierType::SHIFT_MASK) {
                    mask |= crate::preferences::SHIFT;
                }
                if modifiers.contains(gdk::ModifierType::CONTROL_MASK) {
                    mask |= crate::preferences::CONTROL;
                }
                if modifiers.contains(gdk::ModifierType::ALT_MASK) {
                    mask |= crate::preferences::ALT;
                }
                if modifiers.contains(gdk::ModifierType::SUPER_MASK) {
                    mask |= crate::preferences::SUPER;
                }
                on_key(key, mask);
                glib::Propagation::Stop
            });
            window.add_controller(keys);
            return;
        }
        // Mapping and focus are asynchronous in GTK and the window manager.
        // Wait for them before grabbing; NotViewable is not a key conflict.
        let deadline = std::time::Instant::now() + std::time::Duration::from_secs(2);
        let weak = Rc::downgrade(self);
        glib::timeout_add_local(std::time::Duration::from_millis(25), move || {
            let Some(s) = weak.upgrade() else {
                return glib::ControlFlow::Break;
            };
            if !window.is_visible()
                || !s
                    .recorder
                    .borrow()
                    .as_ref()
                    .is_some_and(|current| current == &window)
            {
                return glib::ControlFlow::Break;
            }
            if window.is_active() {
                let result = (|| -> Result<Option<Rc<KeyboardCapture>>> {
                    let xid = window
                        .surface()
                        .context("Shortcut recorder has no surface")?
                        .downcast::<gdk_x11::X11Surface>()
                        .map_err(|_| anyhow::anyhow!("Shortcut capture requires X11"))?
                        .xid();
                    let on_key = on_key.clone();
                    KeyboardCapture::start(u32::try_from(xid)?, move |key, mods| on_key(key, mods))
                })();
                match result {
                    Ok(Some(capture)) => {
                        *s.capture.borrow_mut() = Some(capture);
                        return glib::ControlFlow::Break;
                    }
                    Ok(None) => {}
                    Err(error) => {
                        window.close();
                        s.error(&error.to_string());
                        return glib::ControlFlow::Break;
                    }
                }
            }
            if std::time::Instant::now() > deadline {
                window.close();
                s.error(
                    "Could not capture the keyboard. Close other shortcut recorders and try again.",
                );
                glib::ControlFlow::Break
            } else {
                glib::ControlFlow::Continue
            }
        });
    }
    fn set_shortcut(self: &Rc<Self>, index: usize, value: String) {
        let mut draft = self.draft.borrow_mut();
        if index == 0 {
            draft.panel_shortcut = value;
        } else {
            draft.emoji_shortcut = value;
        }
        drop(draft);
        self.rebuild();
        self.changed();
    }
}
