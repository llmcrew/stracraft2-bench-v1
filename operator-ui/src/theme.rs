use chrono::{DateTime, FixedOffset, Local};
use eframe::egui::{self, Color32, CornerRadius, FontId, Frame, Margin, RichText, Stroke, Ui, Vec2};

// Shared dark tactical slate palette — calm, high-contrast, operator-focused (Operate mode).
pub const BG_WINDOW: Color32 = Color32::from_rgb(17, 21, 28);
pub const BG_PANEL: Color32 = Color32::from_rgb(23, 28, 38);
pub const BG_CARD: Color32 = Color32::from_rgb(29, 36, 49);
pub const BG_CARD_ALT: Color32 = Color32::from_rgb(25, 31, 43);
pub const BG_SELECTED: Color32 = Color32::from_rgb(28, 49, 82);
pub const BG_CODE: Color32 = Color32::from_rgb(14, 18, 25);
pub const BORDER_SUBTLE: Color32 = Color32::from_rgb(42, 52, 70);
pub const BORDER_ACCENT: Color32 = Color32::from_rgb(75, 139, 255);
pub const BORDER_FOCUS: Color32 = Color32::from_rgb(125, 176, 255);
pub const TEXT_PRIMARY: Color32 = Color32::from_rgb(233, 238, 247);
pub const TEXT_SECONDARY: Color32 = Color32::from_rgb(154, 168, 190);
pub const TEXT_MUTED: Color32 = Color32::from_rgb(142, 157, 181);

pub const READY_BG: Color32 = Color32::from_rgb(19, 49, 36);
pub const READY_FG: Color32 = Color32::from_rgb(74, 222, 128);
pub const UNAVAIL_BG: Color32 = Color32::from_rgb(51, 37, 18);
pub const UNAVAIL_FG: Color32 = Color32::from_rgb(251, 191, 36);
pub const ERROR_BG: Color32 = Color32::from_rgb(53, 23, 27);
pub const ERROR_FG: Color32 = Color32::from_rgb(248, 113, 113);
pub const LLM_BG: Color32 = Color32::from_rgb(58, 34, 16);
pub const LLM_FG: Color32 = Color32::from_rgb(251, 146, 60);
pub const LLM_BTN: Color32 = Color32::from_rgb(180, 83, 9);
pub const INFO_BG: Color32 = Color32::from_rgb(22, 42, 68);
pub const INFO_FG: Color32 = Color32::from_rgb(110, 174, 255);
pub const PRIMARY_BTN: Color32 = Color32::from_rgb(37, 99, 235);
pub const HUMAN_BTN: Color32 = Color32::from_rgb(20, 83, 116);

pub const DIFF_ADD_BG: Color32 = Color32::from_rgb(18, 46, 33);
pub const DIFF_ADD_FG: Color32 = Color32::from_rgb(110, 231, 183);
pub const DIFF_DEL_BG: Color32 = Color32::from_rgb(56, 24, 29);
pub const DIFF_DEL_FG: Color32 = Color32::from_rgb(252, 165, 165);
pub const DIFF_HUNK_BG: Color32 = Color32::from_rgb(24, 39, 64);
pub const DIFF_HUNK_FG: Color32 = Color32::from_rgb(147, 197, 253);

