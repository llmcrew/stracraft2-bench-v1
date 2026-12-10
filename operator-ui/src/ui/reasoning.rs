use crate::results::{
    CommanderRunInfo, is_commander_journal_name, list_commander_runs, verify_path_inside_run,
    verify_run_inside_runs_root,
};
use crate::theme::{
    self, BG_CARD, BG_CARD_ALT, BG_PANEL, BG_WINDOW, BORDER_SUBTLE, ERROR_FG, READY_FG,
    TEXT_MUTED, TEXT_PRIMARY, TEXT_SECONDARY, UNAVAIL_FG,
};
use eframe::egui::{self, Button, Frame, Margin, RichText, ScrollArea, Stroke};
use serde::Deserialize;
use serde_json::Value;
use std::collections::HashMap;
use std::fs::{self, File};
use std::io::{self, BufRead, BufReader, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

const DASH: &str = "—";
const POLL: Duration = Duration::from_secs(1);

#[derive(Default)]
pub(super) struct Viewer {
    run: PathBuf,
    logs: Vec<PathBuf>,
    source: Option<PathBuf>,
    journal: Journal,
    selected: Option<usize>,
    follow: bool,
    last_poll: Option<Instant>,
    error: Option<String>,
}

pub(super) enum PickerChoice {
    None,
    Selected(PathBuf),
    Close,
}

pub(super) fn choose_run(
    ui: &mut egui::Ui,
    runs: Result<&[CommanderRunInfo], &String>,
    preferred: Option<(&Path, &str)>,
) -> PickerChoice {
    let mut choice = PickerChoice::None;
    ui.horizontal(|ui| {
        ui.label(
            RichText::new("Журналы решений Commander")
                .strong()
                .color(TEXT_PRIMARY),
        );
        ui.label(
            RichText::new("Только запуски с commander-player-*.jsonl (новые сверху)")
                .size(12.0)
                .color(TEXT_MUTED),
        );
        ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
            if ui.button("Закрыть (Esc)").clicked() {
                choice = PickerChoice::Close;
            }
        });
    });
    ui.add_space(6.0);

    if let Some((run, kind)) = preferred {
        if ui
            .button(format!("{kind} · {}", run_name(run)))
            .clicked()
        {
            return PickerChoice::Selected(run.to_owned());
        }
    }

    match runs {
        Ok([]) if preferred.is_none() => {
            ui.label(
                RichText::new("В runs/ нет запусков Commander с файлами commander-player-*.jsonl.")
                    .color(TEXT_SECONDARY),
            );
        }
        Ok(runs) => {
            ScrollArea::vertical()
                .id_salt("commander_journal_picker_scroll")
                .min_scrolled_height(155.0)
                .max_height(220.0)
                .show(ui, |ui| {
                    for run in runs {
                        if preferred.is_some_and(|(path, _)| path == run.path) {
                            continue;
                        }
                        let label = match &run.summary_hint {
                            Some(hint) => format!("{}  ·  {hint}", run.name),
                            None => run.name.clone(),
                        };
                        if ui
                            .add(Button::new(RichText::new(label).monospace().size(12.0)))
                            .clicked()
                        {
                            choice = PickerChoice::Selected(run.path.clone());
                        }
                    }
                });
        }
        Err(error) => {
            ui.colored_label(ERROR_FG, error);
        }
    }
    choice
}

fn run_name(path: &Path) -> std::borrow::Cow<'_, str> {
    path.file_name().unwrap_or_default().to_string_lossy()
}

/// Lists only Commander runs that actually contain `commander-player-*.jsonl` journals, newest first.
pub(super) fn list_runs(root: &Path) -> Result<Vec<CommanderRunInfo>, String> {
    Ok(list_commander_runs(root)?
        .into_iter()
        .filter(|run| run.has_journal)
        .collect())
}

impl Viewer {
    pub(super) fn new(run: PathBuf) -> Self {
        Self {
            run,
            follow: true,
            ..Self::default()
        }
    }

