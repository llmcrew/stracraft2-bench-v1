use super::*;
use crate::theme::{
    self, BG_CARD, BG_CARD_ALT, BG_CODE, BG_SELECTED, BORDER_ACCENT, BORDER_SUBTLE, ERROR_BG,
    ERROR_FG, INFO_BG, INFO_FG, READY_BG, READY_FG, TEXT_MUTED, TEXT_PRIMARY, TEXT_SECONDARY,
    UNAVAIL_BG, UNAVAIL_FG,
};
use std::io::Read;
use std::path::Component;
use std::sync::Arc;

const DIFF_LIMIT: u64 = 512 * 1024;

fn snapshot_file(
    root: &Path,
    directory: &Path,
    entrant: &Path,
    hash: &str,
    declared: &str,
    extension: &str,
) -> Result<PathBuf, String> {
    let relative = Path::new(declared);
    let parent = Path::new("snapshots").join(hash);
    if hash.len() != 64
        || !hash
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        || entrant.components().count() != 1
        || !entrant
            .components()
            .all(|c| matches!(c, Component::Normal(_)))
        || !relative
            .components()
            .all(|c| matches!(c, Component::Normal(_)))
        || relative.parent() != Some(parent.as_path())
        || relative.extension().and_then(|e| e.to_str()) != Some(extension)
    {
        return Err("Путь артефакта не соответствует выбранному снимку.".to_owned());
    }
    let run = verify_run_inside_runs_root(root, directory)?;
    let author = verify_path_inside_run(&run, &run.join(entrant))?;
    let snapshot = verify_path_inside_run(&author, &author.join(&parent))?;
    let path = verify_path_inside_run(&snapshot, &author.join(relative))?;
    if author != run.join(entrant)
        || snapshot != author.join(&parent)
        || path != author.join(relative)
    {
        return Err("Перенаправленные артефакты снимков не читаются.".to_owned());
    }
    Ok(path)
}

fn read_diff(
    root: &Path,
    directory: &Path,
    entrant: &Path,
    hash: &str,
    declared: Option<&str>,
) -> Result<String, String> {
    let declared = declared.ok_or("Путь к diff не сохранён; изменения не реконструируются.")?;
    let path = snapshot_file(root, directory, entrant, hash, declared, "diff")?;
    let file = fs::File::open(&path).map_err(|e| format!("Diff недоступен: {e}"))?;
    let metadata = file.metadata().map_err(|e| format!("Diff недоступен: {e}"))?;
    if !metadata.is_file() || metadata.len() > DIFF_LIMIT {
        return Err(
            "Diff не является обычным файлом или превышает 512 КиБ; предпросмотр недоступен."
                .to_owned(),
        );
    }
    let mut bytes = Vec::with_capacity(metadata.len() as usize);
    file.take(DIFF_LIMIT + 1)
        .read_to_end(&mut bytes)
        .map_err(|e| format!("Ошибка чтения diff: {e}"))?;
    if bytes.len() as u64 > DIFF_LIMIT {
        return Err("Diff превышает 512 КиБ; предпросмотр недоступен.".to_owned());
    }
    String::from_utf8(bytes)
        .map_err(|_| "Diff не является UTF-8; предпросмотр недоступен.".to_owned())
}

struct DiffPreview {
    hash: String,
    declared: Option<String>,
    loaded_at: Instant,
    content: Result<String, String>,
}

fn preview(
    ui: &mut Ui,
    hash: &str,
    version: &Value,
    entrant: &Path,
    artifacts: &Artifacts<'_>,
) {
    let id = egui::Id::unique(("developer-diff", artifacts.root, artifacts.directory, entrant));
    let declared = version["diff"].as_str();
    let cached = ui
        .ctx()
        .data_mut(|data| data.get_temp::<Arc<DiffPreview>>(id));
    // Snapshot artifacts are immutable; retry only missing/unreadable files during live updates.
    let cached = cached.filter(|v| {
        v.hash == hash
            && v.declared.as_deref() == declared
            && (v.content.is_ok() || v.loaded_at.elapsed() < REFRESH)
    });
    let cached = cached.unwrap_or_else(|| {
        let value = Arc::new(DiffPreview {
            hash: hash.to_owned(),
            declared: declared.map(str::to_owned),
            loaded_at: Instant::now(),
            content: read_diff(artifacts.root, artifacts.directory, entrant, hash, declared),
        });
        ui.ctx().data_mut(|data| data.insert_temp(id, value.clone()));
        value
    });
    match &cached.content {
        Ok(diff) if diff.is_empty() => {
            ui.label(RichText::new("Сохранённый diff пуст.").color(TEXT_SECONDARY));
        }
        Ok(diff) => {
            Frame::new()
                .fill(BG_CODE)
                .stroke(egui::Stroke::new(1.0, BORDER_SUBTLE))
                .corner_radius(egui::CornerRadius::same(6))
                .inner_margin(Margin::same(8))
                .show(ui, |ui| {
                    ScrollArea::both()
                        .id_salt(("inline-diff", hash))
                        .max_height(320.0)
                        .show(ui, |ui| {
                            let job = theme::highlight_unified_diff(diff);
                            ui.add(
                                egui::Label::new(job)
                                    .selectable(true)
                                    .wrap_mode(egui::TextWrapMode::Extend),
                            );
                        });
                });
        }
        Err(error) => {
            ui.colored_label(ERROR_FG, error);
        }
    }
}

