mod reasoning;

use crate::cli::{
    WorkerEvent, allocate_unique_run_dir, format_command_display, launch_args, open_run_folder,
    reveal_replay_in_explorer, spawn_catalog_fetch, spawn_run,
};
use crate::models::{
    BlizzardMatrix, EnvStatus, LaunchAction, Opponent, OpponentKind, ParticipantStatus, RunMode,
    RunReport, commander_llm_block_reason, commander_requires_confirmation,
};
use crate::results::{
    CommanderRunInfo, display_replay_path, has_commander_journal, inspect_run_directory,
    list_commander_runs,
};
use crate::theme::{
    self, BG_CARD, BG_CARD_ALT, BG_CODE, BG_PANEL, BG_SELECTED, BG_WINDOW, BORDER_ACCENT,
    BORDER_SUBTLE, ERROR_BG, ERROR_FG, HUMAN_BTN, INFO_BG, INFO_FG, LLM_BG, LLM_BTN, LLM_FG,
    PRIMARY_BTN, READY_BG, READY_FG, TEXT_MUTED, TEXT_PRIMARY, TEXT_SECONDARY, UNAVAIL_BG,
    UNAVAIL_FG,
};
use eframe::egui::{
    self, Align, Color32, CornerRadius, FontId, Frame, Id, Key, Layout, Margin, RichText,
    ScrollArea, Sense, Stroke, Vec2,
};
use std::path::PathBuf;
use std::sync::mpsc::{self, Receiver, Sender};
use std::time::Instant;

const MAX_LOG_LINES: usize = 400;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum GroupFilter {
    All,
    Blizzard,
    OpenSource,
    Checkpoint,
}

impl GroupFilter {
    fn label_ru(self) -> &'static str {
        match self {
            Self::All => "Все",
            Self::Blizzard => "Blizzard",
            Self::OpenSource => "Open-source",
            Self::Checkpoint => "Веса LLM",
        }
    }
}

#[derive(Debug)]
enum CatalogState {
    Loading,
    Loaded {
        opponents: Vec<Opponent>,
        participant: Option<ParticipantStatus>,
    },
    Error {
        command_display: String,
        message: String,
    },
}

#[derive(Debug)]
struct ActiveRun {
    run_id: u64,
    action: LaunchAction,
    mode: RunMode,
    run_dir: PathBuf,
    rel_run_display: String,
    command_display: String,
    started_at: Instant,
}

#[derive(Debug)]
struct FinishedRun {
    action: LaunchAction,
    mode: RunMode,
    run_dir: PathBuf,
    rel_run_display: String,
    command_display: String,
    exit_code: Option<i32>,
    error: Option<String>,
    duration_secs: f32,
    report: RunReport,
}

#[derive(Debug, Clone)]
struct ArmedCommanderLaunch {
    action: LaunchAction,
    mode: RunMode,
    is_checkpoint: bool,
}

#[derive(Debug, Clone)]
struct ViewedPastRun {
    info: CommanderRunInfo,
    rel_display: String,
    report: RunReport,
}

#[derive(Debug, Clone)]
struct LogLine {
    is_stderr: bool,
    text: String,
}

pub struct OperatorApp {
    project_root: PathBuf,
    tx: Sender<WorkerEvent>,
    rx: Receiver<WorkerEvent>,

    catalog: CatalogState,
    env_status: EnvStatus,
    mode: RunMode,
    group_filter: GroupFilter,
    search_query: String,
    focus_search_requested: bool,
    scroll_selection_requested: bool,

    selected_opponent_id: Option<String>,
    armed_launch: Option<ArmedCommanderLaunch>,

    next_run_id: u64,
    active_run: Option<ActiveRun>,
    last_run: Option<FinishedRun>,
    past_runs: Result<Vec<CommanderRunInfo>, String>,
    past_runs_picker_open: bool,
    viewed_past_run: Option<ViewedPastRun>,
    cli_log: Vec<LogLine>,
    journal: Option<reasoning::Viewer>,
    journal_runs: Option<Result<Vec<CommanderRunInfo>, String>>,

    status_notice: String,
    notice_is_error: bool,
    initial_catalog_requested: bool,
}

impl OperatorApp {
    pub fn new(project_root: PathBuf) -> Self {
        let (tx, rx) = mpsc::channel();
        let env_status = EnvStatus::read_from_env();
        let past_runs = list_commander_runs(&project_root);
        Self {
            project_root,
            tx,
            rx,
            catalog: CatalogState::Loading,
            env_status,
            mode: RunMode::Baseline,
            group_filter: GroupFilter::All,
            search_query: String::new(),
            focus_search_requested: false,
            scroll_selection_requested: false,
            selected_opponent_id: None,
            armed_launch: None,
            next_run_id: 1,
            active_run: None,
            last_run: None,
            past_runs,
            past_runs_picker_open: false,
            viewed_past_run: None,
            cli_log: Vec::new(),
            journal: None,
            journal_runs: None,
            status_notice: "Загрузка живого каталога соперников…".to_string(),
            notice_is_error: false,
            initial_catalog_requested: false,
        }
    }

    fn refresh_past_runs(&mut self) {
        self.past_runs = list_commander_runs(&self.project_root);
        if let Some(viewed) = &self.viewed_past_run {
            let path = viewed.info.path.clone();
            if path.is_dir() {
                self.select_past_run(&path);
            } else {
                self.viewed_past_run = None;
            }
        }
    }

    fn select_past_run(&mut self, run_path: &std::path::Path) {
        let info = self
            .past_runs
            .as_ref()
            .ok()
            .and_then(|list| list.iter().find(|r| r.path == run_path))
            .cloned()
            .unwrap_or_else(|| CommanderRunInfo {
                path: run_path.to_path_buf(),
                name: run_path
                    .file_name()
                    .unwrap_or_default()
                    .to_string_lossy()
                    .into_owned(),
                has_journal: has_commander_journal(run_path),
                summary_hint: None,
            });
        let report = inspect_run_directory(&self.project_root, &info.path, &[], None, None);
        let rel_display = format!("runs/{}", info.name);
        self.viewed_past_run = Some(ViewedPastRun {
            info,
            rel_display,
            report,
        });
    }

    fn disarm(&mut self) {
        self.armed_launch = None;
    }

    fn participant_status(&self) -> Option<&ParticipantStatus> {
        match &self.catalog {
            CatalogState::Loaded { participant, .. } => participant.as_ref(),
            _ => None,
        }
    }

    fn llm_block_reason(&self) -> Option<String> {
        commander_llm_block_reason(self.mode, &self.env_status, self.participant_status())
    }

    fn request_catalog_refresh(&mut self, ctx: &egui::Context) {
        if self.active_run.is_some()
            || (self.initial_catalog_requested && matches!(self.catalog, CatalogState::Loading))
        {
            return;
        }
        self.disarm();
        self.env_status = EnvStatus::read_from_env();
        self.refresh_past_runs();
        self.catalog = CatalogState::Loading;
        self.status_notice = "Запрос живого каталога из Python…".to_string();
        self.notice_is_error = false;
        spawn_catalog_fetch(self.project_root.clone(), self.tx.clone(), ctx.clone());
    }

    fn drain_events(&mut self) {
        while let Ok(ev) = self.rx.try_recv() {
            match ev {
                WorkerEvent::CatalogLoaded {
                    command_display,
                    result,
                } => match result {
                    Ok(resp) => {
                        let total = resp.opponents.len();
                        let (ai_total, ready_ai) = Self::non_human_counts(&resp.opponents);

                        // Preserve selection if still in catalog; otherwise select first ready non-human, else first non-human.
                        let still_exists = self.selected_opponent_id.as_ref().is_some_and(|id| {
                            resp.opponents
                                .iter()
                                .any(|o| !o.parsed_kind().is_human() && &o.id == id)
                        });
                        if !still_exists {
                            self.selected_opponent_id = resp
                                .opponents
                                .iter()
                                .find(|o| !o.parsed_kind().is_human() && o.ready)
                                .or_else(|| {
                                    resp.opponents.iter().find(|o| !o.parsed_kind().is_human())
                                })
                                .map(|o| o.id.clone());
                        }

                        self.catalog = CatalogState::Loaded {
                            opponents: resp.opponents,
                            participant: resp.participant,
                        };
                        self.status_notice = format!(
                            "Каталог загружен: {total} записей · к серии готовы {ready_ai} из {ai_total}."
                        );
                        self.notice_is_error = false;
                    }
                    Err(message) => {
                        self.catalog = CatalogState::Error {
                            command_display,
                            message,
                        };
                        self.selected_opponent_id = None;
                        self.status_notice =
                            "Не удалось получить каталог из arena.season catalog.".to_string();
                        self.notice_is_error = true;
                    }
                },
                WorkerEvent::RunOutputLine {
                    run_id,
                    is_stderr,
                    line,
                } => {
                    if self.active_run.as_ref().is_some_and(|r| r.run_id == run_id) {
                        self.cli_log.push(LogLine {
                            is_stderr,
                            text: line,
                        });
                        if self.cli_log.len() > MAX_LOG_LINES {
                            let excess = self.cli_log.len() - MAX_LOG_LINES;
                            self.cli_log.drain(0..excess);
                        }
                    }
                }
                WorkerEvent::RunFinished {
                    run_id,
                    exit_code,
                    error,
                    report,
                } => {
                    if let Some(active) = self.active_run.take() {
                        if active.run_id == run_id {
                            let duration_secs = active.started_at.elapsed().as_secs_f32();
                            let ok = exit_code == Some(0) && error.is_none();
                            self.status_notice = if ok {
                                format!(
                                    "Завершено: {} ({:.1} с)",
                                    active.action.title_ru(),
                                    duration_secs
                                )
                            } else {
                                format!(
                                    "Завершено с ошибкой: {}",
                                    error.as_deref().unwrap_or("ошибка CLI")
                                )
                            };
                            self.notice_is_error = !ok;
                            self.viewed_past_run = None;
                            self.last_run = Some(FinishedRun {
                                action: active.action,
                                mode: active.mode,
                                run_dir: active.run_dir,
                                rel_run_display: active.rel_run_display,
                                command_display: active.command_display,
                                exit_code,
                                error,
                                duration_secs,
                                report,
                            });
                            self.refresh_past_runs();
                        } else {
                            self.active_run = Some(active);
                        }
                    }
                }
            }
        }
    }

