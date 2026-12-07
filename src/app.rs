//! GTK owns one main thread. Rc shares state on that thread; Weak callbacks
//! prevent widgets/timers from keeping the application alive after shutdown.
use crate::{catalog::Catalog, history::History, model::*, x11::Backend};
use crate::{preferences::Preferences, settings_ui::SettingsUi, shortcuts::Shortcuts};
use anyhow::{Context, Result, bail};
use gtk::{gdk, glib, prelude::*};
use std::{
    cell::{Cell, OnceCell, RefCell},
    rc::Rc,
    time::{Duration, Instant},
};

pub struct State {
    application: gtk::Application,
    _hold: gio::ApplicationHoldGuard,
    history: RefCell<History>,
    catalog: Catalog,
    backend: Backend,
    clipboard: gdk::Clipboard,
    ui: OnceCell<Ui>,
    tab: Cell<Tab>,
    page: Cell<usize>,
    rebuilding: Cell<bool>,
    generation: Cell<u64>,
    target: Cell<u32>,
    target_class: RefCell<String>,
    pasting: Cell<bool>,
    transaction: RefCell<Option<Transaction>>,
    timer: RefCell<Option<glib::SourceId>>,
    panel_position: Cell<Option<(i32, i32)>>,
    preferences: RefCell<Preferences>,
    shortcuts: Rc<Shortcuts>,
    settings_window: OnceCell<Rc<SettingsUi>>,
    settings_warning: RefCell<Option<String>>,
}
struct Ui {
    window: gtk::ApplicationWindow,
    search: gtk::SearchEntry,
    category: gtk::ComboBoxText,
    buttons: Vec<(Tab, gtk::ToggleButton)>,
    toolbar: gtk::Box,
    stack: gtk::Stack,
    rows: gtk::ListBox,
    grid: gtk::FlowBox,
    items: RefCell<Vec<Item>>,
    choices: RefCell<Vec<Choice>>,
    footer: gtk::Label,
    previous: gtk::Button,
    next: gtk::Button,
}
struct Transaction {
    target: u32,
    panel: u32,
    shortcut: PasteShortcut,
    phase: u8,
    ready: Instant,
    deadline: Instant,
    focus: Option<gtk::Widget>,
}

impl State {
    pub fn new(application: &gtk::Application) -> Result<Rc<Self>> {
        let display = gdk::Display::default().context("No graphical display")?;
        if !display.is::<gdk_x11::X11Display>() {
            bail!(
                "Automatic paste currently requires an X11 session; Wayland is not implemented yet."
            );
        }
        let directory = crate::data_directory();
        let (preferences, warning) = match Preferences::load(&Preferences::path()) {
            Ok(p) => (p, None),
            Err(error) => (
                Preferences::default(),
                Some(format!(
                    "Could not load settings; defaults are in use. {error}"
                )),
            ),
        };
        let shortcuts = Shortcuts::new()?;
        let state = Rc::new(Self {
            application: application.clone(),
            _hold: application.hold(),
            history: RefCell::new(History::open(&directory)?),
            catalog: Catalog::default(),
            backend: Backend::connect()?,
            clipboard: display.clipboard(),
            ui: OnceCell::new(),
            tab: Cell::new(Tab::Clipboard),
            page: Cell::new(0),
            rebuilding: Cell::new(false),
            generation: Cell::new(0),
            target: Cell::new(0),
            target_class: RefCell::new(String::new()),
            pasting: Cell::new(false),
            transaction: RefCell::new(None),
            timer: RefCell::new(None),
            panel_position: Cell::new(None),
            preferences: RefCell::new(preferences),
            shortcuts,
            settings_window: OnceCell::new(),
            settings_warning: RefCell::new(warning),
        });
        if let Err(error) = state.shortcuts.apply(&state.preferences.borrow()) {
            *state.settings_warning.borrow_mut() = Some(error.to_string());
            eprintln!("WinV shortcuts: {error}");
        }
        let weak = Rc::downgrade(&state);
        state.shortcuts.watch(move |tab| {
            if let Some(state) = weak.upgrade()
                && let Err(error) = state.toggle_for(tab)
            {
                state.error(&error.to_string());
            }
        });
        let weak = Rc::downgrade(&state);
        state.clipboard.connect_changed(move |_| {
            if let Some(s) = weak.upgrade() {
                s.capture(false);
            }
        });
        state.capture(true);
        Ok(state)
    }