    fn select_source(&mut self, source: Option<PathBuf>) {
        self.source = source;
        self.journal = Journal::default();
        self.selected = None;
    }

    fn refresh(&mut self, root: &Path) -> Result<(), String> {
        if fs::symlink_metadata(&self.run).is_err_and(|e| e.kind() == io::ErrorKind::NotFound) {
            return Ok(()); // A run can be selected before its worker creates the directory.
        }
        let run = verify_run_inside_runs_root(root, &self.run)?;
        self.logs.clear();
        find_logs(&run, &run, &mut self.logs).map_err(|e| format!("Поиск журналов: {e}"))?;
        self.logs.sort_unstable();
        if !self.source.as_ref().is_some_and(|p| self.logs.contains(p)) {
            self.select_source(self.logs.first().cloned());
        }
        if let Some(log) = &self.source {
            let log = verify_path_inside_run(&run, log)?;
            self.journal
                .read_new(&log)
                .map_err(|e| format!("Чтение журнала: {e}"))?;
        }
        Ok(())
    }

    pub(super) fn show(&mut self, ui: &mut egui::Ui, root: &Path) {
        if self.last_poll.is_none_or(|at| at.elapsed() >= POLL) {
            self.last_poll = Some(Instant::now());
            self.error = self.refresh(root).err();
        }
        ui.ctx().request_repaint_after(POLL);
        let mut follow_enabled = false;

        egui::Panel::top("journal_controls")
            .frame(
                Frame::new()
                    .fill(BG_PANEL)
                    .stroke(Stroke::new(1.0, BORDER_SUBTLE))
                    .inner_margin(Margin::same(12)),
            )
            .show(ui, |ui| {
                ui.horizontal_wrapped(|ui| {
                    ui.label(
                        RichText::new(format!("Запуск: {}", run_name(&self.run)))
                            .strong()
                            .monospace()
                            .color(TEXT_PRIMARY),
                    );
                    follow_enabled = ui
                        .checkbox(&mut self.follow, "Следить за последним раундом")
                        .changed()
                        && self.follow;
                });
                if self.logs.len() > 1 {
                    ui.horizontal_wrapped(|ui| {
                        ui.label("Журнал:");
                        let mut source = self.source.as_ref();
                        egui::ComboBox::from_id_salt("journal_source")
                            .selected_text(source.map_or(DASH.into(), |p| p.to_string_lossy()))
                            .show_ui(ui, |ui| {
                                for log in &self.logs {
                                    ui.selectable_value(
                                        &mut source,
                                        Some(log),
                                        log.to_string_lossy(),
                                    );
                                }
                            });
                        if source != self.source.as_ref() {
                            self.select_source(source.cloned());
                            self.error = self.refresh(root).err();
                        }
                    });
                }
                if let Some(end) = &self.journal.finalized {
                    ui.horizontal_wrapped(|ui| {
                        let (outcome, obg, ofg) =
                            theme::localize_outcome(end.outcome.as_deref().unwrap_or(DASH));
                        theme::status_badge(ui, outcome, obg, ofg);
                        let status = end
                            .status
                            .as_deref()
                            .map(theme::localize_status)
                            .unwrap_or(DASH);
                        ui.label(
                            RichText::new(format!(
                                "{status} · {}",
                                game_time(None, end.final_game_loop.or(end.game_loop))
                            ))
                            .monospace()
                            .size(12.5)
                            .color(TEXT_SECONDARY),
                        );
                        if let Some(reason) = &end.reason {
                            ui.label(RichText::new(reason).size(12.5).color(TEXT_SECONDARY));
                        }
                    });
                }
                if let Some(error) = &self.error {
                    ui.colored_label(ERROR_FG, error);
                }
                if self.journal.invalid_lines != 0 {
                    ui.colored_label(
                        UNAVAIL_FG,
                        format!("Неразобранных строк: {}", self.journal.invalid_lines),
                    );
                }
            });

        let rounds = &self.journal.rounds;
        let previous = self.selected;
        if self.follow || self.selected.is_none_or(|i| i >= rounds.len()) {
            self.selected = rounds.len().checked_sub(1);
        }
        egui::Panel::left("journal_rounds")
            .exact_size(248.0)
            .frame(
                Frame::new()
                    .fill(BG_PANEL)
                    .stroke(Stroke::new(1.0, BORDER_SUBTLE))
                    .inner_margin(Margin::same(12)),
            )
            .show(ui, |ui| {
                ui.label(
                    RichText::new(format!("Раунды · {}", rounds.len()))
                        .strong()
                        .monospace()
                        .color(TEXT_PRIMARY),
                );
                ui.separator();
                let row_height = 80.0;
                let mut scroll = ScrollArea::vertical()
                    .id_salt((&self.run, &self.source))
                    .auto_shrink([false; 2])
                    .stick_to_bottom(self.follow);
                if follow_enabled || (self.follow && previous != self.selected) {
                    let height =
                        rounds.len() as f32 * (row_height + ui.spacing().item_spacing.y);
                    scroll = scroll
                        .vertical_scroll_offset((height - ui.available_height()).max(0.0));
                }
                scroll.show_rows(ui, row_height, rounds.len(), |ui, visible| {
                    for i in visible {
                        let round = &rounds[i];
                        let response = ui.add_sized(
                            [ui.available_width(), row_height],
                            Button::selectable(self.selected == Some(i), round.list_text()).wrap(),
                        );
                        if response.on_hover_text(round.model()).clicked() {
                            self.selected = Some(i);
                            if i + 1 != rounds.len() {
                                self.follow = false;
                            }
                        }
                    }
                });
            });

        egui::CentralPanel::default()
            .frame(Frame::new().fill(BG_WINDOW).inner_margin(Margin::same(16)))
            .show(ui, |ui| {
                if let Some(i) = self.selected {
                    ScrollArea::vertical()
                        .auto_shrink([false; 2])
                        .id_salt(("round_detail", &self.run, &self.source, i))
                        .show(ui, |ui| {
                            self.journal.render_round(ui, i);
                        });
                } else {
                    ui.heading(if self.source.is_none() {
                        "Журнал решений пока не найден"
                    } else {
                        "Ожидание первого раунда"
                    });
                }
            });
    }
}