    fn arm_or_launch(
        &mut self,
        action: LaunchAction,
        opponent_kind: Option<&OpponentKind>,
        ctx: &egui::Context,
    ) {
        if self.active_run.is_some() {
            self.status_notice =
                "Запуск уже выполняется — повторный запуск заблокирован.".to_string();
            self.notice_is_error = true;
            return;
        }
        self.env_status = EnvStatus::read_from_env();
        if let Some(reason) = self.llm_block_reason() {
            self.status_notice = format!("Режим LLM заблокирован: {reason}");
            self.notice_is_error = true;
            return;
        }
        if commander_requires_confirmation(&action, self.mode, opponent_kind) {
            self.armed_launch = Some(ArmedCommanderLaunch {
                action,
                mode: self.mode,
                is_checkpoint: matches!(opponent_kind, Some(OpponentKind::Checkpoint)),
            });
            self.notice_is_error = false;
            return;
        }
        self.execute_launch(action, ctx);
    }

    fn execute_launch(&mut self, action: LaunchAction, ctx: &egui::Context) {
        if self.active_run.is_some() {
            return;
        }
        self.env_status = EnvStatus::read_from_env();
        if let Some(reason) = self.llm_block_reason() {
            self.status_notice = format!("Режим LLM заблокирован: {reason}");
            self.notice_is_error = true;
            return;
        }
        self.disarm();

        let (abs_run_dir, rel_run_arg) = match allocate_unique_run_dir(&self.project_root, &action) {
            Ok(pair) => pair,
            Err(err) => {
                self.status_notice = err;
                self.notice_is_error = true;
                return;
            }
        };

        let run_id = self.next_run_id;
        self.next_run_id += 1;

        let args = launch_args(&action, self.mode, &rel_run_arg);
        let command_display = format_command_display(&args);
        let rel_run_display = rel_run_arg.to_string_lossy().replace('\\', "/");

        self.cli_log.clear();
        self.status_notice = format!("Запущено: {} -> {}", action.title_ru(), rel_run_display);
        self.notice_is_error = false;

        self.active_run = Some(ActiveRun {
            run_id,
            action: action.clone(),
            mode: self.mode,
            run_dir: abs_run_dir.clone(),
            rel_run_display,
            command_display,
            started_at: Instant::now(),
        });

        spawn_run(
            run_id,
            self.project_root.clone(),
            action,
            self.mode,
            abs_run_dir,
            rel_run_arg,
            self.tx.clone(),
            ctx.clone(),
        );
    }

    fn opponents_slice(&self) -> &[Opponent] {
        match &self.catalog {
            CatalogState::Loaded { opponents, .. } => opponents,
            _ => &[],
        }
    }

    fn selected_opponent(&self) -> Option<&Opponent> {
        let id = self.selected_opponent_id.as_deref()?;
        self.opponents_slice().iter().find(|o| o.id == id && self.matches_filter(o))
    }

    fn human_opponent(&self) -> Option<&Opponent> {
        self.opponents_slice()
            .iter()
            .find(|o| o.parsed_kind().is_human())
    }

    fn non_human_counts(opponents: &[Opponent]) -> (usize, usize) {
        opponents.iter().filter(|o| !o.parsed_kind().is_human()).fold(
            (0, 0),
            |(total, ready), opponent| (total + 1, ready + usize::from(opponent.ready)),
        )
    }

    fn matches_filter(&self, opp: &Opponent) -> bool {
        let kind = opp.parsed_kind();
        if kind.is_human() {
            return false;
        }
        let group_ok = match self.group_filter {
            GroupFilter::All => true,
            GroupFilter::Blizzard => kind == OpponentKind::Blizzard,
            GroupFilter::OpenSource => kind == OpponentKind::OpenSource,
            GroupFilter::Checkpoint => kind == OpponentKind::Checkpoint,
        };
        if !group_ok {
            return false;
        }
        let q = self.search_query.trim().to_lowercase();
        if q.is_empty() {
            return true;
        }
        opp.label.to_lowercase().contains(&q)
            || opp.id.to_lowercase().contains(&q)
            || opp
                .clean_reason()
                .is_some_and(|r| r.to_lowercase().contains(&q))
    }

    fn visible_non_human_indices(&self) -> (Vec<usize>, Vec<usize>, Vec<usize>, Vec<usize>) {
        let opponents = self.opponents_slice();
        let mut blizzard = Vec::new();
        let mut opensource = Vec::new();
        let mut checkpoint = Vec::new();
        let mut other = Vec::new();

        for (idx, opp) in opponents.iter().enumerate() {
            if !self.matches_filter(opp) {
                continue;
            }
            match opp.parsed_kind() {
                OpponentKind::Blizzard => blizzard.push(idx),
                OpponentKind::OpenSource => opensource.push(idx),
                OpponentKind::Checkpoint => checkpoint.push(idx),
                OpponentKind::Human => {}
                OpponentKind::Other(_) => other.push(idx),
            }
        }
        (blizzard, opensource, checkpoint, other)
    }

    fn handle_keyboard(&mut self, ctx: &egui::Context) {
        // Global shortcuts that work regardless of text focus.
        let (f5, ctrl_f, esc) = ctx.input(|i| {
            (
                i.key_pressed(Key::F5),
                i.modifiers.command && i.key_pressed(Key::F),
                i.key_pressed(Key::Escape),
            )
        });

        if esc {
            if self.armed_launch.is_some() {
                self.disarm();
                return;
            }
            if self.journal_runs.is_some() {
                self.journal_runs = None;
                return;
            }
            if self.past_runs_picker_open {
                self.past_runs_picker_open = false;
                return;
            }
            if !self.search_query.is_empty() {
                self.search_query.clear();
                return;
            }
        }

        if ctrl_f {
            self.focus_search_requested = true;
            return;
        }

        if f5 {
            self.request_catalog_refresh(ctx);
            return;
        }

        // Focused controls own navigation keys; no global key can start a match.
        if ctx.egui_wants_keyboard_input() {
            return;
        }

        let (up, down, left, right) = ctx.input(|i| {
            (
                i.key_pressed(Key::ArrowUp),
                i.key_pressed(Key::ArrowDown),
                i.key_pressed(Key::ArrowLeft),
                i.key_pressed(Key::ArrowRight),
            )
        });

        if !(up || down || left || right) {
            return;
        }

        let opponents = self.opponents_slice();
        if opponents.is_empty() {
            return;
        }

        let (blizzard, opensource, checkpoint, other) = self.visible_non_human_indices();
        let matrix = BlizzardMatrix::from_opponents(opponents, &blizzard);

        // Try 2D matrix movement if current selection is inside the Blizzard matrix.
        if let Some(sel_id) = self.selected_opponent_id.as_deref() {
            if let Some((cur_r, cur_c)) = find_in_matrix(&matrix, opponents, sel_id) {
                if left || right {
                    let cols = matrix.races.len();
                    if cols > 0 {
                        let step: isize = if right { 1 } else { -1 };
                        let mut c = cur_c as isize + step;
                        while c >= 0 && (c as usize) < cols {
                            if let Some(idx) = matrix.cells[cur_r][c as usize] {
                                self.selected_opponent_id = Some(opponents[idx].id.clone());
                                self.scroll_selection_requested = true;
                                self.disarm();
                                return;
                            }
                            c += step;
                        }
                    }
                    return;
                }
                if up || down {
                    let rows = matrix.difficulties.len();
                    let step: isize = if down { 1 } else { -1 };
                    let mut r = cur_r as isize + step;
                    while r >= 0 && (r as usize) < rows {
                        if let Some(idx) = matrix.cells[r as usize][cur_c] {
                            self.selected_opponent_id = Some(opponents[idx].id.clone());
                            self.scroll_selection_requested = true;
                            self.disarm();
                            return;
                        }
                        if let Some(idx) = matrix.cells[r as usize].iter().flatten().next().copied()
                        {
                            self.selected_opponent_id = Some(opponents[idx].id.clone());
                            self.scroll_selection_requested = true;
                            self.disarm();
                            return;
                        }
                        r += step;
                    }
                    // Moving down past the last matrix row flows into the remaining lists.
                    if down {
                        let next_after_matrix = matrix
                            .overflow
                            .first()
                            .or_else(|| opensource.first())
                            .or_else(|| checkpoint.first())
                            .or_else(|| other.first())
                            .copied();
                        if let Some(idx) = next_after_matrix {
                            self.selected_opponent_id = Some(opponents[idx].id.clone());
                            self.scroll_selection_requested = true;
                            self.disarm();
                        }
                    }
                    return;
                }
            }
        }

        // Linear navigation across all visible non-human opponents.
        let mut flat: Vec<usize> = Vec::new();
        for row in &matrix.cells {
            for cell in row.iter().flatten() {
                flat.push(*cell);
            }
        }
        flat.extend_from_slice(&matrix.overflow);
        flat.extend_from_slice(&opensource);
        flat.extend_from_slice(&checkpoint);
        flat.extend_from_slice(&other);

        if flat.is_empty() {
            return;
        }

        let current_pos = self
            .selected_opponent_id
            .as_deref()
            .and_then(|id| flat.iter().position(|&idx| opponents[idx].id == id));

        let next_pos = match current_pos {
            Some(pos) => {
                if down || right {
                    (pos + 1).min(flat.len() - 1)
                } else {
                    pos.saturating_sub(1)
                }
            }
            None => 0,
        };
        self.selected_opponent_id = Some(opponents[flat[next_pos]].id.clone());
        self.scroll_selection_requested = true;
        self.disarm();
    }