fn note<'a>(value: &'a Value) -> Option<&'a str> {
    ["author_note", "note", "explanation"]
        .into_iter()
        .find_map(|key| value[key].as_str().filter(|s| !s.trim().is_empty()))
}

fn version_title(kind: &str) -> &str {
    match kind {
        "initial" => "Исходная версия",
        "repair" | "startup-repair" => "Исправление запуска",
        "change" => "Изменение кода",
        other => other,
    }
}

fn scope_label(scope: &str) -> &str {
    match scope {
        "initial" => "исходный код",
        "patch" => "локальная правка",
        "full_rewrite" => "масштабная переработка",
        other => other,
    }
}

fn is_failed_model_response(event: &Value) -> bool {
    event["event"] == "model_response"
        && (event["error"].as_str().is_some_and(|s| !s.trim().is_empty())
            || event["exit_code"].as_i64().is_some_and(|code| code != 0))
}

enum Entry<'a> {
    Version(&'a str, &'a Value),
    Event(&'a Value),
}

impl Entry<'_> {
    fn at(&self) -> &str {
        match self {
            Self::Version(_, v) => text(v, "created_at"),
            Self::Event(e) => text(e, "at"),
        }
    }
}

fn entries(state: &Value) -> Vec<Entry<'_>> {
    let mut entries: Vec<_> = fields(&state["snapshots"])
        .map(|(hash, version)| Entry::Version(hash, version))
        .collect();
    entries.extend(
        rows(&state["events"])
            .filter(|e| {
                matches!(
                    e["event"].as_str(),
                    Some(
                        "model_request"
                            | "working_candidate_selected"
                            | "checkout"
                            | "development_stopped"
                            | "submission_rejected"
                            | "decision"
                    )
                ) || is_failed_model_response(e)
            })
            .map(Entry::Event),
    );
    entries.sort_by(|a, b| a.at().cmp(b.at()));
    entries
}

fn patch_change_label(key: &str) -> &str {
    match key {
        "outcome" => "исход",
        "status" => "статус",
        "peak_food_army" => "пик армии (лимит)",
        "workers_at_2688" => "рабочих на 02:00",
        "supply_blocked_samples" => "замеров блок-сапплая",
        "production_idle_samples" => "замеров простоя производства",
        other => other,
    }
}

fn format_patch_value(key: &str, v: &Value) -> String {
    if let Some(s) = v.as_str() {
        if key == "outcome" {
            return theme::localize_outcome(s).0.to_owned();
        }
        if key == "status" {
            return theme::localize_status(s).to_owned();
        }
        return s.to_owned();
    }
    if let Some(n) = v.as_i64() {
        return n.to_string();
    }
    if let Some(n) = v.as_u64() {
        return n.to_string();
    }
    if let Some(f) = v.as_f64() {
        return format!("{f:.2}");
    }
    if let Some(b) = v.as_bool() {
        return if b { "да" } else { "нет" }.to_owned();
    }
    "—".to_owned()
}