fn find_logs(run: &Path, dir: &Path, logs: &mut Vec<PathBuf>) -> io::Result<()> {
    for entry in fs::read_dir(dir)? {
        let entry = entry?;
        let kind = entry.file_type()?;
        let path = entry.path();
        if kind.is_dir() {
            // Do not follow junctions, including aliases into the same run (which can cycle).
            if verify_path_inside_run(run, &path).is_ok_and(|verified| verified == path) {
                find_logs(run, &path, logs)?;
            }
        } else if kind.is_file()
            && entry
                .file_name()
                .to_str()
                .is_some_and(is_commander_journal_name)
        {
            logs.push(
                path.strip_prefix(run)
                    .expect("walk starts inside run")
                    .to_owned(),
            );
        }
    }
    Ok(())
}

#[derive(Default)]
struct Journal {
    offset: u64,
    invalid_lines: usize,
    rounds: Vec<Round>,
    execution: HashMap<String, Execution>,
    finalized: Option<MatchEnd>,
}

#[derive(Deserialize)]
#[serde(tag = "event")]
enum Event {
    #[serde(rename = "decision_recorded")]
    Decision(Box<Round>),
    #[serde(rename = "order_status")]
    OrderStatus {
        order_id: String,
        #[serde(flatten)]
        state: OrderStatus,
    },
    #[serde(rename = "action_dispatched")]
    ActionDispatched { commands: Vec<Sc2Command> },
    #[serde(rename = "match_finalized")]
    Finalized(MatchEnd),
    #[serde(other)]
    Other,
}