    fn render_top_bar(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let is_running = self.active_run.is_some();
        let is_loading_catalog = matches!(self.catalog, CatalogState::Loading);

        Frame::new()
            .fill(BG_PANEL)
            .inner_margin(Margin::symmetric(14, 10))
            .show(ui, |ui| {
                ui.horizontal(|ui| {
                    ui.vertical(|ui| {
                        ui.horizontal(|ui| {
                            ui.label(
                                RichText::new("SC2 Commander (Legacy)")
                                    .font(FontId::proportional(19.0))
                                    .strong()
                                    .color(TEXT_PRIMARY),
                            );
                            status_badge(ui, "Архивный режим", UNAVAIL_BG, UNAVAIL_FG);
                        });
                        ui.label(
                            RichText::new(
                                "Отдельный legacy-вход (--commander) · совместимость с arena.season и старыми прогонами",
                            )
                            .size(12.0)
                            .color(TEXT_SECONDARY),
                        );
                    });

                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        let refresh_btn = ui.add_enabled(
                            !is_running && !is_loading_catalog,
                            egui::Button::new("Обновить каталог (F5)"),
                        );
                        if refresh_btn.clicked() {
                            self.request_catalog_refresh(ctx);
                        }

                        ui.add_space(6.0);
                        let journal_count = self
                            .past_runs
                            .as_ref()
                            .map(|list| list.iter().filter(|r| r.has_journal).count())
                            .unwrap_or(0);
                        let journal_btn_text = if journal_count > 0 {
                            format!("Журнал решений ({journal_count})")
                        } else {
                            "Журнал решений".to_owned()
                        };
                        if ui
                            .add(
                                egui::Button::new(journal_btn_text)
                                    .selected(self.journal_runs.is_some()),
                            )
                            .clicked()
                        {
                            self.journal_runs = if self.journal_runs.is_some() {
                                None
                            } else {
                                Some(reasoning::list_runs(&self.project_root))
                            };
                        }

                        // Mode segmented switch (locked while running).
                        Frame::new()
                            .fill(BG_CARD)
                            .stroke(Stroke::new(1.0, BORDER_SUBTLE))
                            .corner_radius(CornerRadius::same(6))
                            .inner_margin(Margin::symmetric(4, 3))
                            .show(ui, |ui| {
                                ui.add_enabled_ui(!is_running, |ui| {
                                    ui.horizontal(|ui| {
                                        let llm_selected = self.mode == RunMode::Llm;
                                        let llm_btn = egui::Button::new(
                                            RichText::new("Настоящий LLM").color(if llm_selected {
                                                LLM_FG
                                            } else {
                                                TEXT_SECONDARY
                                            }),
                                        )
                                        .fill(if llm_selected {
                                            LLM_BG
                                        } else {
                                            Color32::TRANSPARENT
                                        })
                                        .stroke(if llm_selected {
                                            Stroke::new(1.0, LLM_FG)
                                        } else {
                                            Stroke::NONE
                                        });
                                        if ui.add(llm_btn).clicked() {
                                            self.env_status = EnvStatus::read_from_env();
                                            self.mode = RunMode::Llm;
                                            self.disarm();
                                        }

                                        let base_selected = self.mode == RunMode::Baseline;
                                        let base_btn = egui::Button::new(
                                            RichText::new("Калибровка (baseline)").color(
                                                if base_selected {
                                                    TEXT_PRIMARY
                                                } else {
                                                    TEXT_SECONDARY
                                                },
                                            ),
                                        )
                                        .fill(if base_selected {
                                            BG_SELECTED
                                        } else {
                                            Color32::TRANSPARENT
                                        })
                                        .stroke(if base_selected {
                                            Stroke::new(1.0, BORDER_ACCENT)
                                        } else {
                                            Stroke::NONE
                                        });
                                        if ui.add(base_btn).clicked() {
                                            self.mode = RunMode::Baseline;
                                            self.disarm();
                                        }
                                    });
                                });
                            });
                    });
                });

                ui.add_space(6.0);
                ui.separator();
                ui.add_space(4.0);

                // Compact live env + catalog strip.
                ui.horizontal_wrapped(|ui| {
                    let highlight_missing = self.mode.is_llm();
                    let model_text = self
                        .env_status
                        .model
                        .as_deref()
                        .unwrap_or("не задана");
                    let base_text = self
                        .env_status
                        .api_base
                        .as_ref()
                        .map(|_| "задан")
                        .unwrap_or("не задан");
                    let key_text = if self.env_status.api_key_present {
                        "задан (скрыт)"
                    } else {
                        "не задан"
                    };

                    env_pill(
                        ui,
                        "SC2_MODEL",
                        model_text,
                        self.env_status.model.is_some(),
                        highlight_missing,
                    );
                    env_pill(
                        ui,
                        "SC2_API_BASE",
                        base_text,
                        self.env_status.api_base.is_some(),
                        highlight_missing,
                    );
                    env_pill(
                        ui,
                        "SC2_API_KEY",
                        key_text,
                        self.env_status.api_key_present,
                        highlight_missing,
                    );

                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        match &self.catalog {
                            CatalogState::Loading => {
                                ui.horizontal(|ui| {
                                    ui.label(
                                        RichText::new("Каталог: загрузка…")
                                            .size(12.0)
                                            .color(TEXT_SECONDARY),
                                    );
                                    ui.spinner();
                                });
                            }
                            CatalogState::Loaded { opponents, .. } => {
                                let text = format!("Каталог: {} записей", opponents.len());
                                ui.label(RichText::new(text).size(12.0).color(TEXT_SECONDARY));
                            }
                            CatalogState::Error { .. } => {
                                status_badge(ui, "Каталог недоступен", ERROR_BG, ERROR_FG);
                            }
                        }
                    });
                });
            });
    }

    fn render_bottom_bar(&self, ui: &mut egui::Ui) {
        Frame::new()
            .fill(BG_PANEL)
            .inner_margin(Margin::symmetric(14, 7))
            .show(ui, |ui| {
                ui.horizontal(|ui| {
                    let color = if self.notice_is_error {
                        ERROR_FG
                    } else if self.active_run.is_some() {
                        BORDER_ACCENT
                    } else {
                        TEXT_SECONDARY
                    };
                    if self.active_run.is_some() {
                        ui.spinner();
                    }
                    ui.label(RichText::new(&self.status_notice).size(12.0).color(color));

                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        ui.label(
                            RichText::new(
                                "Tab — фокус · Стрелки — выбор · F5 — каталог · Ctrl+F — поиск",
                            )
                            .size(11.5)
                            .color(TEXT_MUTED),
                        );
                    });
                });
            });
    }

    fn render_selector_panel(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let is_running = self.active_run.is_some();
        let llm_blocked = self.llm_block_reason().is_some();

        // Filter bar + group chips.
        ui.horizontal_wrapped(|ui| {
            ui.label(
                RichText::new("Выбор соперника")
                    .font(FontId::proportional(15.5))
                    .strong()
                    .color(TEXT_PRIMARY),
            );

            ui.add_space(8.0);
            let search_id = Id::unique("opponent_search_box");
            let search_edit = egui::TextEdit::singleline(&mut self.search_query)
                .id(search_id)
                .hint_text("Поиск по имени или ID (Ctrl+F)…")
                .desired_width(220.0);
            let resp = ui.add(search_edit);
            if self.focus_search_requested {
                resp.request_focus();
                self.focus_search_requested = false;
            }
            if !self.search_query.is_empty() && ui.small_button("✕").clicked() {
                self.search_query.clear();
            }

            ui.horizontal(|ui| {
                for filter in [
                    GroupFilter::All,
                    GroupFilter::Blizzard,
                    GroupFilter::OpenSource,
                    GroupFilter::Checkpoint,
                ] {
                    let selected = self.group_filter == filter;
                    let btn = egui::Button::new(
                        RichText::new(filter.label_ru())
                            .size(12.0)
                            .color(if selected {
                                TEXT_PRIMARY
                            } else {
                                TEXT_SECONDARY
                            }),
                    )
                    .fill(if selected { BG_SELECTED } else { BG_CARD })
                    .stroke(Stroke::new(
                        1.0,
                        if selected {
                            BORDER_ACCENT
                        } else {
                            BORDER_SUBTLE
                        },
                    ));
                    if ui.add(btn).clicked() {
                        self.group_filter = filter;
                    }
                }
            });
        });

        ui.add_space(6.0);

        // Main scrollable opponent selector (reserve space for pinned Human card at bottom).
        let human_card_height = 104.0;
        let scroll_height = (ui.available_height() - human_card_height).max(160.0);

        ScrollArea::vertical()
            .id_salt("opponent_selector_scroll")
            .max_height(scroll_height)
            .auto_shrink([false, false])
            .show(ui, |ui| {
                match &self.catalog {
                    CatalogState::Loading => {
                        Frame::new()
                            .fill(BG_CARD)
                            .stroke(Stroke::new(1.0, BORDER_SUBTLE))
                            .corner_radius(CornerRadius::same(8))
                            .inner_margin(Margin::same(18))
                            .show(ui, |ui| {
                                ui.horizontal(|ui| {
                                    ui.spinner();
                                    ui.label(
                                        RichText::new(
                                            "Загрузка живого каталога из Python (arena.season catalog)…",
                                        )
                                        .size(14.0),
                                    );
                                });
                                ui.add_space(4.0);
                                ui.label(
                                    RichText::new(
                                        "Игра, StarCraft II, видео и платный API при открытии не запускаются.",
                                    )
                                    .size(12.0)
                                    .color(TEXT_SECONDARY),
                                );
                            });
                    }
                    CatalogState::Error {
                        command_display,
                        message,
                    } => {
                        let cmd_copy = command_display.clone();
                        let msg_copy = message.clone();
                        Frame::new()
                            .fill(ERROR_BG)
                            .stroke(Stroke::new(1.0, ERROR_FG))
                            .corner_radius(CornerRadius::same(8))
                            .inner_margin(Margin::same(16))
                            .show(ui, |ui| {
                                ui.label(
                                    RichText::new("Каталог соперников не получен от Python backend")
                                        .size(15.0)
                                        .strong()
                                        .color(ERROR_FG),
                                );
                                ui.add_space(6.0);
                                ui.label(
                                    RichText::new(format!("Команда: {cmd_copy}"))
                                        .monospace()
                                        .size(12.0)
                                        .color(TEXT_PRIMARY),
                                );
                                ui.add_space(6.0);
                                Frame::new()
                                    .fill(Color32::from_rgb(20, 14, 17))
                                    .stroke(Stroke::new(1.0, BORDER_SUBTLE))
                                    .corner_radius(CornerRadius::same(6))
                                    .inner_margin(Margin::same(10))
                                    .show(ui, |ui| {
                                        ui.label(
                                            RichText::new(&msg_copy)
                                                .monospace()
                                                .size(12.0)
                                                .color(TEXT_PRIMARY),
                                        );
                                    });
                                ui.add_space(8.0);
                                ui.label(
                                    RichText::new(
                                        "Реестр соперников не дублируется в Rust и не имитируется фиктивными данными. Когда модуль arena.season будет готов, нажмите «Повторить загрузку (F5)».",
                                    )
                                    .size(12.5)
                                    .color(TEXT_SECONDARY),
                                );
                                ui.add_space(8.0);
                                if ui
                                    .add_enabled(
                                        !is_running,
                                        egui::Button::new("Повторить загрузку каталога (F5)"),
                                    )
                                    .clicked()
                                {
                                    self.request_catalog_refresh(ctx);
                                }
                            });
                    }
                    CatalogState::Loaded { .. } => {
                        let (blizzard_idx, opensource_idx, checkpoint_idx, other_idx) =
                            self.visible_non_human_indices();
                        let opponents: Vec<Opponent> = self.opponents_slice().to_vec();

                        if opponents.is_empty() {
                            Frame::new()
                                .fill(BG_CARD)
                                .stroke(Stroke::new(1.0, BORDER_SUBTLE))
                                .corner_radius(CornerRadius::same(8))
                                .inner_margin(Margin::same(16))
                                .show(ui, |ui| {
                                    ui.label(
                                        RichText::new(
                                            "Python вернул пустой список opponents: [].",
                                        )
                                        .color(TEXT_SECONDARY),
                                    );
                                });
                        } else if blizzard_idx.is_empty()
                            && opensource_idx.is_empty()
                            && checkpoint_idx.is_empty()
                            && other_idx.is_empty()
                        {
                            Frame::new()
                                .fill(BG_CARD)
                                .stroke(Stroke::new(1.0, BORDER_SUBTLE))
                                .corner_radius(CornerRadius::same(8))
                                .inner_margin(Margin::same(14))
                                .show(ui, |ui| {
                                    ui.label(
                                        RichText::new(
                                            "По текущему фильтру соперники не найдены.",
                                        )
                                        .color(TEXT_SECONDARY),
                                    );
                                });
                        } else {
                            // 1. Blizzard AI Matrix (difficulty x race).
                            if !blizzard_idx.is_empty() {
                                let ready_count = blizzard_idx
                                    .iter()
                                    .filter(|&&i| opponents[i].ready)
                                    .count();
                                self.render_blizzard_section(
                                    ui,
                                    &opponents,
                                    &blizzard_idx,
                                    ready_count,
                                );
                                ui.add_space(10.0);
                            }

                            // 2. Open-source bots.
                            if !opensource_idx.is_empty() {
                                let ready_count = opensource_idx
                                    .iter()
                                    .filter(|&&i| opponents[i].ready)
                                    .count();
                                self.render_list_section(
                                    ui,
                                    "Open-source боты",
                                    &opponents,
                                    &opensource_idx,
                                    ready_count,
                                );
                                ui.add_space(10.0);
                            }

                            // 3. Historical LLM Checkpoints.
                            if !checkpoint_idx.is_empty() {
                                let ready_count = checkpoint_idx
                                    .iter()
                                    .filter(|&&i| opponents[i].ready)
                                    .count();
                                self.render_list_section(
                                    ui,
                                    "Исторические веса LLM",
                                    &opponents,
                                    &checkpoint_idx,
                                    ready_count,
                                );
                                ui.add_space(10.0);
                            }

                            // 4. Any additional non-human kinds returned by Python.
                            if !other_idx.is_empty() {
                                let ready_count = other_idx
                                    .iter()
                                    .filter(|&&i| opponents[i].ready)
                                    .count();
                                self.render_list_section(
                                    ui,
                                    "Прочие соперники из каталога",
                                    &opponents,
                                    &other_idx,
                                    ready_count,
                                );
                            }
                        }
                    }
                }
            });

        ui.add_space(8.0);

        // Dedicated Human match card, excluded from the automatic series.
        let human = self.human_opponent().cloned();
        Frame::new()
            .fill(BG_CARD)
            .stroke(Stroke::new(1.0, BORDER_SUBTLE))
            .corner_radius(CornerRadius::same(8))
            .inner_margin(Margin::same(12))
            .show(ui, |ui| {
                ui.horizontal(|ui| {
                    ui.vertical(|ui| {
                        ui.horizontal(|ui| {
                            ui.label(
                                RichText::new("Ручная игра (человек)")
                                    .strong()
                                    .size(14.0)
                                    .color(TEXT_PRIMARY),
                            );
                            status_badge(
                                ui,
                                "Не входит в серию",
                                BG_CARD_ALT,
                                TEXT_SECONDARY,
                            );
                            if let Some(ref h) = human {
                                if h.ready {
                                    status_badge(ui, "Готов", READY_BG, READY_FG);
                                } else {
                                    status_badge(ui, "Недоступен", UNAVAIL_BG, UNAVAIL_FG);
                                }
                            }
                        });

                        match &human {
                            Some(h) => {
                                ui.horizontal_wrapped(|ui| {
                                    ui.label(
                                        RichText::new(&h.label)
                                            .size(13.0)
                                            .color(TEXT_PRIMARY),
                                    );
                                    ui.label(
                                        RichText::new(format!("({})", h.id))
                                            .monospace()
                                            .size(11.5)
                                            .color(TEXT_MUTED),
                                    );
                                });
                                if !h.ready {
                                    let reason = h
                                        .clean_reason()
                                        .unwrap_or("причина не указана backend");
                                    ui.label(
                                        RichText::new(format!("Причина: {reason}"))
                                            .size(12.0)
                                            .color(UNAVAIL_FG),
                                    );
                                }
                            }
                            None => {
                                let hint = match &self.catalog {
                                    CatalogState::Loading => "Ожидание загрузки каталога…",
                                    CatalogState::Error { .. } => {
                                        "Недоступно: каталог не загружен от Python backend."
                                    }
                                    CatalogState::Loaded { .. } => {
                                        "Запись kind=\"human\" отсутствует в текущем каталоге."
                                    }
                                };
                                ui.label(RichText::new(hint).size(12.0).color(TEXT_MUTED));
                            }
                        }
                    });

                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        let can_launch_human = human.as_ref().is_some_and(|h| h.ready)
                            && !is_running
                            && !llm_blocked;
                        let btn = egui::Button::new(
                            RichText::new("Сыграть вручную (человек)")
                                .strong()
                                .color(TEXT_PRIMARY),
                        )
                        .fill(if can_launch_human { HUMAN_BTN } else { BG_CARD_ALT })
                        .min_size(Vec2::new(195.0, 34.0));
                        let resp = ui.add_enabled(can_launch_human, btn);
                        if resp.clicked() {
                            if let Some(h) = human {
                                let kind = h.parsed_kind();
                                self.arm_or_launch(
                                    LaunchAction::Play {
                                        opponent_id: h.id,
                                        opponent_label: h.label,
                                        is_human: true,
                                    },
                                    Some(&kind),
                                    ctx,
                                );
                            }
                        }
                    });
                });
            });
    }

    fn render_blizzard_section(
        &mut self,
        ui: &mut egui::Ui,
        opponents: &[Opponent],
        indices: &[usize],
        ready_count: usize,
    ) {
        let matrix = BlizzardMatrix::from_opponents(opponents, indices);

        Frame::new()
            .fill(BG_CARD)
            .stroke(Stroke::new(1.0, BORDER_SUBTLE))
            .corner_radius(CornerRadius::same(8))
            .inner_margin(Margin::same(12))
            .show(ui, |ui| {
                ui.horizontal(|ui| {
                    ui.label(
                        RichText::new("Blizzard AI — матрица сложность × раса")
                            .strong()
                            .size(14.0)
                            .color(TEXT_PRIMARY),
                    );
                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        ui.label(
                            RichText::new(format!("Готово: {ready_count} из {}", indices.len()))
                                .size(12.0)
                                .color(TEXT_SECONDARY),
                        );
                    });
                });
                ui.add_space(8.0);

                if !matrix.difficulties.is_empty() && !matrix.races.is_empty() {
                    let avail_w = ui.available_width();
                    let diff_col_w = 150.0_f32.min(avail_w * 0.28);
                    let race_cols = matrix.races.len().max(1) as f32;
                    let cell_w = ((avail_w - diff_col_w - 8.0 * race_cols) / race_cols).max(96.0);

                    egui::Grid::new("blizzard_matrix_grid")
                        .num_columns(matrix.races.len() + 1)
                        .spacing([8.0, 6.0])
                        .show(ui, |ui| {
                            // Header row.
                            ui.add_sized(
                                [diff_col_w, 22.0],
                                egui::Label::new(
                                    RichText::new("Сложность")
                                        .size(12.0)
                                        .strong()
                                        .color(TEXT_MUTED),
                                ),
                            );
                            for race in &matrix.races {
                                ui.add_sized(
                                    [cell_w, 22.0],
                                    egui::Label::new(
                                        RichText::new(race)
                                            .size(12.0)
                                            .strong()
                                            .color(TEXT_SECONDARY),
                                    ),
                                );
                            }
                            ui.end_row();

                            for (r_idx, diff_name) in matrix.difficulties.iter().enumerate() {
                                ui.add_sized(
                                    [diff_col_w, 32.0],
                                    egui::Label::new(
                                        RichText::new(diff_name)
                                            .size(12.5)
                                            .color(TEXT_PRIMARY),
                                    )
                                    .truncate(),
                                );

                                for c_idx in 0..matrix.races.len() {
                                    if let Some(opp_idx) = matrix.cells[r_idx][c_idx] {
                                        let opp = &opponents[opp_idx];
                                        let is_selected = self
                                            .selected_opponent_id
                                            .as_deref()
                                            == Some(opp.id.as_str());

                                        let fill = if is_selected {
                                            BG_SELECTED
                                        } else if opp.ready {
                                            BG_CARD_ALT
                                        } else {
                                            Color32::from_rgb(33, 27, 22)
                                        };
                                        let stroke = if is_selected {
                                            Stroke::new(1.5, BORDER_ACCENT)
                                        } else if opp.ready {
                                            Stroke::new(1.0, BORDER_SUBTLE)
                                        } else {
                                            Stroke::new(1.0, Color32::from_rgb(92, 69, 34))
                                        };

                                        let status_dot = if opp.ready { "●" } else { "✕" };
                                        let status_word =
                                            if opp.ready { "Готов" } else { "Недоступен" };
                                        let dot_color = if opp.ready { READY_FG } else { UNAVAIL_FG };

                                        let mut job = egui::text::LayoutJob::default();
                                        job.append(
                                            status_dot,
                                            0.0,
                                            egui::TextFormat {
                                                font_id: FontId::proportional(11.5),
                                                color: dot_color,
                                                ..Default::default()
                                            },
                                        );
                                        job.append(
                                            &format!(" {status_word}"),
                                            0.0,
                                            egui::TextFormat {
                                                font_id: FontId::proportional(12.0),
                                                color: if is_selected {
                                                    TEXT_PRIMARY
                                                } else if opp.ready {
                                                    TEXT_PRIMARY
                                                } else {
                                                    UNAVAIL_FG
                                                },
                                                ..Default::default()
                                            },
                                        );

                                        let resp = ui.add_sized(
                                            [cell_w, 32.0],
                                            egui::Button::new(job)
                                                .fill(fill)
                                                .stroke(stroke)
                                                .corner_radius(CornerRadius::same(6)),
                                        );
                                        if resp.has_focus() {
                                            theme::paint_focus_ring(ui, resp.rect, 6.0);
                                        }
                                        if (is_selected && self.scroll_selection_requested) || resp.gained_focus() {
                                            resp.scroll_to_me(None);
                                            self.scroll_selection_requested = false;
                                        }
                                        if resp.clicked() {
                                            self.selected_opponent_id = Some(opp.id.clone());
                                            self.disarm();
                                        }
                                        resp.widget_info(|| egui::WidgetInfo::selected(
                                            egui::Role::Button, true, is_selected,
                                            format!("{} · {status_word}", opp.label),
                                        ));
                                        resp.on_hover_ui(|ui| {
                                            ui.label(RichText::new(&opp.label).strong());
                                            ui.label(
                                                RichText::new(format!("ID: {}", opp.id))
                                                    .monospace()
                                                    .size(11.5)
                                                    .color(TEXT_SECONDARY),
                                            );
                                            if !opp.ready {
                                                if let Some(reason) = opp.clean_reason() {
                                                    ui.label(
                                                        RichText::new(format!(
                                                            "Причина: {reason}"
                                                        ))
                                                        .color(UNAVAIL_FG),
                                                    );
                                                }
                                            }
                                        });
                                    } else {
                                        ui.add_sized(
                                            [cell_w, 32.0],
                                            egui::Label::new(
                                                RichText::new("—").color(TEXT_MUTED),
                                            ),
                                        );
                                    }
                                }
                                ui.end_row();
                            }
                        });
                }

                if !matrix.overflow.is_empty() {
                    ui.add_space(6.0);
                    for &opp_idx in &matrix.overflow {
                        self.render_opponent_row(ui, &opponents[opp_idx]);
                    }
                }
            });
    }

    fn render_list_section(
        &mut self,
        ui: &mut egui::Ui,
        title: &str,
        opponents: &[Opponent],
        indices: &[usize],
        ready_count: usize,
    ) {
        Frame::new()
            .fill(BG_CARD)
            .stroke(Stroke::new(1.0, BORDER_SUBTLE))
            .corner_radius(CornerRadius::same(8))
            .inner_margin(Margin::same(12))
            .show(ui, |ui| {
                ui.horizontal(|ui| {
                    ui.label(
                        RichText::new(title)
                            .strong()
                            .size(14.0)
                            .color(TEXT_PRIMARY),
                    );
                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        ui.label(
                            RichText::new(format!("Готово: {ready_count} из {}", indices.len()))
                                .monospace()
                                .size(12.0)
                                .color(TEXT_SECONDARY),
                        );
                    });
                });
                ui.add_space(6.0);

                for &opp_idx in indices {
                    self.render_opponent_row(ui, &opponents[opp_idx]);
                    ui.add_space(4.0);
                }
            });
    }

    fn render_opponent_row(&mut self, ui: &mut egui::Ui, opp: &Opponent) {
        let is_selected = self.selected_opponent_id.as_deref() == Some(opp.id.as_str());
        let fill = if is_selected {
            BG_SELECTED
        } else {
            BG_CARD_ALT
        };
        let stroke = if is_selected {
            Stroke::new(1.5, BORDER_ACCENT)
        } else {
            Stroke::new(1.0, BORDER_SUBTLE)
        };

        let resp = Frame::new()
            .fill(fill)
            .stroke(stroke)
            .corner_radius(CornerRadius::same(6))
            .inner_margin(Margin::symmetric(10, 7))
            .show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.horizontal(|ui| {
                    ui.vertical(|ui| {
                        ui.horizontal_wrapped(|ui| {
                            ui.label(
                                RichText::new(&opp.label)
                                    .strong()
                                    .size(13.0)
                                    .color(TEXT_PRIMARY),
                            );
                            ui.label(
                                RichText::new(format!("({})", opp.id))
                                    .monospace()
                                    .size(11.5)
                                    .color(TEXT_MUTED),
                            );
                        });
                        if !opp.ready {
                            let reason = opp
                                .clean_reason()
                                .unwrap_or("причина не указана backend");
                            ui.label(
                                RichText::new(format!("Причина: {reason}"))
                                    .size(12.0)
                                    .color(UNAVAIL_FG),
                            );
                        }
                    });
                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        if opp.ready {
                            status_badge(ui, "Готов", READY_BG, READY_FG);
                        } else {
                            status_badge(ui, "Недоступен", UNAVAIL_BG, UNAVAIL_FG);
                        }
                    });
                });
            })
            .response
            .interact(Sense::click());
        if resp.has_focus() {
            theme::paint_focus_ring(ui, resp.rect, 6.0);
        }
        if (is_selected && self.scroll_selection_requested) || resp.gained_focus() {
            resp.scroll_to_me(None);
            self.scroll_selection_requested = false;
        }
        resp.widget_info(|| egui::WidgetInfo::selected(
            egui::Role::Button, true, is_selected,
            format!("{} · {}", opp.label, if opp.ready { "Готов" } else { "Недоступен" }),
        ));

        if resp.clicked() {
            self.selected_opponent_id = Some(opp.id.clone());
            self.disarm();
        }
    }

    fn render_right_panel(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        let is_running = self.active_run.is_some();
        let llm_block_reason = self.llm_block_reason();
        let llm_blocked = llm_block_reason.is_some();
        let selected = self.selected_opponent().cloned();
        let (ai_total, ai_ready) = Self::non_human_counts(self.opponents_slice());
        let unavailable_ai: Vec<String> = self
            .opponents_slice()
            .iter()
            .filter(|o| !o.parsed_kind().is_human() && !o.ready)
            .map(|o| o.label.clone())
            .collect();

        ScrollArea::vertical()
            .id_salt("right_inspector_scroll")
            .auto_shrink([false, false])
            .show(ui, |ui| {
                // 1. Selected Opponent Card.
                theme::surface_frame().show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    ui.label(
                        RichText::new("Выбранный соперник")
                            .size(12.5)
                            .strong()
                            .color(TEXT_SECONDARY),
                    );
                    ui.add_space(4.0);

                    if let Some(ref opp) = selected {
                        ui.label(
                            RichText::new(&opp.label)
                                .size(16.0)
                                .strong()
                                .color(TEXT_PRIMARY),
                        );
                        ui.add_space(4.0);
                        ui.horizontal_wrapped(|ui| {
                            status_badge(
                                ui,
                                opp.parsed_kind().group_title_ru(),
                                BG_CARD_ALT,
                                TEXT_SECONDARY,
                            );
                            if opp.ready {
                                status_badge(ui, "Готов", READY_BG, READY_FG);
                            } else {
                                status_badge(ui, "Недоступен", UNAVAIL_BG, UNAVAIL_FG);
                            }
                        });
                        ui.add_space(4.0);
                        ui.label(
                            RichText::new(format!("ID: {}", opp.id))
                                .monospace()
                                .size(12.0)
                                .color(TEXT_SECONDARY),
                        );
                        if !opp.ready {
                            ui.add_space(6.0);
                            let reason = opp
                                .clean_reason()
                                .unwrap_or("причина не указана backend");
                            theme::callout_frame(UNAVAIL_BG, UNAVAIL_FG).show(ui, |ui| {
                                ui.set_min_width(ui.available_width());
                                ui.label(
                                    RichText::new(format!("Причина недоступности: {reason}"))
                                        .size(12.5)
                                        .color(UNAVAIL_FG),
                                );
                            });
                        }
                    } else {
                        ui.label(
                            RichText::new(
                                "Соперник не выбран. Выберите соперника из живого каталога слева.",
                            )
                            .size(13.0)
                            .color(TEXT_SECONDARY),
                        );
                    }
                });

                ui.add_space(10.0);

                // 2. Launch Controls Card.
                theme::surface_frame().show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    ui.horizontal(|ui| {
                        ui.label(
                            RichText::new("Запуск")
                                .size(14.0)
                                .strong()
                                .color(TEXT_PRIMARY),
                        );
                        ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                            if self.mode.is_llm() {
                                status_badge(ui, "Платный LLM", LLM_BG, LLM_FG);
                            } else {
                                status_badge(ui, "--baseline", BG_SELECTED, INFO_FG);
                            }
                        });
                    });

                    ui.add_space(4.0);
                    if !self.mode.is_llm() {
                        ui.label(
                            RichText::new(
                                "Вместо вашей модели играет скрипт. Матч против исторических весов всё равно обращается к API соперника и требует подтверждения.",
                            )
                            .size(12.0)
                            .color(TEXT_SECONDARY),
                        );
                    } else {
                        let model_lbl = self
                            .env_status
                            .model
                            .as_deref()
                            .or_else(|| {
                                self.participant_status()
                                    .and_then(|p| p.model.as_deref())
                            })
                            .unwrap_or("не задана");
                        ui.label(
                            RichText::new(format!(
                                "Модель игрока: {model_lbl}. Перед запуском потребуется подтверждение."
                            ))
                            .size(12.0)
                            .color(LLM_FG),
                        );
                    }

                    if let Some(ref reason) = llm_block_reason {
                        ui.add_space(6.0);
                        theme::callout_frame(ERROR_BG, ERROR_FG).show(ui, |ui| {
                            ui.set_min_width(ui.available_width());
                            ui.label(
                                RichText::new(format!("Режим LLM заблокирован — {reason}"))
                                    .size(12.0)
                                    .color(ERROR_FG),
                            );
                        });
                    }

                    ui.add_space(8.0);

                    // Single match launch button.
                    let can_launch_selected = selected.as_ref().is_some_and(|o| o.ready)
                        && !is_running
                        && !llm_blocked;
                    let play_btn_label = match &selected {
                        Some(opp) => format!("Запустить матч: {}", opp.label),
                        None => "Запустить матч".to_string(),
                    };
                    let play_btn = egui::Button::new(
                        RichText::new(play_btn_label)
                            .strong()
                            .size(13.5)
                            .color(TEXT_PRIMARY),
                    )
                    .fill(if can_launch_selected {
                        if self.mode.is_llm() {
                            LLM_BTN
                        } else {
                            PRIMARY_BTN
                        }
                    } else {
                        BG_CARD_ALT
                    })
                    .min_size(Vec2::new(ui.available_width(), 36.0));
                    if ui.add_enabled(can_launch_selected, play_btn).clicked()
                        && let Some(opp) = selected
                    {
                        let kind = opp.parsed_kind();
                        self.arm_or_launch(
                            LaunchAction::Play {
                                opponent_id: opp.id,
                                opponent_label: opp.label,
                                is_human: kind.is_human(),
                            },
                            Some(&kind),
                            ctx,
                        );
                    }

                    ui.add_space(8.0);

                    // Series launch button (explicitly excludes human; requires confirmation).
                    let can_launch_series = matches!(self.catalog, CatalogState::Loaded { .. })
                        && ai_total > 0
                        && ai_ready == ai_total
                        && !is_running
                        && !llm_blocked;
                    let series_label = format!("Запустить серию · {ai_total} соперников");
                    let series_btn = egui::Button::new(
                        RichText::new(series_label).size(13.0).color(TEXT_PRIMARY),
                    )
                    .fill(BG_CARD_ALT)
                    .stroke(Stroke::new(
                        1.0,
                        if can_launch_series {
                            BORDER_ACCENT
                        } else {
                            BORDER_SUBTLE
                        },
                    ))
                    .min_size(Vec2::new(ui.available_width(), 32.0));
                    if ui.add_enabled(can_launch_series, series_btn).clicked() {
                        self.arm_or_launch(
                            LaunchAction::Series {
                                non_human_total: ai_total,
                                non_human_ready: ai_ready,
                            },
                            None,
                            ctx,
                        );
                    }

                    if matches!(self.catalog, CatalogState::Loaded { .. }) {
                        ui.label(
                            RichText::new(format!(
                                "Для серии нужны все соперники ({ai_ready} из {ai_total} готовы). С человеком играют отдельно."
                            ))
                            .size(11.5)
                            .color(TEXT_MUTED),
                        );
                        if !unavailable_ai.is_empty() {
                            ui.label(
                                RichText::new(format!(
                                    "Недоступны для серии: {}",
                                    unavailable_ai.join(", ")
                                ))
                                .size(11.5)
                                .color(UNAVAIL_FG),
                            );
                        }
                    }

                    // Inline armed confirmation bar (two-step protection for LLM / Series / Checkpoint)
                    if let Some(armed) = self.armed_launch.clone() {
                        ui.add_space(8.0);
                        let is_paid = armed.mode.is_llm() || armed.is_checkpoint;
                        let (cbg, border) = if is_paid {
                            (LLM_BG, LLM_FG)
                        } else {
                            (INFO_BG, BORDER_ACCENT)
                        };
                        theme::callout_frame(cbg, border).show(ui, |ui| {
                            ui.set_min_width(ui.available_width());
                            ui.horizontal_wrapped(|ui| {
                                ui.label(
                                    RichText::new("Подтвердите запуск")
                                        .strong()
                                        .color(TEXT_PRIMARY),
                                );
                                if is_paid {
                                    status_badge(ui, "Платный API", BG_CARD, LLM_FG);
                                } else {
                                    status_badge(ui, "Серия SC2", BG_CARD, INFO_FG);
                                }
                            });
                            ui.label(
                                RichText::new(armed.action.title_ru())
                                    .size(12.5)
                                    .color(TEXT_PRIMARY),
                            );
                            ui.label(
                                RichText::new(format!("Режим: {}", armed.mode.title_ru()))
                                    .size(12.0)
                                    .color(TEXT_SECONDARY),
                            );
                            if armed.is_checkpoint && !armed.mode.is_llm() {
                                ui.label(
                                    RichText::new(
                                        "Соперник использует исторические веса LLM (API соперника).",
                                    )
                                    .size(12.0)
                                    .color(LLM_FG),
                                );
                            }
                            ui.add_space(4.0);
                            ui.horizontal_wrapped(|ui| {
                                let fill = if is_paid { LLM_BTN } else { PRIMARY_BTN };
                                if ui
                                    .add_enabled(
                                        !is_running && !llm_blocked,
                                        egui::Button::new(
                                            RichText::new("Подтвердить запуск").color(TEXT_PRIMARY),
                                        )
                                        .fill(fill),
                                    )
                                    .clicked()
                                {
                                    self.execute_launch(armed.action, ctx);
                                }
                                if ui.button("Отмена (Esc)").clicked() {
                                    self.disarm();
                                }
                            });
                        });
                    }

                    if let Some(ref active) = self.active_run {
                        ui.add_space(8.0);
                        let elapsed = active.started_at.elapsed().as_secs();
                        theme::callout_frame(BG_SELECTED, BORDER_ACCENT).show(ui, |ui| {
                            ui.set_min_width(ui.available_width());
                            ui.horizontal(|ui| {
                                ui.spinner();
                                ui.label(
                                    RichText::new(format!(
                                        "Выполняется ({:02}:{:02})",
                                        elapsed / 60,
                                        elapsed % 60
                                    ))
                                    .monospace()
                                    .strong()
                                    .color(TEXT_PRIMARY),
                                );
                            });
                            ui.label(
                                RichText::new(active.action.title_ru())
                                    .size(12.5)
                                    .color(TEXT_PRIMARY),
                            );
                            ui.label(
                                RichText::new(format!("Папка: {}", active.rel_run_display))
                                    .monospace()
                                    .size(11.5)
                                    .color(TEXT_SECONDARY),
                            );
                            ui.label(
                                RichText::new(
                                    "Повторный запуск заблокирован до завершения процесса.",
                                )
                                .size(11.5)
                                .color(UNAVAIL_FG),
                            );
                        });
                        ctx.request_repaint_after(std::time::Duration::from_millis(250));
                    }
                });

                ui.add_space(10.0);

                // 3. Real Run Results, Past Commander Runs & Replay Card.
                self.render_run_report_card(ui);
            });
    }

    fn render_run_report_card(&mut self, ui: &mut egui::Ui) {
        theme::surface_frame().show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.horizontal_wrapped(|ui| {
                ui.label(
                    RichText::new("Результат и артефакты матча")
                        .size(14.0)
                        .strong()
                        .color(TEXT_PRIMARY),
                );
            });
            ui.add_space(6.0);

            if let Some(ref active) = self.active_run {
                ui.label(
                    RichText::new(format!("Команда: {}", active.command_display))
                        .monospace()
                        .size(11.0)
                        .color(TEXT_MUTED),
                );
                ui.add_space(6.0);
                self.render_cli_log(ui);
                return;
            }

            // Past Commander runs picker so operator can inspect past results/replays/journals directly.
            let mut pick_past: Option<Option<PathBuf>> = None;
            if let Ok(runs) = &self.past_runs
                && !runs.is_empty()
            {
                let arrow = if self.past_runs_picker_open { "▲" } else { "▼" };
                let toggle_label = if let Some(ref viewed) = self.viewed_past_run {
                    format!("Запуск: {} {arrow}", viewed.info.name)
                } else {
                    format!("Прошлые запуски Commander ({}) {arrow}", runs.len())
                };
                let toggle_resp = ui.add_sized(
                    [ui.available_width(), 28.0],
                    egui::Button::new(RichText::new(toggle_label).monospace().size(12.0))
                        .selected(self.past_runs_picker_open)
                        .truncate(),
                );
                let toggle_resp = if let Some(ref viewed) = self.viewed_past_run {
                    toggle_resp.on_hover_text(&viewed.info.name)
                } else {
                    toggle_resp
                };
                if toggle_resp.clicked() {
                    self.past_runs_picker_open = !self.past_runs_picker_open;
                }
                if self.past_runs_picker_open {
                    ui.add_space(4.0);
                    ScrollArea::vertical()
                        .id_salt("commander_past_runs_list")
                        .min_scrolled_height(110.0)
                        .max_height(170.0)
                        .show(ui, |ui| {
                            if self.last_run.is_some()
                                && ui
                                    .add(
                                        egui::Button::new("Последний запуск в этой сессии")
                                            .selected(self.viewed_past_run.is_none()),
                                    )
                                    .clicked()
                            {
                                pick_past = Some(None);
                            }
                            for run in runs {
                                let label = match &run.summary_hint {
                                    Some(hint) => format!("{}  ·  {hint}", run.name),
                                    None => run.name.clone(),
                                };
                                let is_cur = self
                                    .viewed_past_run
                                    .as_ref()
                                    .is_some_and(|v| v.info.path == run.path);
                                if ui
                                    .add(
                                        egui::Button::new(
                                            RichText::new(label).monospace().size(11.5),
                                        )
                                        .selected(is_cur),
                                    )
                                    .clicked()
                                {
                                    pick_past = Some(Some(run.path.clone()));
                                }
                            }
                        });
                }
                ui.add_space(6.0);
            }
            if let Some(choice) = pick_past {
                self.past_runs_picker_open = false;
                match choice {
                    Some(path) => self.select_past_run(&path),
                    None => self.viewed_past_run = None,
                }
            }

            // Decide whether we render a selected past Commander run or the latest session run.
            if let Some(viewed) = self.viewed_past_run.clone() {
                ui.horizontal_wrapped(|ui| {
                    ui.label(
                        RichText::new(&viewed.info.name)
                            .monospace()
                            .strong()
                            .size(12.5)
                            .color(TEXT_PRIMARY),
                    );
                    if viewed.info.has_journal {
                        status_badge(ui, "Есть журнал", INFO_BG, INFO_FG);
                    }
                });
                ui.label(
                    RichText::new(format!("Папка: {}", viewed.rel_display))
                        .monospace()
                        .size(11.5)
                        .color(TEXT_SECONDARY),
                );
                ui.add_space(8.0);
                self.render_report_body(
                    ui,
                    &viewed.info.path,
                    &viewed.rel_display,
                    &viewed.report,
                    viewed.info.has_journal,
                );
                return;
            }

            let Some(last) = self.last_run.as_ref() else {
                ui.label(
                    RichText::new(
                        "Запусков в этой сессии ещё не было. Выберите прошлый запуск Commander выше или запустите матч — реальные W/D/L, ошибки и реплей появятся здесь.",
                    )
                    .size(12.5)
                    .color(TEXT_SECONDARY),
                );
                return;
            };

            let run_dir = last.run_dir.clone();
            let rel_run_display = last.rel_run_display.clone();
            let action_title = last.action.title_ru();
            let mode_title = last.mode.title_ru();
            let exit_code = last.exit_code;
            let duration_secs = last.duration_secs;
            let command_display = last.command_display.clone();
            let report = last.report.clone();
            let top_error = last.error.clone();
            let has_journal = has_commander_journal(&run_dir);

            ui.horizontal_wrapped(|ui| {
                ui.label(RichText::new(&action_title).strong().size(13.0));
                if exit_code == Some(0) && top_error.is_none() {
                    status_badge(
                        ui,
                        &format!("Завершён · {:.1} с", duration_secs),
                        READY_BG,
                        READY_FG,
                    );
                } else {
                    let code_txt = exit_code
                        .map(|c| format!("Код {c}"))
                        .unwrap_or_else(|| "Ошибка".to_string());
                    status_badge(ui, &code_txt, ERROR_BG, ERROR_FG);
                }
            });
            ui.label(
                RichText::new(format!("Режим: {mode_title}"))
                    .size(12.0)
                    .color(TEXT_SECONDARY),
            );
            ui.label(
                RichText::new(format!("Папка: {rel_run_display}"))
                    .monospace()
                    .size(11.5)
                    .color(TEXT_SECONDARY),
            );

            ui.add_space(8.0);
            self.render_report_body(ui, &run_dir, &rel_run_display, &report, has_journal);

            ui.add_space(6.0);
            ui.label(
                RichText::new(format!("Команда: {command_display}"))
                    .monospace()
                    .size(10.5)
                    .color(TEXT_MUTED),
            );
            ui.add_space(4.0);
            self.render_cli_log(ui);
        });
    }

    fn render_report_body(
        &mut self,
        ui: &mut egui::Ui,
        run_dir: &std::path::Path,
        rel_run_display: &str,
        report: &RunReport,
        has_journal: bool,
    ) {
        // Factual W / D / L / Errors strip (shows "—" when no structured results).
        let has_data = report.has_structured_results;
        ui.columns(4, |cols| {
            metric_box(
                &mut cols[0],
                "W",
                if has_data {
                    report.wins.to_string()
                } else {
                    "—".to_string()
                },
                if has_data && report.wins > 0 {
                    READY_FG
                } else {
                    TEXT_PRIMARY
                },
            );
            metric_box(
                &mut cols[1],
                "D",
                if has_data {
                    report.draws.to_string()
                } else {
                    "—".to_string()
                },
                TEXT_PRIMARY,
            );
            metric_box(
                &mut cols[2],
                "L",
                if has_data {
                    report.losses.to_string()
                } else {
                    "—".to_string()
                },
                if has_data && report.losses > 0 {
                    UNAVAIL_FG
                } else {
                    TEXT_PRIMARY
                },
            );
            metric_box(
                &mut cols[3],
                "Ошибки",
                report.error_count.to_string(),
                if report.error_count > 0 {
                    ERROR_FG
                } else {
                    TEXT_PRIMARY
                },
            );
        });

        ui.add_space(8.0);

        // Verified real folder / replay / journal actions strictly inside run_dir.
        let folder_exists = run_dir.is_dir();
        let first_replay = report.replays.first().cloned();
        ui.horizontal_wrapped(|ui| {
            if ui
                .add_enabled(folder_exists, egui::Button::new("Открыть папку"))
                .clicked()
            {
                match open_run_folder(&self.project_root, run_dir) {
                    Ok(()) => {
                        self.status_notice = format!("Открыта папка запуска: {rel_run_display}");
                        self.notice_is_error = false;
                    }
                    Err(e) => {
                        self.status_notice = e;
                        self.notice_is_error = true;
                    }
                }
            }

            if let Some(ref rp) = first_replay {
                let rel_rp = display_replay_path(run_dir, rp);
                if ui.button("Показать реплей").clicked() {
                    match reveal_replay_in_explorer(&self.project_root, run_dir, rp) {
                        Ok(()) => {
                            self.status_notice =
                                format!("Реплей показан в Проводнике: {rel_rp}");
                            self.notice_is_error = false;
                        }
                        Err(e) => {
                            self.status_notice = e;
                            self.notice_is_error = true;
                        }
                    }
                }
            }

            if has_journal
                && ui
                    .button("Открыть журнал решений")
                    .on_hover_text("Открыть commander-player-*.jsonl этого запуска")
                    .clicked()
            {
                self.journal = Some(reasoning::Viewer::new(run_dir.to_path_buf()));
                self.journal_runs = None;
            }
        });

        if !report.replays.is_empty() {
            ui.add_space(4.0);
            ui.label(
                RichText::new(format!("Доступные реплеи ({}):", report.replays.len()))
                    .size(12.0)
                    .strong()
                    .color(TEXT_SECONDARY),
            );
            for rp in &report.replays {
                let rel_rp = display_replay_path(run_dir, rp);
                ui.horizontal_wrapped(|ui| {
                    ui.label(
                        RichText::new(&rel_rp)
                            .monospace()
                            .size(11.5)
                            .color(TEXT_PRIMARY),
                    );
                    if report.replays.len() > 1 && ui.small_button("Показать").clicked() {
                        if let Err(e) = reveal_replay_in_explorer(&self.project_root, run_dir, rp) {
                            self.status_notice = e;
                            self.notice_is_error = true;
                        }
                    }
                });
            }
        } else {
            ui.label(
                RichText::new("Реплей (.SC2Replay) в папке запуска не найден.")
                    .size(12.0)
                    .color(TEXT_MUTED),
            );
        }

        if !report.errors.is_empty() {
            ui.add_space(6.0);
            theme::callout_frame(ERROR_BG, ERROR_FG).show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.label(
                    RichText::new("Ошибки:")
                        .strong()
                        .size(12.0)
                        .color(ERROR_FG),
                );
                for err in &report.errors {
                    ui.label(
                        RichText::new(format!("• {err}"))
                            .size(12.0)
                            .color(TEXT_PRIMARY),
                    );
                }
            });
        }

        if !report.matches.is_empty() {
            ui.add_space(6.0);
            ui.label(
                RichText::new(format!("Зафиксированные матчи ({}):", report.matches.len()))
                    .size(12.0)
                    .strong()
                    .color(TEXT_SECONDARY),
            );
            for m in &report.matches {
                let name = m.opponent.as_deref().unwrap_or(&m.id);
                let (outcome_ru, _, _) =
                    theme::localize_outcome(m.outcome.as_deref().unwrap_or("—"));
                let status_ru = theme::localize_status(m.status.as_deref().unwrap_or("—"));
                let dur = theme::format_game_loop(m.game_loop);
                let reason_str = m
                    .reason
                    .as_deref()
                    .map_or(String::new(), |r| format!(" — {r}"));
                ui.label(
                    RichText::new(format!("• {name}: {outcome_ru} ({status_ru} · {dur}){reason_str}"))
                        .size(12.0)
                        .color(TEXT_PRIMARY),
                );
            }
        }
    }

    fn render_cli_log(&self, ui: &mut egui::Ui) {
        if self.cli_log.is_empty() {
            return;
        }
        ui.label(
            RichText::new("Вывод CLI (stdout / stderr):")
                .size(12.0)
                .strong()
                .color(TEXT_SECONDARY),
        );
        Frame::new()
            .fill(BG_CODE)
            .stroke(Stroke::new(1.0, BORDER_SUBTLE))
            .corner_radius(CornerRadius::same(6))
            .inner_margin(Margin::same(8))
            .show(ui, |ui| {
                ScrollArea::vertical()
                    .id_salt("cli_log_scroll")
                    .max_height(180.0)
                    .stick_to_bottom(true)
                    .show(ui, |ui| {
                        ui.set_min_width(ui.available_width());
                        for line in &self.cli_log {
                            let color = if line.is_stderr {
                                ERROR_FG
                            } else {
                                TEXT_SECONDARY
                            };
                            ui.label(
                                RichText::new(&line.text)
                                    .monospace()
                                    .size(11.5)
                                    .color(color),
                            );
                        }
                    });
            });
    }
}