    fn capture(self: &Rc<Self>, initial: bool) {
        let generation = self.generation.get().wrapping_add(1);
        self.generation.set(generation);
        if self.clipboard.is_local() {
            return;
        }
        let clipboard = self.clipboard.clone();
        let weak = Rc::downgrade(self);
        glib::MainContext::default().spawn_local(async move {
            // Respect the standard password-manager hint before reading content.
            if clipboard
                .formats()
                .contain_mime_type("x-kde-passwordManagerHint")
                && let Ok((stream, _)) = clipboard
                    .read_future(&["x-kde-passwordManagerHint"], glib::Priority::DEFAULT)
                    .await
                && let Ok(bytes) = stream.read_bytes_future(512, glib::Priority::DEFAULT).await
                && bytes.as_ref() == b"secret"
            {
                return;
            }
            let item = if let Ok(Some(text)) = clipboard.read_text_future().await {
                Item::text(text.as_str()).ok()
            } else if let Ok(Some(texture)) = clipboard.read_texture_future().await {
                if i64::from(texture.width()) * i64::from(texture.height()) * 4 > 32 * 1024 * 1024 {
                    None
                } else {
                    Item::new(
                        ClipKind::Image,
                        texture.save_to_png_bytes().as_ref().to_vec(),
                    )
                    .ok()
                }
            } else {
                None
            };
            let Some(state) = weak.upgrade() else {
                return;
            };
            if generation != state.generation.get() || clipboard.is_local() {
                return;
            }
            if let Some(item) = item {
                if initial
                    && state
                        .history
                        .borrow()
                        .last_published()
                        .ok()
                        .flatten()
                        .as_deref()
                        == Some(&item.id)
                {
                    return;
                }
                let result = state.history.borrow_mut().record_copy(&item);
                match result {
                    Ok(()) => {
                        if state.tab.get() == Tab::Clipboard {
                            state.render();
                        }
                    }
                    Err(error) => state.error(&error.to_string()),
                }
            }
        });
    }

    pub fn status(&self) -> serde_json::Value {
        serde_json::json!({"running":true,"version":env!("CARGO_PKG_VERSION"),"engine":"rust",
            "items":self.history.borrow().count().unwrap_or(0),"display":"x11", "tabs":self.preferences.borrow().visible().iter().map(|tab|tab.key()).collect::<Vec<_>>(),
            "catalog_loaded":self.catalog.loaded(),"code_helper_ready":crate::data_directory().join("code-helper-ready").is_file(),
            "visible":self.ui.get().is_some_and(|ui| ui.window.is_visible()),"active_tab":self.tab.get().key(),
            "pasting":self.pasting.get(),"preferences":*self.preferences.borrow(),
            "settings_visible":self.settings_window.get().is_some_and(|ui|ui.window.is_visible()),
            "shortcut_backend":self.shortcuts.backend(),"settings_warning":*self.settings_warning.borrow()})
    }

