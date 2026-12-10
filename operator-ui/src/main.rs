mod cli;
mod developer;
mod models;
mod results;
mod theme;
mod ui;

fn main() -> eframe::Result {
    let root = cli::discover_project_root();
    let commander = std::env::args_os().skip(1).any(|arg| arg == "--commander");
    let title = if commander {
        "SC2 — Commander (Legacy)"
    } else {
        "SC2 — Developer"
    };
    let options = eframe::NativeOptions {
        viewport: eframe::egui::ViewportBuilder::default()
            .with_inner_size([1280.0, 800.0])
            .with_min_inner_size([960.0, 640.0]),
        ..Default::default()
    };
    eframe::run_native(title, options, Box::new(move |cc| {
        theme::apply_theme(&cc.egui_ctx);
        if commander {
            Ok(Box::new(ui::OperatorApp::new(root)))
        } else {
            Ok(Box::new(developer::DeveloperApp::new(root)))
        }
    }))
}