impl eframe::App for OperatorApp {
    fn logic(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        if !self.initial_catalog_requested {
            self.request_catalog_refresh(ctx);
            self.initial_catalog_requested = true;
        }
        self.drain_events();
        self.handle_keyboard(ctx);
    }

    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {
        let ctx = ui.ctx().clone();

        egui::Panel::top("top_bar")
            .frame(Frame::new().fill(BG_PANEL))
            .show(ui, |ui| {
                self.render_top_bar(ui, &ctx);
            });

        if let Some(runs) = &self.journal_runs {
            let preferred = self
                .active_run
                .as_ref()
                .map(|run| (run.run_dir.as_path(), "Текущий запуск"))
                .or_else(|| {
                    self.last_run
                        .as_ref()
                        .map(|run| (run.run_dir.as_path(), "Последний запуск"))
                });
            let choice = egui::Panel::top("journal_run_picker")
                .frame(
                    Frame::new()
                        .fill(BG_PANEL)
                        .stroke(Stroke::new(1.0, BORDER_SUBTLE))
                        .inner_margin(Margin::same(12)),
                )
                .show(ui, |ui| {
                    reasoning::choose_run(ui, runs.as_deref(), preferred)
                })
                .inner;
            match choice {
                reasoning::PickerChoice::Selected(run) => {
                    self.select_past_run(&run);
                    self.journal = Some(reasoning::Viewer::new(run));
                    self.journal_runs = None;
                }
                reasoning::PickerChoice::Close => {
                    self.journal_runs = None;
                }
                reasoning::PickerChoice::None => {}
            }
        }

        egui::Panel::bottom("bottom_bar")
            .frame(Frame::new().fill(BG_PANEL))
            .show(ui, |ui| {
                self.render_bottom_bar(ui);
            });

        egui::Panel::right("launch_inspector")
            .resizable(true)
            .default_size(430.0)
            .size_range(350.0..=560.0)
            .frame(Frame::new().fill(BG_WINDOW).inner_margin(Margin::same(12)))
            .show(ui, |ui| {
                self.render_right_panel(ui, &ctx);
            });

        egui::CentralPanel::default()
            .frame(Frame::new().fill(BG_WINDOW).inner_margin(Margin::same(12)))
            .show(ui, |ui| {
                self.render_selector_panel(ui, &ctx);
            });

        if let Some(journal) = &mut self.journal {
            let close = ctx.show_viewport_immediate(
                egui::ViewportId::from_hash_of("decision_journal"),
                egui::ViewportBuilder::default()
                    .with_title("Журнал решений Commander (Legacy)")
                    .with_inner_size([960.0, 600.0])
                    .with_min_inner_size([680.0, 390.0])
                    .with_active(false),
                |ui, _| {
                    let close = ui.input(|i| i.viewport().close_requested());
                    if !close {
                        journal.show(ui, &self.project_root);
                    }
                    close
                },
            );
            if close {
                self.journal = None;
            }
        }
    }
}