pub fn apply_theme(ctx: &egui::Context) {
    let mut visuals = egui::Visuals::dark();
    visuals.window_fill = BG_WINDOW;
    visuals.panel_fill = BG_PANEL;
    visuals.faint_bg_color = BG_CARD_ALT;
    visuals.extreme_bg_color = BG_CODE;
    visuals.override_text_color = Some(TEXT_PRIMARY);
    visuals.warn_fg_color = UNAVAIL_FG;
    visuals.error_fg_color = ERROR_FG;
    visuals.selection.bg_fill = BG_SELECTED;
    visuals.selection.stroke = Stroke::new(1.5, BORDER_FOCUS);

    visuals.widgets.noninteractive.bg_fill = BG_CARD;
    visuals.widgets.noninteractive.weak_bg_fill = BG_CARD_ALT;
    visuals.widgets.noninteractive.bg_stroke = Stroke::new(1.0, BORDER_SUBTLE);
    visuals.widgets.noninteractive.fg_stroke = Stroke::new(1.0, TEXT_PRIMARY);
    visuals.widgets.noninteractive.corner_radius = CornerRadius::same(6);

    visuals.widgets.inactive.bg_fill = BG_CARD;
    visuals.widgets.inactive.weak_bg_fill = BG_CARD;
    visuals.widgets.inactive.bg_stroke = Stroke::new(1.0, BORDER_SUBTLE);
    visuals.widgets.inactive.fg_stroke = Stroke::new(1.0, TEXT_PRIMARY);
    visuals.widgets.inactive.corner_radius = CornerRadius::same(6);

    visuals.widgets.hovered.bg_fill = Color32::from_rgb(39, 49, 67);
    visuals.widgets.hovered.weak_bg_fill = Color32::from_rgb(39, 49, 67);
    visuals.widgets.hovered.bg_stroke = Stroke::new(1.0, BORDER_ACCENT);
    visuals.widgets.hovered.fg_stroke = Stroke::new(1.0, TEXT_PRIMARY);
    visuals.widgets.hovered.corner_radius = CornerRadius::same(6);
    visuals.widgets.hovered.expansion = 0.0;

    // Instant tactile press response (subtle inward compression on press without shifting neighbors).
    visuals.widgets.active.bg_fill = BG_SELECTED;
    visuals.widgets.active.weak_bg_fill = BG_SELECTED;
    visuals.widgets.active.bg_stroke = Stroke::new(1.5, BORDER_FOCUS);
    visuals.widgets.active.fg_stroke = Stroke::new(1.0, TEXT_PRIMARY);
    visuals.widgets.active.corner_radius = CornerRadius::same(6);
    visuals.widgets.active.expansion = -1.0;

    ctx.set_visuals(visuals);

    let mut style = (*ctx.global_style()).clone();
    style.spacing.item_spacing = Vec2::new(8.0, 8.0);
    style.spacing.button_padding = Vec2::new(10.0, 6.0);
    style.spacing.window_margin = Margin::same(12);
    // Crisp, immediate UI without sluggish default tooltip delays after first hover.
    style.interaction.tooltip_delay = 0.25;
    ctx.set_global_style(style);
}

pub fn surface_frame() -> Frame {
    Frame::new()
        .fill(BG_CARD)
        .stroke(Stroke::new(1.0, BORDER_SUBTLE))
        .corner_radius(CornerRadius::same(8))
        .inner_margin(Margin::same(12))
}

pub fn callout_frame(bg: Color32, border: Color32) -> Frame {
    Frame::new()
        .fill(bg)
        .stroke(Stroke::new(1.0, border))
        .corner_radius(CornerRadius::same(6))
        .inner_margin(Margin::same(10))
}

pub fn status_badge(ui: &mut Ui, text: &str, bg: Color32, fg: Color32) {
    Frame::new()
        .fill(bg)
        .corner_radius(CornerRadius::same(4))
        .inner_margin(Margin::symmetric(6, 2))
        .show(ui, |ui| {
            ui.label(RichText::new(text).size(11.5).strong().color(fg));
        });
}

pub fn mono_badge(ui: &mut Ui, text: &str, bg: Color32, fg: Color32) {
    Frame::new()
        .fill(bg)
        .corner_radius(CornerRadius::same(4))
        .inner_margin(Margin::symmetric(6, 2))
        .show(ui, |ui| {
            ui.label(RichText::new(text).monospace().size(11.5).color(fg));
        });
}

/// Paints a crisp high-contrast keyboard focus outline around custom interactive frames.
pub fn paint_focus_ring(ui: &Ui, rect: egui::Rect, rounding: f32) {
    ui.painter().rect_stroke(
        rect.expand(1.5),
        CornerRadius::same(rounding as u8),
        Stroke::new(2.0, BORDER_FOCUS),
        egui::StrokeKind::Outside,
    );
}

pub fn format_local_time(raw: &str) -> (String, Option<String>) {
    match DateTime::parse_from_rfc3339(raw) {
        Ok(dt) => {
            let local = dt.with_timezone(&Local);
            (
                local.format("%d.%m.%Y %H:%M:%S").to_string(),
                Some(format!("UTC: {}", dt.to_rfc3339())),
            )
        }
        Err(_) => (raw.to_owned(), None),
    }
}

pub fn format_local_hm_sec(dt: DateTime<FixedOffset>) -> String {
    dt.with_timezone(&Local).format("%H:%M:%S").to_string()
}

