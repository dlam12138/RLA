#![cfg_attr(target_os = "windows", windows_subsystem = "windows")]

mod controller;
mod pdf_engine;
mod pdf_view;
mod workbench;

use gpui_kit::component::TitleBar;
use gpui_kit::{AppContext as _, TaskExt as _, WindowBounds, px};
use workbench::WorkbenchView;

fn main() {
    gpui_kit::application()
        .with_assets(gpui_kit::assets::Assets)
        .run(|cx| {
            gpui_kit::init(cx);
            let mut options = TitleBar::window_options();
            options.window_bounds = Some(WindowBounds::centered(
                None,
                gpui_kit::size(px(1320.0), px(860.0)),
                cx,
            ));
            options.window_min_size = Some(gpui_kit::size(px(980.0), px(660.0)));
            gpui_kit::open_window(options, cx, |window, cx| {
                cx.new(|cx| WorkbenchView::new(window, cx))
            })
            .detach_and_log_err(cx);
        });
}