#[derive(Deserialize)]
struct Round {
    round_index: u64,
    game_loop: Option<u64>,
    policy: Option<Policy>,
    state_before: Option<State>,
    round_status: Option<String>,
    round_error: Option<String>,
    #[serde(default)]
    orders: Vec<Value>,
    #[serde(default)]
    admissions: Vec<Admission>,
    rationale: Option<String>,
    raw_payload: Option<String>,
    #[serde(default)]
    metrics: Metrics,
}

#[derive(Deserialize)]
struct Policy {
    model: Option<String>,
}

#[derive(Deserialize)]
struct State {
    game_time_seconds: Option<f64>,
    economy: Option<Economy>,
}

#[derive(Deserialize)]
struct Economy {
    minerals: Option<u64>,
    vespene: Option<u64>,
    food_used: Option<u64>,
    food_cap: Option<u64>,
    food_army: Option<u64>,
}

#[derive(Deserialize, Default)]
struct Metrics {
    latency_ms: Option<f64>,
    prompt_tokens: Option<u64>,
    completion_tokens: Option<u64>,
    total_tokens: Option<u64>,
    cost_usd: Option<f64>,
}

#[derive(Deserialize)]
struct Admission {
    order_id: String,
    status: String,
    reason: Option<String>,
}

#[derive(Default)]
struct Execution {
    state: Option<OrderStatus>,
    sc2_result: Option<String>,
}

#[derive(Deserialize)]
struct OrderStatus {
    status: String,
    reason: Option<String>,
    game_loop: Option<u64>,
}

#[derive(Deserialize)]
struct Sc2Command {
    order_id: Option<String>,
    result: String,
}

#[derive(Deserialize)]
struct MatchEnd {
    outcome: Option<String>,
    status: Option<String>,
    reason: Option<String>,
    game_loop: Option<u64>,
    final_game_loop: Option<u64>,
}

impl Journal {
    fn read_new(&mut self, path: &Path) -> io::Result<()> {
        let mut file = File::open(path)?;
        let len = file.metadata()?.len();
        if len < self.offset {
            *self = Self::default();
        }
        if len == self.offset {
            return Ok(());
        }
        file.seek(SeekFrom::Start(self.offset))?;
        let mut reader = BufReader::new(file);
        let mut line = Vec::new();
        loop {
            line.clear();
            let bytes = reader.read_until(b'\n', &mut line)?;
            // Leave the cursor at the start of an unfinished record so it is retried on append.
            if line.last() != Some(&b'\n') {
                break;
            }
            self.offset += bytes as u64;
            if line.iter().all(u8::is_ascii_whitespace) {
                continue;
            }
            match serde_json::from_slice(&line) {
                Ok(Event::Decision(round)) => self.rounds.push(*round),
                Ok(Event::OrderStatus { order_id, state }) => {
                    self.execution.entry(order_id).or_default().state = Some(state);
                }
                Ok(Event::ActionDispatched { commands }) => {
                    for command in commands {
                        if let Some(id) = command.order_id {
                            self.execution.entry(id).or_default().sc2_result = Some(command.result);
                        }
                    }
                }
                Ok(Event::Finalized(end)) => self.finalized = Some(end),
                Ok(_) => {}
                Err(_) => self.invalid_lines += 1,
            }
        }
        Ok(())
    }