    pub fn toggle(self: &Rc<Self>) {
        if let Err(error) = self.toggle_for(None) {
            self.error(&error.to_string());
        }
    }
    pub fn toggle_for(self: &Rc<Self>, requested: Option<Tab>) -> Result<()> {
        if self
            .settings_window
            .get()
            .is_some_and(|ui| ui.window.is_visible())
        {
            self.settings_window.get().unwrap().window.present();
            return Ok(());
        }
        let tab = requested.unwrap_or(self.preferences.borrow().default_tab);
        if !self.preferences.borrow().is_visible(tab) {
            bail!("The {} tab is hidden. Enable it in Settings.", tab.label());
        }
        if self.ui.get().is_some_and(|ui| ui.window.is_visible()) {
            if requested.is_some() && self.tab.get() != tab {
                self.cancel();
                self.ui.get().unwrap().search.set_text("");
                self.set_tab(tab);
                self.ui.get().unwrap().window.present();
                self.ui.get().unwrap().search.grab_focus();
                return Ok(());
            }
            self.hide(true);
            return Ok(());
        }
        self.target.set(self.backend.active().unwrap_or(0));
        *self.target_class.borrow_mut() = self.backend.class(self.target.get()).unwrap_or_default();
        self.ensure_ui();
        let ui = self.ui.get().unwrap();
        self.set_tab(tab);
        ui.search.set_text("");
        ui.window.present();
        if let Some(xid) = self.panel_xid() {
            let _ = self.backend.popup_hints(xid);
            let _ = self.backend.position_popup(
                xid,
                ui.window.width().max(480),
                ui.window.height().max(600),
                ui.window.scale_factor(),
                self.panel_position.get(),
            );
            let _ = self.backend.activate(xid);
        }
        ui.search.grab_focus();
        Ok(())
    }
    pub fn show_settings(self: &Rc<Self>) {
        if !self.ui.get().is_some_and(|ui| ui.window.is_visible())
            && !self
                .settings_window
                .get()
                .is_some_and(|ui| ui.window.is_visible())
        {
            self.target.set(self.backend.active().unwrap_or(0));
            *self.target_class.borrow_mut() =
                self.backend.class(self.target.get()).unwrap_or_default();
        }
        self.hide(false);
        let editor = self.settings_window.get_or_init(|| {
            let weak = Rc::downgrade(self);
            SettingsUi::new(
                &self.application,
                self.preferences.borrow().clone(),
                move |preferences| {
                    weak.upgrade()
                        .context("The application has closed")?
                        .apply_preferences(preferences)
                },
            )
        });
        editor.present(
            self.preferences.borrow().clone(),
            self.settings_warning.borrow().as_deref(),
        );
    }
    fn apply_preferences(&self, mut preferences: Preferences) -> Result<()> {
        preferences.normalize()?;
        let checkpoint = self.shortcuts.checkpoint()?;
        self.shortcuts.apply(&preferences)?;
        if let Err(error) = preferences.save(&Preferences::path()) {
            self.shortcuts
                .restore(checkpoint)
                .context("Could not restore shortcuts after a settings write error")?;
            return Err(error.context("Could not save settings; previous shortcuts restored"));
        }
        *self.preferences.borrow_mut() = preferences;
        self.settings_warning.borrow_mut().take();
        if let Some(ui) = self.ui.get() {
            self.rebuilding.set(true);
            let preferences = self.preferences.borrow();
            let mut previous: Option<&gtk::ToggleButton> = None;
            for entry in &preferences.tabs {
                if let Some((_, button)) = ui.buttons.iter().find(|(tab, _)| *tab == entry.tab) {
                    ui.toolbar.reorder_child_after(button, previous);
                    button.set_visible(entry.visible);
                    previous = Some(button);
                }
            }
            let tab = if preferences.is_visible(self.tab.get()) {
                self.tab.get()
            } else {
                preferences.default_tab
            };
            drop(preferences);
            self.rebuilding.set(false);
            self.set_tab(tab);
        }
        Ok(())
    }
    fn panel_xid(&self) -> Option<u32> {
        self.ui
            .get()?
            .window
            .surface()?
            .downcast::<gdk_x11::X11Surface>()
            .ok()
            .and_then(|surface| u32::try_from(surface.xid()).ok())
    }
    fn cancel(&self) {
        if let Some(timer) = self.timer.borrow_mut().take() {
            timer.remove();
        }
        self.transaction.borrow_mut().take();
        self.pasting.set(false);
    }
    fn hide(&self, restore: bool) {
        self.cancel();
        self.remember_position();
        if let Some(ui) = self.ui.get() {
            ui.window.set_visible(false);
        }
        if restore && self.target.get() != 0 {
            let _ = self.backend.activate(self.target.get());
        }
    }
    fn remember_position(&self) {
        if let Some(xid) = self.panel_xid()
            && let Ok(position) = self.backend.window_position(xid)
        {
            self.panel_position.set(Some(position));
        }
    }
    fn error(&self, message: &str) {
        eprintln!("WinV: {message}");
        if let Some(ui) = self.ui.get() {
            ui.footer.set_text(message);
        }
    }
    fn ensure_ui(self: &Rc<Self>) {
        if self.ui.get().is_some() {
            return;
        }
        let window = gtk::ApplicationWindow::builder()
            .application(&self.application)
            .title("WinV Clipboard")
            .decorated(false)
            .default_width(480)
            .default_height(600)
            .resizable(false)
            .build();
        window.add_css_class("winv-panel");
        let content = gtk::Box::new(gtk::Orientation::Vertical, 10);
        content.set_margin_top(12);
        content.set_margin_bottom(12);
        content.set_margin_start(12);
        content.set_margin_end(12);
        let header = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        let title = gtk::Label::new(Some("WinV Clipboard"));
        title.set_xalign(0.0);
        title.add_css_class("dim-label");
        let handle = gtk::WindowHandle::new();
        handle.set_child(Some(&title));
        handle.set_hexpand(true);
        handle.set_cursor_from_name(Some("grab"));
        handle.set_tooltip_text(Some("Drag here to move the panel away from your text"));
        let close = gtk::Button::from_icon_name("window-close-symbolic");
        close.add_css_class("flat");
        close.set_tooltip_text(Some("Close · Esc"));
        let weak = Rc::downgrade(self);
        close.connect_clicked(move |_| {
            if let Some(s) = weak.upgrade() {
                s.hide(true);
            }
        });
        header.append(&handle);
        let settings = gtk::Button::from_icon_name("emblem-system-symbolic");
        settings.add_css_class("flat");
        settings.set_tooltip_text(Some("Settings"));
        let weak = Rc::downgrade(self);
        settings.connect_clicked(move |_| {
            if let Some(state) = weak.upgrade() {
                state.show_settings();
            }
        });
        header.append(&settings);
        header.append(&close);
        content.append(&header);
        let toolbar = gtk::Box::new(gtk::Orientation::Horizontal, 4);
        let mut buttons = Vec::new();
        for entry in &self.preferences.borrow().tabs {
            let tab = entry.tab;
            let button = gtk::ToggleButton::with_label(tab.label());
            button.set_hexpand(true);
            button.set_tooltip_text(Some(tab.label()));
            let weak = Rc::downgrade(self);
            button.connect_clicked(move |_| {
                if let Some(s) = weak.upgrade()
                    && !s.rebuilding.get()
                {
                    s.set_tab(tab);
                }
            });
            toolbar.append(&button);
            button.set_visible(entry.visible);
            buttons.push((tab, button));
        }
        content.append(&toolbar);
        let search = gtk::SearchEntry::new();
        search.set_placeholder_text(Some("Search…"));
        content.append(&search);
        let category = gtk::ComboBoxText::new();
        content.append(&category);
        let stack = gtk::Stack::new();
        stack.set_vexpand(true);
        let rows = gtk::ListBox::new();
        rows.set_activate_on_single_click(true);
        rows.add_css_class("boxed-list");
        let grid = gtk::FlowBox::new();
        grid.set_activate_on_single_click(true);
        grid.set_selection_mode(gtk::SelectionMode::Single);
        grid.set_max_children_per_line(8);
        grid.set_min_children_per_line(1);
        grid.set_row_spacing(5);
        grid.set_column_spacing(5);
        grid.set_valign(gtk::Align::Start);
        for (name, child) in [
            ("history", rows.clone().upcast::<gtk::Widget>()),
            ("picker", grid.clone().upcast()),
        ] {
            let scroll = gtk::ScrolledWindow::builder()
                .hscrollbar_policy(gtk::PolicyType::Never)
                .child(&child)
                .build();
            stack.add_named(&scroll, Some(name));
        }
        content.append(&stack);
        let bottom = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        let footer = gtk::Label::new(None);
        footer.set_hexpand(true);
        footer.set_xalign(0.0);
        footer.set_ellipsize(gtk::pango::EllipsizeMode::End);
        footer.add_css_class("dim-label");
        let previous = gtk::Button::with_label("‹");
        let next = gtk::Button::with_label("›");
        bottom.append(&footer);
        bottom.append(&previous);
        bottom.append(&next);
        content.append(&bottom);
        window.set_child(Some(&content));
        let provider = gtk::CssProvider::new();
        provider.load_from_data("window.winv-panel { border-radius: 14px; } .emoji-tile { font-family: 'Noto Color Emoji', sans-serif; font-size: 25px; padding: 8px; min-width: 32px; min-height: 36px; } .text-tile { font-size: 17px; padding: 8px; min-height: 36px; }");
        gtk::style_context_add_provider_for_display(
            &gtk::prelude::WidgetExt::display(&window),
            &provider,
            gtk::STYLE_PROVIDER_PRIORITY_APPLICATION,
        );
        self.ui
            .set(Ui {
                window: window.clone(),
                search: search.clone(),
                category: category.clone(),
                buttons,
                toolbar,
                stack,
                rows: rows.clone(),
                grid: grid.clone(),
                items: RefCell::new(Vec::new()),
                choices: RefCell::new(Vec::new()),
                footer,
                previous: previous.clone(),
                next: next.clone(),
            })
            .ok();
        let weak = Rc::downgrade(self);
        search.connect_search_changed(move |_| {
            if let Some(s) = weak.upgrade() {
                s.page.set(0);
                s.render();
            }
        });
        let weak = Rc::downgrade(self);
        search.connect_activate(move |_| {
            if let Some(s) = weak.upgrade() {
                s.render();
                s.choose_index(0);
            }
        });
        let weak = Rc::downgrade(self);
        category.connect_changed(move |_| {
            if let Some(s) = weak.upgrade()
                && !s.rebuilding.get()
            {
                s.page.set(0);
                s.render();
            }
        });
        let weak = Rc::downgrade(self);
        rows.connect_row_activated(move |_, row| {
            if let Some(s) = weak.upgrade() {
                s.choose_index(row.index() as usize);
            }
        });
        let weak = Rc::downgrade(self);
        grid.connect_child_activated(move |_, child| {
            if let Some(s) = weak.upgrade() {
                s.choose_index(child.index() as usize);
            }
        });
        for (button, forward) in [(previous, false), (next, true)] {
            let weak = Rc::downgrade(self);
            button.connect_clicked(move |_| {
                if let Some(s) = weak.upgrade() {
                    s.page.set(if forward {
                        s.page.get() + 1
                    } else {
                        s.page.get().saturating_sub(1)
                    });
                    s.render();
                }
            });
        }
        let weak = Rc::downgrade(self);
        window.connect_is_active_notify(move |window| {
            if window.is_active() || !window.is_visible() {
                return;
            }
            let weak = weak.clone();
            glib::idle_add_local_once(move || {
                if let Some(s) = weak.upgrade()
                    && !s.pasting.get()
                    && s.ui
                        .get()
                        .is_some_and(|ui| !ui.window.is_active() && ui.window.is_visible())
                    // FocusIn can reach GTK after our X11 round-trip. An old
                    // FocusOut notification must not hide the returned panel.
                    && !s.panel_xid().is_some_and(|xid| s.backend.focus_is_within(xid).unwrap_or(false))
                {
                    s.hide(false);
                }
            });
        });
        let weak = Rc::downgrade(self);
        window.connect_close_request(move |_| {
            if let Some(s) = weak.upgrade() {
                s.hide(true);
            }
            glib::Propagation::Stop
        });
        let keys = gtk::EventControllerKey::new();
        keys.set_propagation_phase(gtk::PropagationPhase::Capture);
        let weak = Rc::downgrade(self);
        keys.connect_key_pressed(move |_, key, _, modifiers| {
            let Some(s) = weak.upgrade() else {
                return glib::Propagation::Proceed;
            };
            if key == gdk::Key::Escape {
                s.hide(true);
                return glib::Propagation::Stop;
            }
            if (key == gdk::Key::Tab || key == gdk::Key::ISO_Left_Tab)
                && modifiers.contains(gdk::ModifierType::CONTROL_MASK)
            {
                s.set_tab(s.preferences.borrow().cycle(
                    s.tab.get(),
                    modifiers.contains(gdk::ModifierType::SHIFT_MASK),
                ));
                return glib::Propagation::Stop;
            }
            if key == gdk::Key::Down
                && let Some(ui) = s.ui.get()
                && ui.search.has_focus()
            {
                if s.tab.get() == Tab::Clipboard {
                    if let Some(row) = ui.rows.row_at_index(0) {
                        row.grab_focus();
                    }
                } else if let Some(child) = ui.grid.child_at_index(0) {
                    child.grab_focus();
                }
                return glib::Propagation::Stop;
            }
            glib::Propagation::Proceed
        });
        window.add_controller(keys);
    }
    fn set_tab(&self, tab: Tab) {
        self.tab.set(tab);
        self.page.set(0);
        let Some(ui) = self.ui.get() else {
            return;
        };
        self.rebuilding.set(true);
        for (t, button) in &ui.buttons {
            button.set_active(*t == tab);
        }
        ui.category.remove_all();
        ui.category.append(Some(""), "All categories");
        if let Some(kind) = tab.kind() {
            for category in self.catalog.categories(kind) {
                ui.category.append(Some(&category), &category);
            }
        }
        ui.category.set_active(Some(0));
        ui.category.set_visible(tab.kind().is_some());
        self.rebuilding.set(false);
        self.render();
    }
    fn render(&self) {
        if self.rebuilding.get() {
            return;
        }
        let Some(ui) = self.ui.get() else {
            return;
        };
        let query = ui.search.text();
        if self.tab.get() == Tab::Clipboard {
            while let Some(child) = ui.rows.first_child() {
                ui.rows.remove(&child);
            }
            let items = self.history.borrow().items(&query).unwrap_or_default();
            for item in &items {
                let row_content = gtk::Box::new(gtk::Orientation::Horizontal, 8);
                row_content.set_margin_top(10);
                row_content.set_margin_bottom(10);
                row_content.set_margin_start(10);
                row_content.set_margin_end(10);
                if let Some(text) = item.as_text() {
                    let preview: String = text.chars().take(400).collect();
                    let label = gtk::Label::new(Some(&preview));
                    label.set_wrap(true);
                    label.set_lines(3);
                    label.set_max_width_chars(45);
                    label.set_xalign(0.0);
                    label.set_hexpand(true);
                    label.set_ellipsize(gtk::pango::EllipsizeMode::End);
                    row_content.append(&label);
                } else if let Ok(texture) = gdk::Texture::from_bytes(&glib::Bytes::from(&item.data))
                {
                    let picture = gtk::Picture::for_paintable(&texture);
                    picture.set_size_request(160, 90);
                    picture.set_can_shrink(true);
                    row_content.append(&picture);
                }
                let delete = gtk::Button::from_icon_name("user-trash-symbolic");
                delete.set_tooltip_text(Some("Delete from history"));
                delete.set_valign(gtk::Align::Center);
                let id = item.id.clone();
                let application = self.application.clone();
                // Resolve state through the application action rather than attach unsafe widget data.
                delete.connect_clicked(move |_| {
                    application.activate_action("delete", Some(&id.to_variant()));
                });
                row_content.append(&delete);
                ui.rows.append(&row_content);
            }
            let count = items.len();
            *ui.items.borrow_mut() = items;
            ui.stack.set_visible_child_name("history");
            ui.footer.set_text(&format!(
                "{count} {} · Esc to close",
                if count == 1 { "item" } else { "items" }
            ));
            ui.previous.set_visible(false);
            ui.next.set_visible(false);
        } else {
            while let Some(child) = ui.grid.first_child() {
                ui.grid.remove(&child);
            }
            let choices = if let Some(kind) = self.tab.get().kind() {
                self.catalog.search(
                    kind,
                    &query,
                    ui.category.active_id().as_deref().unwrap_or(""),
                )
            } else {
                self.history
                    .borrow()
                    .recent()
                    .unwrap_or_default()
                    .iter()
                    .filter_map(|(kind, text)| self.catalog.find(*kind, text))
                    .filter(|c| c.matches(&query))
                    .collect()
            };
            let count = choices.len();
            let max_page = count.saturating_sub(1) / PAGE_SIZE;
            self.page.set(self.page.get().min(max_page));
            let start = self.page.get() * PAGE_SIZE;
            let visible: Vec<_> = choices.into_iter().skip(start).take(PAGE_SIZE).collect();
            for choice in &visible {
                let label = gtk::Label::new(Some(&choice.text));
                label.add_css_class(if choice.kind == ChoiceKind::Emoji {
                    "emoji-tile"
                } else {
                    "text-tile"
                });
                label.set_tooltip_text(Some(&format!("{} · {}", choice.name, choice.category)));
                ui.grid.insert(&label, -1);
            }
            *ui.choices.borrow_mut() = visible;
            ui.stack.set_visible_child_name("picker");
            ui.footer.set_text(&if count == 0 {
                "No results".into()
            } else {
                format!(
                    "{count} {} · {}/{}",
                    if count == 1 { "choice" } else { "choices" },
                    self.page.get() + 1,
                    max_page + 1
                )
            });
            ui.previous.set_visible(max_page > 0);
            ui.next.set_visible(max_page > 0);
            ui.previous.set_sensitive(start > 0);
            ui.next.set_sensitive(self.page.get() < max_page);
        }
    }
    fn choose_index(self: &Rc<Self>, index: usize) {
        if self.pasting.get() {
            return;
        }
        let Some(ui) = self.ui.get() else {
            return;
        };
        if self.tab.get() == Tab::Clipboard {
            let item = ui.items.borrow().get(index).cloned();
            if let Some(item) = item {
                let emoji = item.as_text().is_some_and(|t| self.catalog.is_emoji(t));
                self.choose(item, emoji);
            }
        } else {
            let choice = ui.choices.borrow().get(index).cloned();
            if let Some(choice) = choice {
                let _ = self
                    .history
                    .borrow_mut()
                    .remember(choice.kind, &choice.text);
                if let Ok(item) = Item::text(&choice.text) {
                    self.choose(item, choice.kind == ChoiceKind::Emoji);
                }
            }
        }
    }
    fn choose(self: &Rc<Self>, item: Item, emoji: bool) {
        let result = self.begin_paste(item, emoji);
        if let Err(error) = result {
            self.cancel();
            self.error(&error.to_string());
        }
    }
    fn begin_paste(self: &Rc<Self>, item: Item, emoji: bool) -> Result<()> {
        let panel = self.panel_xid().context("Panel has no X11 surface")?;
        let target = self.target.get();
        if target <= 1 || target == panel {
            bail!("No target window is available for paste");
        }
        let (item, shortcut) = paste_plan(
            &item,
            emoji,
            &self.target_class.borrow(),
            crate::data_directory().join("code-helper-ready").is_file(),
        )?;
        self.generation.set(self.generation.get().wrapping_add(1));
        if let Some(text) = item.as_text() {
            self.clipboard.set_text(text);
        } else {
            self.clipboard
                .set_texture(&gdk::Texture::from_bytes(&glib::Bytes::from(&item.data))?);
        }
        self.clipboard.display().sync();
        self.history.borrow().mark_published(&item.id)?;
        // Ask an existing desktop clipboard manager to retain the selection
        // after shutdown. A session without a manager simply declines.
        self.clipboard
            .store_async(glib::Priority::DEFAULT, None::<&gio::Cancellable>, |_| {});
        self.pasting.set(true);
        *self.transaction.borrow_mut() = Some(Transaction {
            target,
            panel,
            shortcut,
            phase: 0,
            ready: Instant::now() + Duration::from_millis(130),
            deadline: Instant::now() + Duration::from_secs(2),
            focus: self
                .ui
                .get()
                .and_then(|ui| gtk::prelude::GtkWindowExt::focus(&ui.window)),
        });
        self.backend.activate(target)?;
        let weak = Rc::downgrade(self);
        let timer = glib::timeout_add_local(Duration::from_millis(25), move || {
            let Some(s) = weak.upgrade() else {
                return glib::ControlFlow::Break;
            };
            match s.tick() {
                Ok(true) => glib::ControlFlow::Continue,
                result => {
                    s.timer.borrow_mut().take();
                    s.transaction.borrow_mut().take();
                    s.pasting.set(false);
                    if let Err(error) = result {
                        s.error(&error.to_string());
                        s.hide(false);
                    }
                    glib::ControlFlow::Break
                }
            }
        });
        *self.timer.borrow_mut() = Some(timer);
        Ok(())
    }
    fn tick(&self) -> Result<bool> {
        // Take the transaction out before calls that can dispatch GTK signals.
        let Some(mut tx) = self.transaction.borrow_mut().take() else {
            return Ok(false);
        };
        let now = Instant::now();
        let active = self.backend.active()?;
        if active != 0 && active != tx.target && active != tx.panel {
            self.remember_position();
            if let Some(ui) = self.ui.get() {
                ui.window.set_visible(false);
            }
            return Ok(false);
        }
        if now > tx.deadline {
            bail!("Timed out while transferring window focus");
        }
        if now >= tx.ready {
            match tx.phase {
                0 if active == tx.target
                    && self.backend.focus_is_within(tx.target)?
                    && !self.backend.modifiers_held()? =>
                {
                    self.backend.paste(tx.shortcut)?;
                    tx.phase = 1;
                    tx.ready = now + Duration::from_millis(140);
                }
                1 => {
                    self.backend.activate(tx.panel)?;
                    tx.phase = 2;
                    tx.ready = now + Duration::from_millis(40);
                }
                2 if active == tx.panel && self.backend.focus_is_within(tx.panel)? => {
                    if let Some(widget) = tx.focus {
                        widget.grab_focus();
                    }
                    return Ok(false);
                }
                _ => {}
            }
        }
        *self.transaction.borrow_mut() = Some(tx);
        Ok(true)
    }
}