pub(super) fn show_match_diagnostics(ui: &mut Ui, row: &Value) {
    let completed = row["status"].as_str() == Some("completed");
    for (label, key) in [
        ("Причина", "reason"),
        ("Ошибка реплея", "replay_error"),
        ("Техническая сторона", "technical_side"),
    ] {
        if let Some(detail) = row[key].as_str().filter(|s| !s.trim().is_empty()) {
            if key == "reason" && completed && detail == "game_result" {
                continue;
            }
            ui.horizontal_wrapped(|ui| {
                ui.label(RichText::new(format!("{label}:")).size(12.0).color(TEXT_SECONDARY));
                ui.label(
                    RichText::new(detail)
                        .size(12.0)
                        .color(if key == "replay_error" || (key == "reason" && !completed) {
                            UNAVAIL_FG
                        } else {
                            TEXT_PRIMARY
                        }),
                );
            });
        }
    }

    let mech = &row["diagnostics"]["mechanics"];
    if mech.is_object() {
        let mut items = Vec::new();
        if mech["program_fault"].as_bool() == Some(true) {
            items.push("сбой программы бота".to_owned());
        }
        if mech["arena_fault"].as_bool() == Some(true) {
            items.push("сбой арены".to_owned());
        }
        if let Some(t) = mech["supply_chain"]["supply_expanded_at_loop"].as_u64() {
            items.push(format!("рост лимита: {}", theme::format_game_loop(Some(t))));
        }
        if let Some(t) = mech["army_chain"]["first_army_at_loop"].as_u64() {
            items.push(format!("первая армия: {}", theme::format_game_loop(Some(t))));
        }
        if !items.is_empty() {
            ui.label(
                RichText::new(format!("Механика: {}", items.join("  ·  ")))
                    .size(12.0)
                    .color(TEXT_SECONDARY),
            );
        }
    }

    let changes = &row["patch_effect"]["changes"];
    if changes.as_object().is_some_and(|m| !m.is_empty()) {
        ui.horizontal_wrapped(|ui| {
            ui.label(
                RichText::new("Эффект правки:")
                    .size(12.0)
                    .color(TEXT_SECONDARY),
            );
            for (k, pair) in fields(changes) {
                let before = format_patch_value(k, &pair["parent"]);
                let after = format_patch_value(k, &pair["child"]);
                theme::mono_badge(
                    ui,
                    &format!("{}: {} → {}", patch_change_label(k), before, after),
                    BG_CARD_ALT,
                    TEXT_PRIMARY,
                );
            }
        });
    }
}

pub(super) fn show(
    ui: &mut Ui,
    state: &Value,
    entrant: &Path,
    author_label: &str,
    newest_first: &mut bool,
    artifacts: &mut Artifacts<'_>,
) {
    let entries = entries(state);
    if entries.is_empty() {
        theme::surface_frame().show(ui, |ui| {
            ui.label(
                RichText::new("Версии и публичные решения для этого автора пока не сохранены.")
                    .color(TEXT_SECONDARY),
            );
        });
        return;
    }

    // Index training matches by snapshot hash for instant linking.
    let mut matches_by_hash: HashMap<&str, Vec<&Value>> = HashMap::new();
    for m in rows(&state["matches"]) {
        if let Some(h) = m["hash"].as_str() {
            matches_by_hash.entry(h).or_default().push(m);
        }
    }

    let selection_id = egui::Id::unique(("developer-version", artifacts.directory, entrant));
    let mut selected = ui
        .ctx()
        .data_mut(|data| data.get_temp::<String>(selection_id))
        .filter(|hash| state["snapshots"][hash].is_object());
    if selected.is_none() {
        selected = entries.iter().rev().find_map(|entry| match entry {
            Entry::Version(hash, _) => Some((*hash).to_owned()),
            _ => None,
        });
    }

    // Toolbar above the split view
    ui.horizontal_wrapped(|ui| {
        let snap_count = fields(&state["snapshots"]).count();
        let admitted_count = fields(&state["snapshots"])
            .filter(|(_, v)| v["admitted"].as_bool() == Some(true))
            .count();
        ui.label(
            RichText::new(format!(
                "Версий: {snap_count} (допущено: {admitted_count})  ·  Событий: {}",
                entries.len().saturating_sub(snap_count)
            ))
            .monospace()
            .size(12.5)
            .color(TEXT_SECONDARY),
        );
        if let Some(source) = state["source_run"].as_str() {
            ui.label(
                RichText::new(format!("· импорт из {source}"))
                    .size(12.0)
                    .color(TEXT_MUTED),
            );
        }
        ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
            let mut order = *newest_first;
            ui.selectable_value(&mut order, false, "Сначала старые");
            ui.selectable_value(&mut order, true, "Сначала новые");
            *newest_first = order;
        });
    });
    ui.label(
        RichText::new(
            "Только публичные заметки, матчи, ошибки и diff. Скрытые рассуждения и приватные сессии не загружаются.",
        )
        .size(12.0)
        .color(TEXT_MUTED),
    );
    ui.add_space(6.0);

    let ordered: Vec<&Entry<'_>> = if *newest_first {
        entries.iter().rev().collect()
    } else {
        entries.iter().collect()
    };

    let avail_w = ui.available_width();
    let split = avail_w >= 680.0;
    let mut jumped_to: Option<String> = None;

    if split {
        let left_w = (avail_w * 0.40).clamp(260.0, 390.0);
        let right_w = (avail_w - left_w - 10.0).max(320.0);
        let split_h = ui.available_height().clamp(430.0, 620.0);
        ui.horizontal_top(|ui| {
            ui.allocate_ui_with_layout(
                egui::vec2(left_w, split_h),
                egui::Layout::top_down(egui::Align::Min),
                |ui| {
                    render_timeline(
                        ui,
                        split_h,
                        &ordered,
                        &matches_by_hash,
                        &mut selected,
                        &mut jumped_to,
                        selection_id,
                        state,
                        entrant,
                    );
                },
            );
            ui.add_space(2.0);
            ui.allocate_ui_with_layout(
                egui::vec2(right_w, 0.0),
                egui::Layout::top_down(egui::Align::Min),
                |ui| {
                    render_inspector(
                        ui,
                        state,
                        selected.as_deref(),
                        &matches_by_hash,
                        author_label,
                        entrant,
                        &mut jumped_to,
                        artifacts,
                    );
                },
            );
        });
    } else {
        render_timeline(
            ui,
            260.0,
            &ordered,
            &matches_by_hash,
            &mut selected,
            &mut jumped_to,
            selection_id,
            state,
            entrant,
        );
        ui.add_space(8.0);
        render_inspector(
            ui,
            state,
            selected.as_deref(),
            &matches_by_hash,
            author_label,
            entrant,
            &mut jumped_to,
            artifacts,
        );
    }

    if let Some(target_hash) = jumped_to
        && state["snapshots"][&target_hash].is_object()
    {
        ui.ctx()
            .data_mut(|data| data.insert_temp(selection_id, target_hash));
    }
}