    fn render_round(&self, ui: &mut egui::Ui, index: usize) {
        let round = &self.rounds[index];
        ui.horizontal_wrapped(|ui| {
            ui.label(
                RichText::new(format!("Раунд {} · {}", round.round_index, round.time()))
                    .size(18.0)
                    .strong()
                    .monospace()
                    .color(TEXT_PRIMARY),
            );
            theme::mono_badge(ui, round.model(), BG_CARD, TEXT_SECONDARY);
        });
        if let Some(error) = &round.round_error {
            ui.colored_label(ERROR_FG, error);
        }
        ui.add_space(6.0);
        ui.separator();
        ui.add_space(6.0);

        ui.label(
            RichText::new("Состояние перед решением")
                .strong()
                .color(TEXT_PRIMARY),
        );
        if let Some(econ) = round.state_before.as_ref().and_then(|s| s.economy.as_ref()) {
            ui.horizontal_wrapped(|ui| {
                theme::mono_badge(
                    ui,
                    &format!("Минералы: {}", number(econ.minerals)),
                    BG_CARD_ALT,
                    TEXT_PRIMARY,
                );
                theme::mono_badge(
                    ui,
                    &format!("Газ: {}", number(econ.vespene)),
                    BG_CARD_ALT,
                    TEXT_PRIMARY,
                );
                theme::mono_badge(
                    ui,
                    &format!(
                        "Саплай: {}/{}",
                        number(econ.food_used),
                        number(econ.food_cap)
                    ),
                    BG_CARD_ALT,
                    TEXT_PRIMARY,
                );
                theme::mono_badge(
                    ui,
                    &format!("Армия: {}", number(econ.food_army)),
                    BG_CARD_ALT,
                    TEXT_PRIMARY,
                );
            });
        } else {
            ui.label(DASH);
        }

        ui.add_space(8.0);
        ui.label(
            RichText::new("Публичное обоснование решения")
                .strong()
                .color(TEXT_PRIMARY),
        );
        ui.label(round.rationale.as_deref().unwrap_or(DASH));
        ui.label(
            RichText::new("Скрытые рассуждения провайдера в интерфейсе не отображаются.")
                .size(11.5)
                .color(TEXT_MUTED),
        );

        if let Some(payload) = &round.raw_payload {
            ui.add_space(4.0);
            ui.collapsing("Сырой ответ модели (JSON)", |ui| {
                ui.label(RichText::new(payload).monospace().size(12.0));
            });
        }

        ui.add_space(8.0);
        ui.separator();
        ui.add_space(6.0);
        ui.label(
            RichText::new(format!("Приказы · {}", round.orders.len()))
                .strong()
                .color(TEXT_PRIMARY),
        );
        if round.orders.is_empty() {
            ui.label(DASH);
            return;
        }
        let width = (ui.available_width() - 2.0 * ui.spacing().item_spacing.x) / 3.0;
        egui::Grid::new("journal_orders")
            .striped(true)
            .min_col_width(width)
            .max_col_width(width)
            .show(ui, |ui| {
                ui.strong("Тип / цель");
                ui.strong("Допуск");
                ui.strong("Исполнение");
                ui.end_row();
                for order in &round.orders {
                    let id = order["order_id"].as_str();
                    ui.vertical(|ui| {
                        ui.label(order["type"].as_str().unwrap_or(DASH));
                        ui.label(RichText::new(order_target(order)).color(TEXT_SECONDARY));
                    })
                    .response
                    .on_hover_text(id.unwrap_or(DASH));
                    let admission = round
                        .admissions
                        .iter()
                        .find(|adm| Some(adm.order_id.as_str()) == id);
                    status_cell(
                        ui,
                        admission.map(|adm| (adm.status.as_str(), adm.reason.as_deref())),
                    );
                    execution_cell(ui, id.and_then(|id| self.execution.get(id)));
                    ui.end_row();
                }
            });
    }
}

impl Round {
    fn model(&self) -> &str {
        self.policy
            .as_ref()
            .and_then(|p| p.model.as_deref())
            .unwrap_or(DASH)
    }

    fn time(&self) -> String {
        game_time(
            self.state_before.as_ref().and_then(|s| s.game_time_seconds),
            self.game_loop,
        )
    }