fn find_in_matrix(
    matrix: &BlizzardMatrix,
    opponents: &[Opponent],
    selected_id: &str,
) -> Option<(usize, usize)> {
    for (r, row) in matrix.cells.iter().enumerate() {
        for (c, cell) in row.iter().enumerate() {
            if let Some(idx) = cell {
                if opponents[*idx].id == selected_id {
                    return Some((r, c));
                }
            }
        }
    }
    None
}

fn status_badge(ui: &mut egui::Ui, text: &str, bg: Color32, fg: Color32) {
    theme::status_badge(ui, text, bg, fg);
}

fn env_pill(
    ui: &mut egui::Ui,
    name: &str,
    value: &str,
    present: bool,
    highlight_missing: bool,
) {
    let (bg, fg) = if present {
        (READY_BG, READY_FG)
    } else if highlight_missing {
        (ERROR_BG, ERROR_FG)
    } else {
        (BG_CARD, TEXT_MUTED)
    };
    Frame::new()
        .fill(bg)
        .stroke(Stroke::new(1.0, BORDER_SUBTLE))
        .corner_radius(CornerRadius::same(4))
        .inner_margin(Margin::symmetric(7, 2))
        .show(ui, |ui| {
            ui.label(
                RichText::new(format!("{name}: {value}"))
                    .monospace()
                    .size(11.0)
                    .color(fg),
            );
        });
}

fn metric_box(ui: &mut egui::Ui, label: &str, value: String, value_color: Color32) {
    Frame::new()
        .fill(BG_CARD_ALT)
        .stroke(Stroke::new(1.0, BORDER_SUBTLE))
        .corner_radius(CornerRadius::same(6))
        .inner_margin(Margin::symmetric(6, 6))
        .show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.vertical_centered(|ui| {
                ui.label(RichText::new(label).size(11.0).color(TEXT_MUTED));
                ui.label(
                    RichText::new(value)
                        .monospace()
                        .size(16.0)
                        .strong()
                        .color(value_color),
                );
            });
        });
}