#[allow(clippy::too_many_arguments)]
fn render_timeline(
    ui: &mut Ui,
    list_h: f32,
    ordered: &[&Entry<'_>],
    matches_by_hash: &HashMap<&str, Vec<&Value>>,
    selected: &mut Option<String>,
    jumped_to: &mut Option<String>,
    selection_id: egui::Id,
    state: &Value,
    entrant: &Path,
) {
    ScrollArea::vertical()
        .id_salt(("developer-history-list", entrant))
        .min_scrolled_height(list_h)
        .max_height(list_h)
        .auto_shrink([false, false])
        .show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            for (idx, entry) in ordered.iter().enumerate() {
                ui.push_id(("hist-row", idx), |ui| match entry {
                    Entry::Version(hash, version) => {
                        let is_selected = selected.as_deref() == Some(*hash);
                        let (bg, border) = if is_selected {
                            (BG_SELECTED, BORDER_ACCENT)
                        } else {
                            (BG_CARD, BORDER_SUBTLE)
                        };
                        let resp = Frame::new()
                            .fill(bg)
                            .stroke(egui::Stroke::new(1.0, border))
                            .corner_radius(egui::CornerRadius::same(6))
                            .inner_margin(Margin::symmetric(10, 8))
                            .show(ui, |ui| {
                                ui.set_min_width(ui.available_width());
                                ui.horizontal_wrapped(|ui| {
                                    ui.label(
                                        RichText::new(hash_label(hash))
                                            .monospace()
                                            .strong()
                                            .color(TEXT_PRIMARY),
                                    );
                                    ui.label(
                                        RichText::new(version_title(text(version, "kind")))
                                            .size(12.5)
                                            .color(TEXT_SECONDARY),
                                    );
                                    match version["admitted"].as_bool() {
                                        Some(true) => {
                                            theme::status_badge(ui, "Допущена", READY_BG, READY_FG);
                                        }
                                        Some(false) => {
                                            theme::status_badge(
                                                ui,
                                                "Не допущена",
                                                ERROR_BG,
                                                ERROR_FG,
                                            );
                                        }
                                        None => {}
                                    }
                                    if state["champion"].as_str() == Some(*hash) {
                                        theme::status_badge(ui, "Чемпион", INFO_BG, INFO_FG);
                                    } else if state["working_candidate"].as_str() == Some(*hash) {
                                        theme::status_badge(ui, "Текущая", BG_CARD_ALT, INFO_FG);
                                    }
                                });

                                let (local_at, utc_tip) =
                                    theme::format_local_time(text(version, "created_at"));
                                ui.horizontal_wrapped(|ui| {
                                    let t_lbl = ui.label(
                                        RichText::new(local_at)
                                            .monospace()
                                            .size(11.5)
                                            .color(TEXT_MUTED),
                                    );
                                    if let Some(utc) = utc_tip {
                                        t_lbl.on_hover_text(utc);
                                    }
                                    if version["diff_stats"].is_object() {
                                        let added = version["diff_stats"]["added_lines"]
                                            .as_u64()
                                            .map_or_else(|| "?".to_owned(), |n| n.to_string());
                                        let removed = version["diff_stats"]["removed_lines"]
                                            .as_u64()
                                            .map_or_else(|| "?".to_owned(), |n| n.to_string());
                                        ui.label(
                                            RichText::new(format!("+{added} / −{removed}"))
                                                .monospace()
                                                .size(11.5)
                                                .color(TEXT_SECONDARY),
                                        );
                                    }
                                });

                                // Linked match summary line directly on the timeline item
                                if let Some(matches) = matches_by_hash.get(hash) {
                                    for m in matches {
                                        let opp = m["training_opponent"]["label"]
                                            .as_str()
                                            .unwrap_or_else(|| text(m, "match_id"));
                                        let (out_ru, obg, ofg) =
                                            theme::localize_outcome(text(m, "outcome"));
                                        let dur =
                                            theme::format_game_loop(m["game_loop"].as_u64());
                                        ui.horizontal_wrapped(|ui| {
                                            theme::status_badge(ui, out_ru, obg, ofg);
                                            ui.label(
                                                RichText::new(format!("{opp}  ·  {dur}"))
                                                    .size(12.0)
                                                    .color(TEXT_PRIMARY),
                                            );
                                        });
                                    }
                                }

                                if let Some(n) = note(version) {
                                    let preview_text: String = n.chars().take(105).collect();
                                    let suffix = if n.chars().count() > 105 { "…" } else { "" };
                                    ui.label(
                                        RichText::new(format!("{preview_text}{suffix}"))
                                            .size(12.0)
                                            .color(TEXT_SECONDARY),
                                    );
                                }
                            });

                        let click = ui.interact(
                            resp.response.rect,
                            ui.scope_id().with(("pick-ver", *hash)),
                            egui::Sense::click(),
                        );
                        if click.has_focus() {
                            theme::paint_focus_ring(ui, resp.response.rect, 6.0);
                        }
                        if click.clicked() {
                            *selected = Some((*hash).to_owned());
                            ui.ctx()
                                .data_mut(|data| data.insert_temp(selection_id, (*hash).to_owned()));
                        }
                        click.on_hover_text(*hash);
                    }
                    Entry::Event(value) => {
                        render_event_card(ui, value, state, jumped_to);
                    }
                });
                ui.add_space(5.0);
            }
        });
}