    fn list_text(&self) -> RichText {
        let status = self.round_status.as_deref().unwrap_or(DASH);
        let rejected = self
            .admissions
            .iter()
            .filter(|adm| adm.status == "rejected")
            .count();
        let rejection = if rejected > 0 {
            format!(" · отказов: {rejected}")
        } else {
            String::new()
        };
        let latency = self
            .metrics
            .latency_ms
            .map_or(DASH.into(), |ms| format!("{ms:.0} мс"));
        let tokens = self.metrics.total_tokens.map_or_else(
            || {
                if self.metrics.prompt_tokens.is_some() || self.metrics.completion_tokens.is_some()
                {
                    format!(
                        "{}/{} ток.",
                        number(self.metrics.prompt_tokens),
                        number(self.metrics.completion_tokens)
                    )
                } else {
                    format!("{DASH} ток.")
                }
            },
            |n| format!("{n} ток."),
        );
        let cost = self
            .metrics
            .cost_usd
            .map_or(format!("{DASH} USD"), |usd| format!("{usd} USD"));
        let text = RichText::new(format!(
            "{} · Раунд {} · {status}{rejection}\n{}\n{latency} · {tokens}\n{cost}",
            self.time(),
            self.round_index,
            self.model()
        ))
        .monospace()
        .size(11.5);
        if self.round_error.is_some() || !matches!(status, "ok" | DASH) {
            text.color(ERROR_FG)
        } else if rejected > 0 {
            text.color(UNAVAIL_FG)
        } else {
            text
        }
    }
}

fn status_cell(ui: &mut egui::Ui, state: Option<(&str, Option<&str>)>) {
    let (status, reason) = state.unwrap_or((DASH, None));
    ui.vertical(|ui| {
        if matches!(status, "failed" | "rejected") {
            ui.colored_label(ERROR_FG, status);
        } else {
            ui.label(status);
        }
        if let Some(reason) = reason {
            ui.label(RichText::new(reason).color(TEXT_SECONDARY));
        }
    });
}

fn execution_cell(ui: &mut egui::Ui, execution: Option<&Execution>) {
    ui.vertical(|ui| {
        let Some(execution) = execution else {
            ui.label(DASH);
            return;
        };
        if let Some(state) = &execution.state {
            ui.horizontal_wrapped(|ui| {
                match state.status.as_str() {
                    "completed" => {
                        ui.label(RichText::new("completed").strong().color(READY_FG));
                    }
                    "failed" => {
                        ui.label(RichText::new("failed").strong().color(ERROR_FG));
                    }
                    "rejected" => {
                        ui.colored_label(ERROR_FG, &state.status);
                    }
                    _ => {
                        ui.label(&state.status);
                    }
                }
                if state.game_loop.is_some() {
                    ui.label(
                        RichText::new(game_time(None, state.game_loop))
                            .monospace()
                            .color(TEXT_SECONDARY),
                    );
                }
            });
            if let Some(reason) = &state.reason {
                ui.colored_label(TEXT_SECONDARY, reason);
            }
        }
        if let Some(result) = &execution.sc2_result {
            let color = if result == "Success" {
                READY_FG
            } else {
                ERROR_FG
            };
            ui.colored_label(color, format!("SC2: {result}"));
        }
    });
}

fn order_target(order: &Value) -> String {
    let mut target = String::new();
    for key in [
        "item",
        "count",
        "unit_type",
        "ability",
        "group",
        "from_group",
        "mode",
        "target",
        "target_tag",
        "target_scvs",
        "gas_workers",
    ] {
        let value = &order[key];
        if value.is_null() {
            continue;
        }
        if !target.is_empty() {
            target.push_str(" · ");
        }
        match key {
            "count" => target.push('×'),
            "target_tag" => target.push('#'),
            "target_scvs" => target.push_str("SCV: "),
            "gas_workers" => target.push_str("газ: "),
            "from_group" => target.push_str("из "),
            _ => {}
        }
        if let Some(text) = value.as_str() {
            target.push_str(text);
        } else {
            use std::fmt::Write;
            let _ = write!(target, "{value}");
        }
    }
    if target.is_empty() {
        DASH.into()
    } else {
        target
    }
}

fn number(n: Option<u64>) -> String {
    n.map_or_else(|| DASH.into(), |n| n.to_string())
}