pub fn format_local_full(dt: DateTime<FixedOffset>) -> String {
    dt.with_timezone(&Local).format("%d.%m.%Y %H:%M:%S").to_string()
}

pub fn format_game_loop(game_loop: Option<u64>) -> String {
    let Some(ticks) = game_loop else {
        return "—".to_owned();
    };
    let secs = (ticks as f64 / 22.4).round() as u64;
    format!("{:02}:{:02}", secs / 60, secs % 60)
}

pub fn localize_phase(phase: &str) -> &str {
    match phase {
        "initial" => "первая версия",
        "change" => "правка",
        "startup-repair" | "repair" => "исправление запуска",
        other => other,
    }
}

pub fn localize_outcome(outcome: &str) -> (&str, Color32, Color32) {
    match outcome {
        "win" => ("Победа", READY_BG, READY_FG),
        "draw" => ("Ничья", INFO_BG, INFO_FG),
        "loss" => ("Поражение", ERROR_BG, ERROR_FG),
        other => (other, BG_CARD_ALT, TEXT_SECONDARY),
    }
}

pub fn localize_status(status: &str) -> &str {
    match status {
        "completed" => "завершён",
        "participant_error" => "ошибка бота",
        "arena_error" => "ошибка арены",
        "not_started" => "не начат",
        "skipped_unavailable" => "пропущен (недоступен)",
        "incomplete" => "не завершён",
        "running" => "выполняется",
        other => other,
    }
}

pub fn plural_ru<'a>(n: usize, one: &'a str, few: &'a str, many: &'a str) -> &'a str {
    let mod100 = n % 100;
    let mod10 = n % 10;
    if (11..=14).contains(&mod100) {
        many
    } else if mod10 == 1 {
        one
    } else if (2..=4).contains(&mod10) {
        few
    } else {
        many
    }
}

pub fn highlight_unified_diff(diff: &str) -> egui::text::LayoutJob {
    let mut job = egui::text::LayoutJob::default();
    let font = FontId::monospace(12.0);
    for (idx, line) in diff.split_inclusive('\n').enumerate() {
        let _ = idx;
        let (fg, bg) = if line.starts_with("+++") || line.starts_with("---") {
            (TEXT_SECONDARY, Color32::TRANSPARENT)
        } else if line.starts_with("@@") {
            (DIFF_HUNK_FG, DIFF_HUNK_BG)
        } else if line.starts_with('+') {
            (DIFF_ADD_FG, DIFF_ADD_BG)
        } else if line.starts_with('-') {
            (DIFF_DEL_FG, DIFF_DEL_BG)
        } else {
            (TEXT_PRIMARY, Color32::TRANSPARENT)
        };
        job.append(
            line,
            0.0,
            egui::TextFormat {
                font_id: font.clone(),
                color: fg,
                background: bg,
                ..Default::default()
            },
        );
    }
    job
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn formats_game_loop_and_plurals_accurately() {
        assert_eq!(format_game_loop(None), "—");
        assert_eq!(format_game_loop(Some(1344)), "01:00");
        assert_eq!(format_game_loop(Some(14304)), "10:39");
        assert_eq!(plural_ru(1, "матч", "матча", "матчей"), "матч");
        assert_eq!(plural_ru(2, "матч", "матча", "матчей"), "матча");
        assert_eq!(plural_ru(5, "матч", "матча", "матчей"), "матчей");
        assert_eq!(plural_ru(11, "матч", "матча", "матчей"), "матчей");
        assert_eq!(plural_ru(21, "матч", "матча", "матчей"), "матч");
    }

    #[test]
    fn highlights_diff_lines_by_prefix() {
        let job = highlight_unified_diff("--- a\n+++ b\n@@ -1 +1 @@\n-old\n+new\n ctx\n");
        // Adjacent --- and +++ headers share identical TextFormat and merge into section 0.
        assert_eq!(job.sections.len(), 5);
        assert_eq!(job.sections[0].format.color, TEXT_SECONDARY);
        assert_eq!(job.sections[1].format.color, DIFF_HUNK_FG);
        assert_eq!(job.sections[2].format.color, DIFF_DEL_FG);
        assert_eq!(job.sections[3].format.color, DIFF_ADD_FG);
        assert_eq!(job.sections[4].format.color, TEXT_PRIMARY);
    }
}