pub fn run(arguments: &[String]) -> glib::ExitCode {
    let id = std::env::var("WINV_APP_ID").unwrap_or_else(|_| "org.sayat.WinVClipboard".into());
    let app = gtk::Application::builder()
        .application_id(id)
        .flags(gio::ApplicationFlags::HANDLES_COMMAND_LINE)
        .build();
    let state: Rc<OnceCell<Rc<State>>> = Rc::new(OnceCell::new());
    let shared = state.clone();
    let control_only = arguments
        .iter()
        .any(|arg| arg == "--status" || arg == "--quit");
    app.connect_startup(move |application| {
        if control_only {
            return;
        }
        match State::new(application) {
            Ok(s) => {
                let weak = Rc::downgrade(&s);
                let action = gio::SimpleAction::new("delete", Some(glib::VariantTy::STRING));
                action.connect_activate(move |_, value| {
                    if let Some(s) = weak.upgrade()
                        && let Some(id) = value.and_then(|v| v.str())
                    {
                        let _ = s.history.borrow().remove(id);
                        s.render();
                    }
                });
                application.add_action(&action);
                shared.set(s).ok();
            }
            Err(error) => {
                eprintln!("{error:#}");
                application.quit();
            }
        }
    });
    let shared = state.clone();
    app.connect_command_line(move |application, command| {
        let args = command.arguments();
        if args.iter().any(|a| a == "--quit") {
            application.quit();
            return glib::ExitCode::SUCCESS;
        }
        let Some(s) = shared.get() else {
            if control_only && args.iter().any(|arg| arg == "--status") {
                command.print_literal(&format!("{}\n", serde_json::json!({"running": false, "engine": "rust", "version": env!("CARGO_PKG_VERSION")})));
                application.quit();
                return glib::ExitCode::SUCCESS;
            }
            return glib::ExitCode::FAILURE;
        };
        if args.iter().any(|a| a == "--status") {
            command.print_literal(&format!("{}\n", s.status()));
        } else if args.iter().any(|a|a=="--settings") {
            s.show_settings();
        } else if !args.iter().any(|a| a == "--background") {
            let tab=if args.iter().any(|a|a=="--emoji"){Some(Tab::Emoji)} else if let Some(index)=args.iter().position(|a|a=="--tab") {
                let tab=args.get(index+1).and_then(|s|s.to_str()).and_then(Tab::parse);
                if tab.is_none(){command.printerr_literal("Choose a tab: recent, emoji, kaomoji, symbol or clipboard\n");return glib::ExitCode::FAILURE;}tab
            }else{None};
            if let Err(error)=s.toggle_for(tab){command.printerr_literal(&format!("{error}\n"));return glib::ExitCode::FAILURE;}
        }
        glib::ExitCode::SUCCESS
    });
    app.connect_activate(move |_| {
        if let Some(s) = state.get() {
            s.toggle();
        }
    });
    app.run_with_args(arguments)
}