fn game_time(seconds: Option<f64>, game_loop: Option<u64>) -> String {
    seconds
        .or_else(|| game_loop.map(|n| n as f64 / 22.4))
        .map_or_else(
            || DASH.into(),
            |seconds| {
                let t = seconds as u64;
                format!("{:02}:{:02}", t / 60, t % 60)
            },
        )
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;

    #[test]
    fn journals_stream_appended_records_and_ignore_hidden_provider_reasoning() {
        let root = std::env::temp_dir().join(format!("sc2-journal-{}", uuid::Uuid::new_v4()));
        let run = root.join("runs/commander-smoke");
        let nested = run.join("match-1");
        fs::create_dir_all(&nested).unwrap();

        // Unrelated folders that must be excluded by list_runs:
        let probe = root.join("runs/replay-names-probe-1");
        fs::create_dir_all(&probe).unwrap();
        fs::write(probe.join("result.json"), r#"{"status":"completed"}"#).unwrap();
        let dev = root.join("runs/developer-repeat-1");
        fs::create_dir_all(&dev).unwrap();
        fs::write(dev.join("league-lock.json"), "{}").unwrap();

        let log = nested.join("commander-player-2.jsonl");
        let initial = concat!(
            r#"{"event":"decision_recorded","round_index":1,"game_loop":184,"policy":{"model":"scripted_terran_v1"},"round_status":"ok","rationale":"Build a depot.","provider_reasoning":{"source":"reasoning_content","text":"HIDDEN SECRET THOUGHTS","truncated":false},"raw_payload":"{}","orders":[{"order_id":"depot","type":"build","item":"supply_depot"}],"admissions":[{"order_id":"depot","status":"accepted"}]}"#,
            "\n",
            r#"{"event":"decision_recorded","round_index":2,"game_loop":336,"comment":"Legacy rationale"}"#,
            "\n",
            r#"{"event":"action_dispatched","commands":[{"order_id":"depot","result":"Success"}]}"#,
            "\n",
            r#"{"event":"order_status","order_id":"depot","status":"failed","reason":"time"#,
        );
        fs::write(&log, initial).unwrap();
        fs::write(nested.join("commander-dataset-player-2.jsonl"), initial).unwrap();

        // list_runs returns ONLY the run containing commander-player-*.jsonl
        let found = list_runs(&root).unwrap();
        assert_eq!(found.len(), 1);
        assert_eq!(found[0].name, "commander-smoke");

        let mut viewer = Viewer::new(run);
        viewer.refresh(&root).unwrap();
        assert_eq!(viewer.journal.invalid_lines, 0);
        assert_eq!(viewer.journal.rounds.len(), 2);
        let round = &viewer.journal.rounds[0];
        assert_eq!(round.model(), "scripted_terran_v1");
        assert_eq!(round.time(), "00:08");
        assert_eq!(round.rationale.as_deref(), Some("Build a depot."));
        assert_eq!(round.raw_payload.as_deref(), Some("{}"));
        assert!(
            viewer.journal.rounds[1].rationale.is_none(),
            "legacy comment is not rationale"
        );
        assert_eq!(viewer.journal.rounds[1].time(), "00:15");
        assert_eq!(
            viewer.journal.execution["depot"].sc2_result.as_deref(),
            Some("Success")
        );
        assert!(viewer.journal.execution["depot"].state.is_none());

        // Complete the trailing partial JSONL record and append match_finalized.
        fs::OpenOptions::new()
            .append(true)
            .open(&log)
            .unwrap()
            .write_all(
                b"out\"}\n{\"event\":\"match_finalized\",\"outcome\":\"draw\",\"status\":\"completed\",\"final_game_loop\":1344}\n",
            )
            .unwrap();
        viewer.refresh(&root).unwrap();
        assert_eq!(
            viewer.journal.rounds.len(),
            2,
            "old records were not replayed"
        );
        let outcome = viewer.journal.execution["depot"].state.as_ref().unwrap();
        assert_eq!(outcome.status, "failed");
        assert_eq!(outcome.reason.as_deref(), Some("timeout"));
        assert_eq!(
            viewer.journal.finalized.as_ref().unwrap().outcome.as_deref(),
            Some("draw")
        );

        fs::remove_dir_all(root).unwrap();
    }
}