fn render_event_card(
    ui: &mut Ui,
    value: &Value,
    state: &Value,
    jumped_to: &mut Option<String>,
) {
    let name = text(value, "event");
    let (local_at, utc_tip) = theme::format_local_time(text(value, "at"));

    let (title, badge_bg, badge_fg, frame_bg, frame_border) = match name {
        "model_request" => {
            let req = value["request"]
                .as_u64()
                .map_or_else(String::new, |n| format!(" №{n}"));
            (
                format!("Запрос к модели{req}"),
                BG_CARD_ALT,
                TEXT_SECONDARY,
                BG_CARD_ALT,
                BORDER_SUBTLE,
            )
        }
        "model_response" => {
            let req = value["request"]
                .as_u64()
                .map_or_else(String::new, |n| format!(" №{n}"));
            (
                format!("Сбой ответа модели{req}"),
                ERROR_BG,
                ERROR_FG,
                ERROR_BG,
                ERROR_FG,
            )
        }
        "working_candidate_selected" | "checkout" => (
            "Переключение основы (checkout)".to_owned(),
            INFO_BG,
            INFO_FG,
            BG_CARD_ALT,
            BORDER_SUBTLE,
        ),
        "submission_rejected" => (
            "Правка отклонена".to_owned(),
            UNAVAIL_BG,
            UNAVAIL_FG,
            UNAVAIL_BG,
            UNAVAIL_FG,
        ),
        "development_stopped" => (
            "Разработка остановлена".to_owned(),
            INFO_BG,
            INFO_FG,
            BG_CARD_ALT,
            BORDER_ACCENT,
        ),
        "decision" => (
            "Публичное решение протокола".to_owned(),
            BG_CARD_ALT,
            TEXT_PRIMARY,
            BG_CARD_ALT,
            BORDER_SUBTLE,
        ),
        _ => return,
    };

    Frame::new()
        .fill(frame_bg)
        .stroke(egui::Stroke::new(1.0, frame_border))
        .corner_radius(egui::CornerRadius::same(6))
        .inner_margin(Margin::symmetric(10, 6))
        .show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.horizontal_wrapped(|ui| {
                theme::status_badge(ui, &title, badge_bg, badge_fg);
                let t_lbl = ui.label(
                    RichText::new(local_at)
                        .monospace()
                        .size(11.5)
                        .color(TEXT_MUTED),
                );
                if let Some(utc) = utc_tip {
                    t_lbl.on_hover_text(utc);
                }
            });

            if name == "model_request" {
                let model = &value["model"];
                let source = model["model"]
                    .as_str()
                    .or_else(|| model["selector"].as_str())
                    .or_else(|| model.as_str())
                    .or_else(|| model["name"].as_str())
                    .unwrap_or("не указана");
                let effort = model["thinking"]
                    .as_str()
                    .or_else(|| model["effort"].as_str());
                let phase = theme::localize_phase(text(value, "phase"));
                let summary = match effort {
                    Some(e) => format!("{source} ({e})  ·  этап: {phase}"),
                    None => format!("{source}  ·  этап: {phase}"),
                };
                ui.label(RichText::new(summary).size(12.0).color(TEXT_SECONDARY));
                return;
            }

            if name == "model_response" {
                let phase = theme::localize_phase(text(value, "phase"));
                let err = value["error"]
                    .as_str()
                    .filter(|s| !s.trim().is_empty())
                    .unwrap_or("Запрос завершился с ошибкой");
                let exit_note = value["exit_code"]
                    .as_i64()
                    .map(|c| format!(" (код выхода {c})"))
                    .unwrap_or_default();
                ui.label(
                    RichText::new(format!("Этап: {phase}  ·  {err}{exit_note}"))
                        .size(12.5)
                        .color(TEXT_PRIMARY),
                );
                return;
            }

            for (label, key) in [
                ("Предыдущая основа", "previous"),
                ("Рабочая основа", "working_candidate"),
                ("Версия", "hash"),
                ("Выбор", "checkout"),
                ("Решение", "decision"),
                ("Матч", "match_id"),
            ] {
                if let Some(val) = value[key].as_str() {
                    ui.horizontal_wrapped(|ui| {
                        ui.label(RichText::new(format!("{label}:")).size(12.0).color(TEXT_MUTED));
                        if state["snapshots"][val].is_object() {
                            if ui
                                .link(RichText::new(hash_label(val)).monospace().size(12.0))
                                .on_hover_text(format!("Перейти к версии {val}"))
                                .clicked()
                            {
                                *jumped_to = Some(val.to_owned());
                            }
                        } else {
                            ui.label(
                                RichText::new(hash_label(val))
                                    .monospace()
                                    .size(12.0)
                                    .color(TEXT_PRIMARY),
                            )
                            .on_hover_text(val);
                        }
                    });
                }
            }

            if let Some(reason) = value["reason"].as_str().filter(|s| !s.trim().is_empty()) {
                let reason_text = if name == "development_stopped" {
                    activity::stop_reason(reason)
                } else {
                    reason
                };
                ui.label(
                    RichText::new(format!("Причина: {reason_text}"))
                        .size(12.0)
                        .color(TEXT_SECONDARY),
                );
            }
            if let Some(n) = note(value) {
                ui.label(RichText::new(n).size(12.0).color(TEXT_PRIMARY));
            }
        });
}

#[allow(clippy::too_many_arguments)]
fn render_inspector(
    ui: &mut Ui,
    state: &Value,
    selected: Option<&str>,
    matches_by_hash: &HashMap<&str, Vec<&Value>>,
    author_label: &str,
    entrant: &Path,
    jumped_to: &mut Option<String>,
    artifacts: &mut Artifacts<'_>,
) {
    let Some(hash) = selected else {
        theme::surface_frame().show(ui, |ui| {
            ui.label(
                RichText::new("Выберите версию в списке слева, чтобы увидеть матч, пояснение и diff.")
                    .color(TEXT_SECONDARY),
            );
        });
        return;
    };
    let version = &state["snapshots"][hash];

    theme::surface_frame().show(ui, |ui| {
        ui.set_min_width(ui.available_width());

        // 1. Model, version & parent
        ui.horizontal_wrapped(|ui| {
            ui.label(
                RichText::new(format!("Версия {}", hash_label(hash)))
                    .size(16.0)
                    .strong()
                    .monospace()
                    .color(TEXT_PRIMARY),
            )
            .on_hover_text(hash);
            match version["admitted"].as_bool() {
                Some(true) => theme::status_badge(ui, "Допущена", READY_BG, READY_FG),
                Some(false) => theme::status_badge(ui, "Не допущена", ERROR_BG, ERROR_FG),
                None => theme::status_badge(ui, "Допуск не указан", BG_CARD_ALT, TEXT_SECONDARY),
            }
            if state["champion"].as_str() == Some(hash) {
                theme::status_badge(ui, "Чемпион", INFO_BG, INFO_FG);
            } else if state["working_candidate"].as_str() == Some(hash) {
                theme::status_badge(ui, "Текущая рабочая", BG_CARD_ALT, INFO_FG);
            }
        });

        ui.horizontal_wrapped(|ui| {
            ui.label(RichText::new(author_label).size(12.5).color(TEXT_PRIMARY));
            ui.label(RichText::new("·").color(TEXT_MUTED));
            ui.label(
                RichText::new(version_title(text(version, "kind")))
                    .size(12.5)
                    .color(TEXT_SECONDARY),
            );
            let (local_at, utc_tip) = theme::format_local_time(text(version, "created_at"));
            ui.label(RichText::new("·").color(TEXT_MUTED));
            let t_lbl = ui.label(
                RichText::new(local_at)
                    .monospace()
                    .size(12.0)
                    .color(TEXT_MUTED),
            );
            if let Some(utc) = utc_tip {
                t_lbl.on_hover_text(utc);
            }
        });

        ui.horizontal_wrapped(|ui| {
            match version["parent"].as_str() {
                Some(parent) => {
                    ui.label(RichText::new("Родитель:").size(12.5).color(TEXT_SECONDARY));
                    if state["snapshots"][parent].is_object() {
                        if ui
                            .link(RichText::new(hash_label(parent)).monospace().size(12.5))
                            .on_hover_text(format!("Перейти к родительской версии {parent}"))
                            .clicked()
                        {
                            *jumped_to = Some(parent.to_owned());
                        }
                    } else {
                        ui.label(
                            RichText::new(hash_label(parent))
                                .monospace()
                                .size(12.5)
                                .color(TEXT_PRIMARY),
                        )
                        .on_hover_text(parent);
                    }
                }
                None if version["kind"] == "initial" => {
                    ui.label(
                        RichText::new("Исходная версия (сравнение с пустым файлом)")
                            .size(12.5)
                            .color(TEXT_SECONDARY),
                    );
                }
                None => {
                    ui.label(
                        RichText::new("Родительская версия не указана")
                            .size(12.5)
                            .color(TEXT_SECONDARY),
                    );
                }
            }

            if version["diff_stats"].is_object() {
                let stats = &version["diff_stats"];
                let added = stats["added_lines"]
                    .as_u64()
                    .map_or_else(|| "?".to_owned(), |n| n.to_string());
                let removed = stats["removed_lines"]
                    .as_u64()
                    .map_or_else(|| "?".to_owned(), |n| n.to_string());
                ui.label(RichText::new("·").color(TEXT_MUTED));
                ui.label(
                    RichText::new(format!(
                        "{}  +{added} / −{removed} строк",
                        scope_label(text(stats, "scope"))
                    ))
                    .monospace()
                    .size(12.0)
                    .color(TEXT_SECONDARY),
                );
            }
        });

        // 2. Linked training match outcome or failure
        ui.add_space(6.0);
        ui.separator();
        ui.add_space(4.0);
        if let Some(matches) = matches_by_hash.get(hash) {
            for m in matches {
                let id = text(m, "match_id");
                let opp = &m["training_opponent"];
                let opp_label = opp["label"].as_str().unwrap_or(id);
                let opp_race = opp["race"].as_str();
                let (out_ru, obg, ofg) = theme::localize_outcome(text(m, "outcome"));
                let status_ru = theme::localize_status(text(m, "status"));
                let dur = theme::format_game_loop(m["game_loop"].as_u64());

                let opp_text = match opp_race {
                    Some(race)
                        if !race.is_empty()
                            && !opp_label.to_lowercase().contains(&race.to_lowercase()) =>
                    {
                        format!("{opp_label} ({race})")
                    }
                    _ => opp_label.to_owned(),
                };
                ui.horizontal_wrapped(|ui| {
                    theme::status_badge(ui, out_ru, obg, ofg);
                    ui.label(RichText::new(opp_text).strong().color(TEXT_PRIMARY));
                    ui.label(
                        RichText::new(format!("· {status_ru} · {dur}"))
                            .monospace()
                            .size(12.0)
                            .color(TEXT_SECONDARY),
                    );
                    artifacts.match_files_inline(ui, &entrant.join(id), m);
                });
                show_match_diagnostics(ui, m);
            }
        } else {
            ui.label(
                RichText::new("Тренировочный матч для этой версии не записан.")
                    .size(12.5)
                    .color(TEXT_MUTED),
            );
        }

        // 3. Public author explanation (strictly public fields only)
        ui.add_space(6.0);
        ui.separator();
        ui.add_space(4.0);
        ui.label(
            RichText::new("Публичное пояснение автора")
                .strong()
                .size(13.0)
                .color(TEXT_PRIMARY),
        );
        if let Some(n) = note(version) {
            ui.label(RichText::new(n).color(TEXT_PRIMARY));
        } else if version["hypothesis"].is_object() || version["reason"].as_str().is_some() {
            ui.label(
                RichText::new(
                    "Публичная заметка author_note не сохранена; показаны записанные исторические поля.",
                )
                .size(12.5)
                .color(TEXT_SECONDARY),
            );
        } else {
            ui.label(
                RichText::new("Публичное пояснение не записано; мотив неизвестен.")
                    .size(12.5)
                    .color(TEXT_MUTED),
            );
        }
        if let Some(reason) = version["reason"].as_str().filter(|s| !s.trim().is_empty()) {
            ui.label(
                RichText::new(format!("Записанная причина: {reason}"))
                    .size(12.5)
                    .color(TEXT_SECONDARY),
            );
        }
        let historical = &version["hypothesis"];
        if historical.is_object() {
            for (label, key) in [
                ("Что изменено", "change_summary"),
                ("Публичное обоснование", "hypothesis"),
                ("Указанный автором матч", "evidence_match_id"),
                ("Прогноз автора (не результат)", "prediction"),
            ] {
                if let Some(val) = historical[key].as_str().filter(|s| !s.trim().is_empty()) {
                    ui.label(RichText::new(format!("{label}: {val}")).size(12.5));
                }
            }
        }

        // 4. Saved diff & artifact links
        ui.add_space(6.0);
        ui.separator();
        ui.add_space(4.0);
        ui.horizontal_wrapped(|ui| {
            ui.label(
                RichText::new("Изменения кода (diff)")
                    .strong()
                    .size(13.0)
                    .color(TEXT_PRIMARY),
            );
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                for (label, key, extension) in [("Diff в Проводнике", "diff", "diff"), ("Код bot.py", "path", "py")] {
                    if let Some(declared) = version[key].as_str() {
                        let verified = snapshot_file(
                            artifacts.root,
                            artifacts.directory,
                            entrant,
                            hash,
                            declared,
                            extension,
                        );
                        let exists = verified.as_ref().is_ok_and(|p| p.is_file());
                        let btn = ui.add_enabled(exists, egui::Button::new(label));
                        let tip = if exists {
                            format!("Показать в Проводнике: {declared}")
                        } else {
                            format!("Файл отсутствует на диске: {declared}")
                        };
                        if btn.on_hover_text(tip).clicked()
                            && let Ok(path) = verified
                        {
                            *artifacts.error =
                                reveal_run_file(artifacts.root, artifacts.directory, &path).err();
                        }
                    }
                }
            });
        });
        ui.add_space(4.0);
        preview(ui, hash, version, entrant, artifacts);
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn chronology_keeps_public_decisions_and_failed_responses_but_ignores_private_fields() {
        let state = json!({
            "snapshots": {
                "b": {"created_at": "2026-01-02", "author_note": "because report m1"},
                "a": {"created_at": "2026-01-01"}
            },
            "events": [
                {"event": "model_response", "at": "2026-01-01T12:00:00Z", "request": 1, "phase": "initial", "error": "Pi request timed out"},
                {"event": "working_candidate_selected", "at": "2026-01-03", "reason": "return to baseline"},
                {"event": "model_response", "at": "2026-01-04", "exit_code": 0, "response": "private.jsonl"},
                {"event": "development_stopped", "at": "2026-01-05", "author_note": "stop after evidence"}
            ]
        });
        let list = entries(&state);
        assert_eq!(
            list.iter().map(Entry::at).collect::<Vec<_>>(),
            [
                "2026-01-01",
                "2026-01-01T12:00:00Z",
                "2026-01-02",
                "2026-01-03",
                "2026-01-05"
            ]
        );
        assert_eq!(note(&state["snapshots"]["a"]), None);
        assert_eq!(note(&state["snapshots"]["b"]), Some("because report m1"));
    }

    #[test]
    fn diff_reader_is_bounded_confined_and_reports_missing_or_invalid_data() {
        let root = std::env::temp_dir().join(format!("sc2-diff-{}", Uuid::new_v4()));
        let directory = root.join("runs/repeat");
        let entrant = Path::new("entrant-test");
        let hash = "a".repeat(64);
        let relative = format!("snapshots/{hash}/change.diff");
        let path = directory.join(entrant).join(&relative);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        let load = || read_diff(&root, &directory, entrant, &hash, Some(&relative));
        assert!(load().is_err());
        fs::write(&path, "--- parent\n+++ child\n-old\n+new\n").unwrap();
        assert!(load().unwrap().contains("+new"));
        assert!(read_diff(&root, &directory, entrant, &hash, None).is_err());
        assert!(
            read_diff(&root, &directory, entrant, &hash, Some("../../private.diff")).is_err()
        );
        assert!(
            read_diff(
                &root,
                &directory,
                entrant,
                &hash,
                Some("visible/001-change.answer.txt")
            )
            .is_err()
        );
        assert!(read_diff(&root, &directory, entrant, &hash, Some(path.to_str().unwrap())).is_err());
        fs::write(&path, [0xff]).unwrap();
        assert!(load().unwrap_err().contains("UTF-8"));
        fs::File::create(&path)
            .unwrap()
            .set_len(DIFF_LIMIT + 1)
            .unwrap();
        assert!(load().unwrap_err().contains("512"));
        fs::remove_dir_all(root).unwrap();
    }
}
