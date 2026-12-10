use crate::cli::{build_python_command, open_run_folder, redact_secrets, reveal_run_file};
use crate::results::{verify_path_inside_run, verify_run_inside_runs_root};
use crate::theme::plural_ru;
use eframe::egui;
use serde_json::Value;
use std::collections::{HashMap, HashSet, VecDeque};
use std::fs;
use std::io::{self, BufRead, BufReader};
use std::path::{Path, PathBuf};
use std::process::ExitStatus;
use std::sync::mpsc::{self, Receiver};
use std::thread;
use std::time::{Duration, Instant, SystemTime};
use uuid::Uuid;

#[path = "developer_activity.rs"]
mod activity;

const REGISTRY: &str = "configs/developer-tournament.json";
const CALIBRATION: &str = "runs/developer-pilot-403997ebef51";
const LOCK: &str = "league-lock.json";
const STATE: &str = "developer-state.json";
const SCHEDULE: &str = "schedule.json";
const STANDING: &str = "standing.json";
const PANEL: &str = "panel.json";
const REFRESH: Duration = Duration::from_secs(1);

fn read_json(path: &Path) -> Result<Option<Value>, String> {
    match fs::read(path) {
        Ok(bytes) => {
            let value: Value = serde_json::from_slice(&bytes)
                .map_err(|e| format!("{}: {e}", path.display()))?;
            if !value.is_object() {
                return Err(format!("{}: ожидался объект JSON", path.display()));
            }
            Ok(Some(value))
        }
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(format!("{}: {e}", path.display())),
    }
}

fn text<'a>(v: &'a Value, key: &str) -> &'a str {
    v[key].as_str().unwrap_or("—")
}

fn rows(v: &Value) -> impl DoubleEndedIterator<Item = &Value> {
    v.as_array().into_iter().flatten()
}

fn fields(v: &Value) -> impl DoubleEndedIterator<Item = (&String, &Value)> {
    v.as_object().into_iter().flatten()
}

fn hash_label(hash: &str) -> &str {
    hash.get(..12).unwrap_or(hash)
}

fn entrant_name(name: &str) -> bool {
    let mut bytes = name.bytes();
    let alnum = |b: u8| b.is_ascii_lowercase() || b.is_ascii_digit();
    name.len() <= 48
        && bytes.next().is_some_and(alnum)
        && bytes.all(|b| alnum(b) || b == b'_' || b == b'-')
}

fn read_registry(root: &Path) -> Result<Value, String> {
    let registry = read_json(&root.join(REGISTRY))?
        .ok_or_else(|| format!("Реестр не найден: {REGISTRY}"))?;
    if !valid_registry(&registry) {
        return Err(format!(
            "{REGISTRY}: проверьте два слота (name/model/thinking) и training_cycles"
        ));
    }
    Ok(registry)
}

fn valid_registry(registry: &Value) -> bool {
    registry["entrants"].as_array().is_some_and(|entrants| {
        entrants.len() == 2
            && entrants.iter().enumerate().all(|(i, e)| {
                e.as_object().is_some_and(|entry| entry.len() == 3)
                    && e["name"].as_str().is_some_and(entrant_name)
                    && e["model"].as_str().is_some_and(|m| {
                        m.split_once('/')
                            .is_some_and(|(p, m)| !p.is_empty() && !m.is_empty())
                    })
                    && e["thinking"].as_str().is_some_and(|effort| {
                        ["off", "minimal", "low", "medium", "high", "xhigh", "max"]
                            .contains(&effort)
                    })
                    && !entrants[..i].iter().any(|prior| prior["name"] == e["name"])
            })
    }) && registry["training_cycles"].as_u64().is_some_and(|n| n > 0)
        && registry.get("iteration_limit").is_none_or(Value::is_u64)
        && registry.get("training_opponents").is_none_or(|value| {
            value.as_array().is_some_and(|ids| {
                !ids.is_empty()
                    && ids
                        .iter()
                        .enumerate()
                        .all(|(i, id)| id.is_string() && !ids[..i].contains(id))
            })
        })
}

fn new_repeat_setup(mut registry: Value) -> Value {
    if registry.is_object() {
        if registry.get("iteration_limit").is_none() {
            registry["iteration_limit"] = registry["training_cycles"].clone();
        }
        if registry.get("training_opponents").is_none() {
            let count = registry["iteration_limit"].as_u64().unwrap_or(0).min(2) as usize + 1;
            let mixed = [
                "blizzard-terran-easy",
                "blizzard-zerg-easy",
                "blizzard-protoss-easy",
            ];
            registry["training_opponents"] = serde_json::json!(mixed[..count]);
        }
    }
    registry
}

fn setup_override(registry: &Value) -> Value {
    let mut setup = serde_json::json!({"entrants": registry["entrants"]});
    if let Some(opponents) = registry.get("training_opponents") {
        setup["training_opponents"] = opponents.clone();
    }
    if let Some(limit) = registry.get("iteration_limit") {
        setup["iteration_limit"] = limit.clone();
    }
    setup
}

fn valid_catalog(catalog: &Value) -> bool {
    catalog["max_iterations"].is_u64()
        && catalog["models"].as_array().is_some_and(|models| {
            models.iter().all(|m| {
                m["model"].as_str().is_some()
                    && m["efforts"].as_array().is_some_and(|efforts| {
                        !efforts.is_empty() && efforts.iter().all(Value::is_string)
                    })
            })
        })
        && catalog["opponents"].as_array().is_some_and(|opponents| {
            opponents.iter().all(|o| {
                o["id"].is_string()
                    && o["label"].is_string()
                    && o["ready"].is_boolean()
                    && (o["reason"].is_string() || o["reason"].is_null())
            })
        })
}

fn setup_available(registry: &Value, catalog: &Value) -> bool {
    valid_registry(registry)
        && rows(&registry["entrants"]).all(|entry| {
            rows(&catalog["models"]).any(|m| {
                m["model"] == entry["model"]
                    && rows(&m["efforts"]).any(|e| e == &entry["thinking"])
            })
        })
        && registry["training_opponents"]
            .as_array()
            .is_some_and(|opponents| {
                let limit = registry["iteration_limit"]
                    .as_u64()
                    .or(registry["training_cycles"].as_u64())
                    .unwrap_or(0);
                limit <= catalog["max_iterations"].as_u64().unwrap_or(0)
                    && opponents.len() as u64 <= limit.saturating_add(1)
                    && opponents.iter().all(|id| {
                        rows(&catalog["opponents"]).any(|o| &o["id"] == id && o["ready"] == true)
                    })
            })
}

fn admitted_hashes(state: &Value) -> Vec<String> {
    let mut list: Vec<(String, String)> = fields(&state["snapshots"])
        .filter(|(_, v)| v["admitted"].as_bool() == Some(true))
        .map(|(h, v)| {
            (
                h.clone(),
                v["created_at"].as_str().unwrap_or_default().to_owned(),
            )
        })
        .collect();
    list.sort_by(|a, b| a.1.cmp(&b.1).then_with(|| a.0.cmp(&b.0)));
    list.into_iter().map(|(h, _)| h).collect()
}

fn completed_panel_hashes(state: &Value, panel: &Value) -> HashSet<String> {
    let mut done = HashSet::new();
    for row in rows(&state["champion_history"]) {
        if row["challenger_complete"].as_bool() == Some(true)
            && let Some(hash) = row["candidate"].as_str()
        {
            done.insert(hash.to_owned());
        }
    }
    for row in rows(&panel["candidates"]) {
        let complete = row["complete"].as_bool() == Some(true)
            || (row["total"].as_u64().is_some_and(|t| t > 0) && row["played"] == row["total"]);
        if complete && let Some(hash) = row["hash"].as_str() {
            done.insert(hash.to_owned());
        }
    }
    done
}

fn nominated_hashes_for_lock(state: &Value, lock: &Value) -> Vec<String> {
    let nomination = lock["experiment"]["panel"]["nomination"]
        .as_str()
        .unwrap_or("all_admitted");
    let admitted = admitted_hashes(state);
    if nomination == "all_admitted" {
        return admitted;
    }
    let mut picked = Vec::new();
    for key in ["v0", "working_candidate"] {
        if let Some(h) = state[key].as_str()
            && admitted.iter().any(|a| a == h)
            && !picked.iter().any(|p| p == h)
        {
            picked.push(h.to_owned());
        }
    }
    picked
}

fn iterations_used(state: &Value) -> usize {
    rows(&state["events"])
        .filter(|e| {
            e["event"] == "model_request"
                && matches!(e["phase"].as_str(), Some("change" | "startup-repair"))
        })
        .count()
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(super) enum AuthorStage {
    NotStarted,
    Developing,
    NeedsSelection,
    ReadyForFreeze,
    DidNotQualify,
    Frozen,
}

impl AuthorStage {
    pub(super) fn label_ru(self) -> &'static str {
        match self {
            Self::NotStarted => "Не начата",
            Self::Developing => "Разработка",
            Self::NeedsSelection => "Требуется отбор",
            Self::ReadyForFreeze => "Готов к заморозке",
            Self::DidNotQualify => "Без допущенных версий",
            Self::Frozen => "Заморожен",
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(super) enum CostClass {
    LocalCheck,
    PaidLlm,
    Sc2Only,
    StateOnly,
}

impl CostClass {
    pub(super) fn badge_ru(self) -> &'static str {
        match self {
            Self::LocalCheck => "Локально · без LLM и SC2",
            Self::PaidLlm => "Платный запрос к модели (Pi)",
            Self::Sc2Only => "SC2 без LLM",
            Self::StateOnly => "Без LLM и без SC2",
        }
    }
}

#[derive(Clone, Debug)]
pub(super) struct ActionState {
    pub enabled: bool,
    pub cost: CostClass,
    pub scope: String,
    pub reason: Option<String>,
}

#[derive(Clone, Debug)]
pub(super) struct ActionMatrix {
    pub check: ActionState,
    pub develop: ActionState,
    pub select: ActionState,
    pub freeze: ActionState,
    pub play: ActionState,
}

#[derive(Clone, Debug)]
pub(super) struct ArmedDeveloperAction {
    pub action: Action,
    pub title: String,
    pub target_summary: String,
    pub scope_summary: String,
    pub cost: CostClass,
}

#[derive(Default)]
struct RepeatData {
    lock: Value,
    state: Value,
    panel: Value,
    schedule: Value,
    standing: Value,
    entrant_states: HashMap<String, Value>,
    entrant_panels: HashMap<String, Value>,
    activity: Option<activity::Activity>,
    errors: Vec<String>,
}

impl RepeatData {
    fn read(root: &Path, repeat: &Path, author: Option<&str>) -> Self {
        let mut data = Self::default();
        let verified = match verify_run_inside_runs_root(root, &root.join(repeat)) {
            Ok(path) => path,
            Err(e) => {
                data.errors.push(e);
                return data;
            }
        };
        let mut load = |rel: &Path| {
            let path = verified.join(rel);
            match verify_path_inside_run(&verified, &path) {
                Ok(path) => match read_json(&path) {
                    Ok(value) => value.unwrap_or_default(),
                    Err(e) => {
                        data.errors.push(e);
                        Value::Null
                    }
                },
                Err(e) if fs::symlink_metadata(&path).is_ok() => {
                    data.errors.push(e);
                    Value::Null
                }
                Err(_) => Value::Null,
            }
        };
        data.lock = load(Path::new(LOCK));
        data.schedule = load(Path::new(SCHEDULE));
        data.standing = load(Path::new(STANDING));

        let mut slot_names: Vec<String> = rows(&data.lock["experiment"]["registry"]["entrants"])
            .filter_map(|e| e["name"].as_str().map(str::to_owned))
            .collect();
        if let Some(a) = author
            && !slot_names.iter().any(|s| s == a)
        {
            slot_names.push(a.to_owned());
        }
        for slot in &slot_names {
            let entrant = PathBuf::from(format!("entrant-{slot}"));
            let st = load(&entrant.join(STATE));
            let pn = load(&entrant.join(PANEL));
            if st.is_object() {
                data.entrant_states.insert(slot.clone(), st);
            }
            if pn.is_object() {
                data.entrant_panels.insert(slot.clone(), pn);
            }
        }
        if let Some(author) = author {
            let entrant = PathBuf::from(format!("entrant-{author}"));
            data.state = data.entrant_states.get(author).cloned().unwrap_or(Value::Null);
            data.panel = data.entrant_panels.get(author).cloned().unwrap_or(Value::Null);
            data.activity = activity::Activity::read(&verified, &verified.join(entrant), &data.state);
        }
        data
    }

    fn compatible(&self, registry: &Value) -> bool {
        let locked = &self.lock["experiment"]["registry"];
        if self.lock["experiment"]["protocol_version"].as_u64() != Some(2)
            || !valid_registry(locked)
            || self.schedule["non_rating"].as_bool().unwrap_or(false)
            || !self.errors.is_empty()
        {
            return false;
        }
        for (locked, base) in rows(&locked["entrants"]).zip(rows(&registry["entrants"])) {
            if locked["name"] != base["name"] {
                return false;
            }
        }
        fields(locked).all(|(key, value)| {
            matches!(key.as_str(), "entrants" | "training_opponents" | "iteration_limit")
                || registry.get(key) == Some(value)
        }) && fields(registry).all(|(key, value)| {
            matches!(key.as_str(), "entrants" | "training_opponents" | "iteration_limit")
                || locked.get(key) == Some(value)
        })
    }

    fn author_display(&self, fallback_registry: Option<&Value>, slot: &str) -> String {
        if let Some(name) = self.schedule["player_names"][slot].as_str() {
            return name.to_owned();
        }
        let reg = self.lock["experiment"]["registry"]
            .as_object()
            .map(|_| &self.lock["experiment"]["registry"])
            .or(fallback_registry);
        if let Some(entry) = reg.and_then(|r| rows(&r["entrants"]).find(|e| e["name"] == slot)) {
            return format!("{} ({})", text(entry, "model"), text(entry, "thinking"));
        }
        if let Some(ref_opp) = self.lock["experiment"]["registry"]["reference_opponent"].as_object()
            && ref_opp.get("id").and_then(Value::as_str) == Some(slot)
        {
            return ref_opp
                .get("label")
                .and_then(Value::as_str)
                .unwrap_or(slot)
                .to_owned();
        }
        slot.to_owned()
    }

    fn author_short(&self, fallback_registry: Option<&Value>, slot: &str) -> String {
        let reg = self.lock["experiment"]["registry"]
            .as_object()
            .map(|_| &self.lock["experiment"]["registry"])
            .or(fallback_registry);
        if let Some(entry) = reg.and_then(|r| rows(&r["entrants"]).find(|e| e["name"] == slot)) {
            let model = text(entry, "model");
            let short = model.rsplit('/').next().unwrap_or(model);
            return format!("{short} ({})", text(entry, "thinking"));
        }
        slot.to_owned()
    }

    fn fixtures_per_candidate(&self) -> Option<usize> {
        if let Some(ids) = self.state["panel"]["fixture_ids"].as_array()
            && !ids.is_empty()
        {
            return Some(ids.len());
        }
        let panel = &self.lock["experiment"]["panel"];
        let opps = panel["opponents"].as_array()?.len();
        let seeds = panel["seeds"].as_array()?.len();
        let starts = panel["starts"].as_array()?.len();
        let total = opps * seeds * starts;
        (total > 0).then_some(total)
    }

    fn author_stage(&self, slot: &str) -> AuthorStage {
        if self.schedule.is_object() {
            return AuthorStage::Frozen;
        }
        let Some(state) = self.entrant_states.get(slot).filter(|s| s.is_object()) else {
            return AuthorStage::NotStarted;
        };
        if state["stop"].is_null() || state["pending"].is_object() {
            return AuthorStage::Developing;
        }
        let nominated = nominated_hashes_for_lock(state, &self.lock);
        if nominated.is_empty() {
            return AuthorStage::DidNotQualify;
        }
        let panel = self.entrant_panels.get(slot).unwrap_or(&Value::Null);
        let done = completed_panel_hashes(state, panel);
        let all_done = nominated.iter().all(|h| done.contains(h));
        if state["champion"].is_string() && all_done {
            AuthorStage::ReadyForFreeze
        } else {
            AuthorStage::NeedsSelection
        }
    }

    fn selection_pending_for(&self, slot: &str) -> (usize, usize) {
        let Some(state) = self.entrant_states.get(slot).filter(|s| s.is_object()) else {
            return (0, 0);
        };
        let nominated = nominated_hashes_for_lock(state, &self.lock);
        let panel = self.entrant_panels.get(slot).unwrap_or(&Value::Null);
        let done = completed_panel_hashes(state, panel);
        let remaining = nominated.iter().filter(|h| !done.contains(*h)).count();
        (remaining, nominated.len())
    }

    fn schedule_remaining(&self) -> (usize, usize) {
        let h2h_total = self.schedule["games"].as_array().map_or(0, Vec::len);
        let ref_total = self.schedule["reference_games"].as_array().map_or(0, Vec::len);
        let h2h_done = fields(&self.standing["fixtures"])
            .filter(|(_, r)| r["outcome"].is_string())
            .count();
        let ref_done = fields(&self.standing["reference_fixtures"])
            .filter(|(_, r)| r["outcome"].is_string())
            .count();
        let total = h2h_total + ref_total;
        let done = (h2h_done + ref_done).min(total);
        (total.saturating_sub(done), total)
    }

    fn is_fully_finished(&self) -> bool {
        self.standing["complete"].as_bool() == Some(true)
    }

    fn evaluate_actions(
        &self,
        base_registry: Option<&Value>,
        active_registry: Option<&Value>,
        setup_ready: bool,
        repeat: Option<&Path>,
        author: Option<&str>,
        busy: bool,
    ) -> ActionMatrix {
        let new_repeat = repeat.is_none();
        let compatible = base_registry.is_some_and(|reg| self.compatible(reg));
        let has_schedule = self.schedule.is_object();
        let configured = if new_repeat { setup_ready } else { compatible };
        let author_label = author.map(|a| self.author_display(active_registry, a));

        // 1. Check
        let check = {
            let reason = if busy {
                Some("Дождитесь завершения текущей команды.".to_owned())
            } else if author.is_none() {
                Some("Выберите автора.".to_owned())
            } else if !configured {
                Some(if new_repeat {
                    "Дождитесь загрузки каталога и выберите доступные модели, рассуждение и соперников.".to_owned()
                } else {
                    "Повтор открыт только для просмотра (несовместим с текущим реестром Developer v2).".to_owned()
                })
            } else {
                None
            };
            let scope = author_label
                .as_deref()
                .map_or_else(|| "Локальная проверка Pi".to_owned(), |a| format!("Проверка Pi для {a}"));
            ActionState {
                enabled: reason.is_none(),
                cost: CostClass::LocalCheck,
                scope,
                reason,
            }
        };

        // 2. Develop (paid LLM; strictly blocked when author already stopped!)
        let develop = {
            let author_state = author.and_then(|a| self.entrant_states.get(a));
            let author_stopped = author_state.is_some_and(|s| s["stop"].is_string());
            let reason = if busy {
                Some("Дождитесь завершения текущей команды.".to_owned())
            } else if author.is_none() {
                Some("Выберите автора.".to_owned())
            } else if !configured {
                Some(if new_repeat {
                    "Настройте обе модели, рассуждение и очередь готовых соперников.".to_owned()
                } else {
                    "Повтор доступен только для просмотра.".to_owned()
                })
            } else if has_schedule {
                Some("Состав уже заморожен; разработка закрыта.".to_owned())
            } else if author_stopped {
                let (rem, nom) = author.map_or((0, 0), |a| self.selection_pending_for(a));
                if rem > 0 || (nom > 0 && author_state.is_some_and(|s| s["champion"].is_null())) {
                    Some("Разработка этого автора завершена. Чтобы выбрать чемпиона без LLM, нажмите «Провести отбор».".to_owned())
                } else {
                    Some("Разработка этого автора уже завершена.".to_owned())
                }
            } else {
                None
            };
            let limit = active_registry
                .and_then(|r| r["iteration_limit"].as_u64().or(r["training_cycles"].as_u64()))
                .unwrap_or(0);
            let opp_count = active_registry
                .and_then(|r| r["training_opponents"].as_array())
                .map_or(1, Vec::len);
            let used = author_state.map_or(0, iterations_used);
            let scope = if new_repeat {
                format!(
                    "{} · лимит {limit} {} · {opp_count} {} в очереди (создаст новый повтор)",
                    author_label.as_deref().unwrap_or("автор"),
                    plural_ru(limit as usize, "итерация", "итерации", "итераций"),
                    plural_ru(opp_count, "соперник", "соперника", "соперников"),
                )
            } else {
                format!(
                    "{} · итераций использовано: {used} из {limit} · {opp_count} {} в очереди",
                    author_label.as_deref().unwrap_or("автор"),
                    plural_ru(opp_count, "соперник", "соперника", "соперников"),
                )
            };
            ActionState {
                enabled: reason.is_none(),
                cost: CostClass::PaidLlm,
                scope,
                reason,
            }
        };

        // 3. Select (judge-owned panel, SC2 without LLM)
        let select = {
            let author_state = author.and_then(|a| self.entrant_states.get(a));
            let (remaining_cands, total_nominated) =
                author.map_or((0, 0), |a| self.selection_pending_for(a));
            let missing_champion =
                total_nominated > 0 && author_state.is_some_and(|s| s["champion"].is_null());
            let needs_selection = remaining_cands > 0 || missing_champion;
            let fixtures_each = self.fixtures_per_candidate();
            let reason = if busy {
                Some("Дождитесь завершения текущей команды.".to_owned())
            } else if new_repeat {
                Some("Отбор доступен только для существующего повтора с допущенными версиями.".to_owned())
            } else if !compatible {
                Some("Повтор доступен только для просмотра.".to_owned())
            } else if has_schedule {
                Some("Состав уже заморожен; отбор закрыт.".to_owned())
            } else if author.is_none() {
                Some("Выберите автора.".to_owned())
            } else if author_state.is_none() {
                Some("У выбранного автора ещё нет сохранённых версий.".to_owned())
            } else if total_nominated == 0 {
                Some("Нет допущенных версий для отборочной панели.".to_owned())
            } else if !needs_selection {
                Some("Отбор для всех допущенных версий этого автора уже завершён.".to_owned())
            } else {
                None
            };
            let scope = if total_nominated > 0 {
                let cands_to_run = remaining_cands.max(usize::from(missing_champion));
                let panel_id = self.lock["experiment"]["panel"]["id"]
                    .as_str()
                    .unwrap_or("панель");
                if let Some(per_cand) = fixtures_each {
                    let max_games = cands_to_run * per_cand;
                    format!(
                        "{} · {} из {} {} · {panel_id} (до {max_games} {} SC2)",
                        author_label.as_deref().unwrap_or("автор"),
                        cands_to_run,
                        total_nominated,
                        plural_ru(total_nominated, "версии", "версий", "версий"),
                        plural_ru(max_games, "матча", "матчей", "матчей"),
                    )
                } else {
                    format!(
                        "{} · {} из {} допущенных версий · {panel_id}",
                        author_label.as_deref().unwrap_or("автор"),
                        cands_to_run,
                        total_nominated
                    )
                }
            } else {
                "Отборочная панель без LLM".to_owned()
            };
            ActionState {
                enabled: reason.is_none(),
                cost: CostClass::Sc2Only,
                scope,
                reason,
            }
        };

        // 4. Freeze (requires BOTH entrants finished & selected)
        let freeze = {
            let mut blockers = Vec::new();
            if let Some(reg) = active_registry {
                for entry in rows(&reg["entrants"]) {
                    let slot = text(entry, "name");
                    let disp = self.author_short(active_registry, slot);
                    match self.author_stage(slot) {
                        AuthorStage::NotStarted => {
                            blockers.push(format!("{disp}: разработка не начата"));
                        }
                        AuthorStage::Developing => {
                            blockers.push(format!("{disp}: разработка не завершена"));
                        }
                        AuthorStage::NeedsSelection => {
                            blockers.push(format!("{disp}: не завершён отбор чемпиона"));
                        }
                        AuthorStage::ReadyForFreeze
                        | AuthorStage::DidNotQualify
                        | AuthorStage::Frozen => {}
                    }
                }
            }
            let reason = if busy {
                Some("Дождитесь завершения текущей команды.".to_owned())
            } else if new_repeat {
                Some("Сначала проведите разработку и отбор в повторе.".to_owned())
            } else if !compatible {
                Some("Повтор доступен только для просмотра.".to_owned())
            } else if has_schedule {
                Some("Состав уже заморожен в schedule.json.".to_owned())
            } else if !blockers.is_empty() {
                Some(format!("Не готово к заморозке — {}.", blockers.join("; ")))
            } else {
                None
            };
            ActionState {
                enabled: reason.is_none(),
                cost: CostClass::StateOnly,
                scope: "Фиксирует чемпионов обоих авторов в schedule.json (без LLM и матчей)".to_owned(),
                reason,
            }
        };

        // 5. Play schedule (SC2 without LLM)
        let play = {
            let (rem, total) = self.schedule_remaining();
            let complete = self.is_fully_finished();
            let reason = if busy {
                Some("Дождитесь завершения текущей команды.".to_owned())
            } else if new_repeat {
                Some("Расписание появится после заморозки состава.".to_owned())
            } else if !compatible {
                Some("Повтор доступен только для просмотра.".to_owned())
            } else if !has_schedule {
                Some("Сначала заморозьте состав обоих авторов.".to_owned())
            } else if complete {
                Some("Все матчи расписания уже завершены.".to_owned())
            } else {
                None
            };
            let scope = if has_schedule {
                format!(
                    "Осталось {rem} из {total} {} лиги и эталона (SC2 без LLM)",
                    plural_ru(total, "матча", "матчей", "матчей")
                )
            } else {
                "Запуск замороженного расписания SC2 без LLM".to_owned()
            };
            ActionState {
                enabled: reason.is_none(),
                cost: CostClass::Sc2Only,
                scope,
                reason,
            }
        };

        ActionMatrix {
            check,
            develop,
            select,
            freeze,
            play,
        }
    }
}

fn list_repeats(root: &Path) -> Result<Vec<PathBuf>, String> {
    let runs = root.join("runs");
    let entries = match fs::read_dir(&runs) {
        Ok(entries) => entries,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(e) => return Err(format!("Не удалось прочитать runs/: {e}")),
    };
    let mut repeats: Vec<(SystemTime, PathBuf)> = Vec::new();
    for entry in entries {
        let entry = entry.map_err(|e| format!("Не удалось прочитать запись в runs/: {e}"))?;
        let path = entry.path();
        if entry.file_type().is_ok_and(|kind| kind.is_dir())
            && [LOCK, SCHEDULE, STANDING]
                .iter()
                .any(|name| path.join(name).is_file())
            && verify_run_inside_runs_root(root, &path).is_ok()
        {
            let mtime = entry
                .metadata()
                .and_then(|m| m.modified())
                .unwrap_or(SystemTime::UNIX_EPOCH);
            repeats.push((mtime, Path::new("runs").join(entry.file_name())));
        }
    }
    repeats.sort_by(|a, b| b.0.cmp(&a.0).then_with(|| a.1.cmp(&b.1)));
    Ok(repeats.into_iter().map(|(_, p)| p).collect())
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(super) enum Action {
    Catalog,
    Check,
    Develop,
    Select,
    Freeze,
    Play,
}

impl Action {
    fn cli(self) -> &'static str {
        match self {
            Self::Catalog => "setup",
            Self::Check => "check",
            Self::Develop => "develop",
            Self::Select => "select",
            Self::Freeze => "freeze",
            Self::Play => "play",
        }
    }

    pub(super) fn title_ru(self) -> &'static str {
        match self {
            Self::Catalog => "Загрузка каталога",
            Self::Check => "Проверить автора",
            Self::Develop => "Разрабатывать",
            Self::Select => "Провести отбор",
            Self::Freeze => "Заморозить состав",
            Self::Play => "Сыграть расписание",
        }
    }

    pub(super) fn requires_confirmation(self) -> bool {
        matches!(self, Self::Develop | Self::Select | Self::Freeze | Self::Play)
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum DeveloperTab {
    History,
    Matches,
    League,
}

enum Event {
    Line(bool, String),
    Done(io::Result<ExitStatus>),
}

struct Job {
    action: Action,
    target: String,
    receiver: Option<Receiver<Event>>,
    log: VecDeque<(bool, String)>,
    readiness: Option<Value>,
    outcome: Option<Result<ExitStatus, String>>,
    started: Instant,
}

impl Job {
    fn start(
        action: Action,
        target: String,
        root: &Path,
        args: &[String],
        ctx: egui::Context,
    ) -> Self {
        let mut command = build_python_command(root, args);
        if matches!(action, Action::Catalog | Action::Check | Action::Develop)
            && std::env::var_os("SC2_PI_AUTH_DIR").is_none()
            && let Some(home) = std::env::home_dir()
        {
            command.env("SC2_PI_AUTH_DIR", home.join(".pi").join("agent"));
        }
        let (tx, rx) = mpsc::channel();
        thread::spawn(move || {
            let result = command.spawn().and_then(|mut child| {
                let stdout = child.stdout.take().expect("piped stdout");
                let stderr = child.stderr.take().expect("piped stderr");
                thread::scope(|scope| {
                    let pump = |stderr, reader: &mut dyn BufRead| {
                        for line in reader.lines().map_while(Result::ok) {
                            if tx.send(Event::Line(stderr, redact_secrets(&line))).is_err() {
                                break;
                            }
                            ctx.request_repaint();
                        }
                    };
                    scope.spawn(move || pump(false, &mut BufReader::new(stdout)));
                    scope.spawn(move || pump(true, &mut BufReader::new(stderr)));
                    child.wait()
                })
            });
            let _ = tx.send(Event::Done(result));
            ctx.request_repaint();
        });
        Self {
            action,
            target,
            receiver: Some(rx),
            log: VecDeque::new(),
            readiness: None,
            outcome: None,
            started: Instant::now(),
        }
    }

    fn running(&self) -> bool {
        self.receiver.is_some()
    }

    fn update(&mut self) -> bool {
        let Some(rx) = &self.receiver else {
            return false;
        };
        loop {
            let result = match rx.try_recv() {
                Ok(Event::Line(stderr, line)) => {
                    if !stderr
                        && matches!(self.action, Action::Catalog | Action::Check)
                        && let Ok(report) = serde_json::from_str::<Value>(&line)
                        && (self.action == Action::Catalog
                            || rows(&report["results"])
                                .any(|r| r["name"].as_str() == Some(&self.target)))
                    {
                        self.readiness = Some(report);
                        continue;
                    }
                    if self.log.len() == 150 {
                        self.log.pop_front();
                    }
                    self.log.push_back((stderr, line));
                    continue;
                }
                Ok(Event::Done(result)) => {
                    result.map_err(|e| format!("Ошибка запуска или ожидания Python: {e}"))
                }
                Err(mpsc::TryRecvError::Empty) => return false,
                Err(mpsc::TryRecvError::Disconnected) => {
                    Err("Потеряна связь с процессом Python".to_owned())
                }
            };
            self.outcome = Some(result);
            self.receiver = None;
            return true;
        }
    }
}

/// Pure, side-effect-free command routing check & CLI argument builder (tested in isolation without launching SC2 or Pi).
fn build_developer_command_args(
    action: Action,
    author: Option<&str>,
    repeat_arg: Option<&Path>,
    effective_registry: &Value,
    data: &RepeatData,
    base_registry: &Value,
    setup_ready: bool,
) -> Result<(Vec<String>, String), String> {
    let matrix = data.evaluate_actions(
        Some(base_registry),
        Some(effective_registry),
        setup_ready,
        repeat_arg,
        author,
        false,
    );
    let gate = match action {
        Action::Check => &matrix.check,
        Action::Develop => &matrix.develop,
        Action::Select => &matrix.select,
        Action::Freeze => &matrix.freeze,
        Action::Play => &matrix.play,
        Action::Catalog => return Err("Каталог запускается отдельно".to_owned()),
    };
    if !gate.enabled {
        return Err(gate
            .reason
            .clone()
            .unwrap_or_else(|| "Действие сейчас недоступно.".to_owned()));
    }

    let mut args: Vec<String> = [
        "-X",
        "utf8",
        "-u",
        "-B",
        "-m",
        "tracks.developer.league_run",
        action.cli(),
    ]
    .into_iter()
    .map(str::to_owned)
    .collect();

    let target = if action == Action::Check {
        author.ok_or("Выберите автора")?.to_owned()
    } else {
        let repeat = repeat_arg.ok_or("Выберите существующий повтор")?;
        let t = repeat
            .to_str()
            .ok_or("Имя повтора не представимо в UTF-8")?
            .to_owned();
        args.push(t.clone());
        t
    };

    args.extend(["--registry".to_owned(), REGISTRY.to_owned()]);
    args.extend([
        "--setup-json".to_owned(),
        setup_override(effective_registry).to_string(),
    ]);
    if matches!(action, Action::Check | Action::Develop | Action::Select) {
        args.extend([
            "--entrant".to_owned(),
            author.ok_or("Выберите автора")?.to_owned(),
        ]);
    }
    if action == Action::Develop {
        args.extend([
            "--calibration".to_owned(),
            CALIBRATION.to_owned(),
            "--authorize-spend".to_owned(),
        ]);
    }
    Ok((args, target))
}

pub(crate) struct DeveloperApp {
    root: PathBuf,
    registry: Result<Value, String>,
    author: Option<String>,
    repeats: Result<Vec<PathBuf>, String>,
    repeat: Option<PathBuf>,
    repeat_picker: bool,
    setup: Value,
    model_search: [String; 2],
    training_race: String,
    opponent_search: String,
    catalog: Option<Result<Value, String>>,
    catalog_job: Option<Job>,
    data: RepeatData,
    last_refresh: Instant,
    job: Option<Job>,
    error: Option<String>,
    armed_action: Option<ArmedDeveloperAction>,
    active_tab: DeveloperTab,
    history_newest_first: bool,
    locked_settings_open: bool,
}

impl DeveloperApp {
    pub(crate) fn new(root: PathBuf) -> Self {
        let registry = read_registry(&root);
        let author = registry
            .as_ref()
            .ok()
            .and_then(|v| rows(&v["entrants"]).next())
            .map(|e| text(e, "name").to_owned());
        let setup = new_repeat_setup(registry.as_ref().cloned().unwrap_or_default());
        Self {
            repeats: list_repeats(&root),
            root,
            registry,
            author,
            repeat: None,
            repeat_picker: false,
            setup,
            model_search: Default::default(),
            training_race: "Terran".to_owned(),
            opponent_search: String::new(),
            catalog: None,
            catalog_job: None,
            data: RepeatData::default(),
            last_refresh: Instant::now(),
            job: None,
            error: None,
            armed_action: None,
            active_tab: DeveloperTab::History,
            history_newest_first: true,
            locked_settings_open: false,
        }
    }

    fn disarm(&mut self) {
        self.armed_action = None;
    }

    fn refresh_data(&mut self) {
        self.last_refresh = Instant::now();
        self.data = self
            .repeat
            .as_deref()
            .map_or_else(RepeatData::default, |repeat| {
                if !self.root.join(repeat).exists() {
                    RepeatData::default()
                } else {
                    RepeatData::read(&self.root, repeat, self.author.as_deref())
                }
            });
    }

    fn reload(&mut self, ctx: &egui::Context) {
        self.disarm();
        self.registry = read_registry(&self.root);
        self.repeats = list_repeats(&self.root);
        if let Ok(base) = &self.registry {
            let same_slots = rows(&base["entrants"])
                .map(|e| &e["name"])
                .eq(rows(&self.setup["entrants"]).map(|e| &e["name"]));
            let mut setup = base.clone();
            if same_slots {
                setup["entrants"] = self.setup["entrants"].clone();
                setup["training_opponents"] = self.setup["training_opponents"].clone();
                if let Some(limit) = self.setup.get("iteration_limit") {
                    setup["iteration_limit"] = limit.clone();
                }
            }
            self.setup = new_repeat_setup(setup);
        }
        self.load_catalog(ctx);
        if let Ok(registry) = &self.registry {
            let mut entrants = rows(&registry["entrants"]);
            if !entrants.any(|e| e["name"].as_str() == self.author.as_deref()) {
                self.author = rows(&registry["entrants"])
                    .next()
                    .map(|e| text(e, "name").to_owned());
            }
        } else {
            self.author = None;
        }
        self.refresh_data();
    }

    fn load_catalog(&mut self, ctx: &egui::Context) {
        self.catalog = None;
        let args = ["-X", "utf8", "-u", "-B", "-m", "tracks.developer.setup"].map(str::to_owned);
        self.catalog_job = Some(Job::start(
            Action::Catalog,
            "Каталог моделей и соперников".to_owned(),
            &self.root,
            &args,
            ctx.clone(),
        ));
    }

    fn active_registry(&self) -> Option<&Value> {
        if self.repeat.is_some() {
            self.data.lock["experiment"]["registry"]
                .as_object()
                .map(|_| &self.data.lock["experiment"]["registry"])
        } else {
            self.setup.as_object().map(|_| &self.setup)
        }
    }

    fn setup_ready(&self) -> bool {
        let Some(Ok(catalog)) = &self.catalog else {
            return false;
        };
        let Some(registry) = self.active_registry() else {
            return false;
        };
        setup_available(registry, catalog)
    }

    fn action_matrix(&self) -> ActionMatrix {
        self.data.evaluate_actions(
            self.registry.as_ref().ok(),
            self.active_registry(),
            self.setup_ready(),
            self.repeat.as_deref(),
            self.author.as_deref(),
            self.busy(),
        )
    }

    fn arm_or_run(&mut self, action: Action, state: &ActionState, ctx: &egui::Context) {
        if !state.enabled {
            return;
        }
        if !action.requires_confirmation() {
            self.disarm();
            self.error = self.start(action, ctx).err();
            return;
        }
        let repeat_label = self
            .repeat
            .as_deref()
            .and_then(Path::to_str)
            .unwrap_or("Новый повтор (папка создастся в runs/)")
            .to_owned();
        let target_summary = match action {
            Action::Develop | Action::Select => {
                let author_disp = self
                    .author
                    .as_deref()
                    .map(|a| self.data.author_display(self.active_registry(), a))
                    .unwrap_or_else(|| "—".to_owned());
                format!("{author_disp}  ·  {repeat_label}")
            }
            Action::Freeze | Action::Play => repeat_label,
            Action::Catalog | Action::Check => repeat_label,
        };
        self.armed_action = Some(ArmedDeveloperAction {
            action,
            title: action.title_ru().to_owned(),
            target_summary,
            scope_summary: state.scope.clone(),
            cost: state.cost,
        });
        self.error = None;
    }

    fn start(&mut self, action: Action, ctx: &egui::Context) -> Result<(), String> {
        let registry = read_registry(&self.root)?;
        if self.registry.as_ref().ok() != Some(&registry) {
            return Err(
                "Реестр изменился. Нажмите «Обновить с диска» и проверьте настройки.".to_owned(),
            );
        }
        let effective = self
            .active_registry()
            .ok_or("Не прочитаны настройки повтора")?
            .clone();

        // Re-read fresh repeat state from disk right before dispatching consequential actions.
        let mut fresh_data = if let Some(rep) = &self.repeat {
            let absolute = self.root.join(rep);
            if !absolute.exists() {
                return Err("Папка выбранного повтора больше недоступна".to_owned());
            }
            let verified = verify_run_inside_runs_root(&self.root, &absolute)?;
            let d = RepeatData::read(&self.root, rep, self.author.as_deref());
            if !d.compatible(&registry) {
                return Err("Повтор не соответствует текущему реестру Developer v2".to_owned());
            }
            if matches!(action, Action::Develop | Action::Select) {
                let name = self.author.as_deref().ok_or("Выберите автора")?;
                let entrant = verified.join(format!("entrant-{name}"));
                if fs::symlink_metadata(&entrant).is_ok()
                    && fs::canonicalize(&entrant).ok().as_ref() != Some(&entrant)
                {
                    return Err(format!("Каталог автора перенаправлен: {}", entrant.display()));
                }
            }
            d
        } else {
            RepeatData::default()
        };

        let repeat_for_cmd = match &self.repeat {
            Some(existing) => Some(existing.clone()),
            None if action == Action::Develop => {
                let runs = self.root.join("runs");
                if let Ok(metadata) = fs::symlink_metadata(&runs)
                    && (!metadata.is_dir()
                        || fs::canonicalize(&runs).ok()
                            != fs::canonicalize(&self.root).ok().map(|p| p.join("runs")))
                {
                    return Err("runs/ должен быть локальным каталогом проекта".to_owned());
                }
                let candidate =
                    Path::new("runs").join(format!("developer-{}", Uuid::new_v4().simple()));
                if fs::symlink_metadata(self.root.join(&candidate)).is_ok() {
                    return Err("Путь нового повтора уже занят".to_owned());
                }
                Some(candidate)
            }
            None => None,
        };

        // For brand-new repeat Develop, validate with repeat_arg=None first, then insert generated path.
        let (mut args, mut target) = build_developer_command_args(
            action,
            self.author.as_deref(),
            self.repeat.as_deref(),
            &effective,
            &fresh_data,
            &registry,
            self.setup_ready(),
        )?;

        if action != Action::Check && self.repeat.is_none() {
            let new_path = repeat_for_cmd.ok_or("Не удалось выделить папку повтора")?;
            let t = new_path
                .to_str()
                .ok_or("Имя повтора не представимо в UTF-8")?
                .to_owned();
            // Insert repeat path immediately after subcommand ("develop").
            args.insert(7, t.clone());
            target = t;
            self.repeat = Some(new_path);
        }

        let _ = &mut fresh_data;
        self.error = None;
        self.disarm();
        self.job = Some(Job::start(action, target, &self.root, &args, ctx.clone()));
        self.refresh_data();
        Ok(())
    }

    fn busy(&self) -> bool {
        self.job.as_ref().is_some_and(Job::running)
    }
}

#[path = "developer_view.rs"]
mod view;

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn base() -> Value {
        serde_json::from_str(include_str!("../../configs/developer-tournament.json")).unwrap()
    }

    fn kimi_repeat_data() -> (Value, RepeatData) {
        let mut locked_reg = base();
        locked_reg["entrants"][0]["model"] = json!("opencode-go/kimi-k3.1-pro");
        locked_reg["entrants"][0]["thinking"] = json!("low");
        locked_reg["iteration_limit"] = json!(10);
        locked_reg["training_opponents"] = json!(["blizzard-zerg-veryhard"]);

        let kimi_state = json!({
            "protocol_version": 2,
            "stop": "participant_stopped",
            "champion": null,
            "v0": "2ae36625290b",
            "working_candidate": "971819a2d3b6",
            "snapshots": {
                "4718ebce98b1": {"admitted": false, "created_at": "2026-11-25T09:25:01Z"},
                "2ae36625290b": {"admitted": true, "created_at": "2026-11-25T09:26:00Z"},
                "7caa3e77bfd9": {"admitted": true, "created_at": "2026-11-25T09:29:00Z"},
                "376e6f9ca59a": {"admitted": true, "created_at": "2026-11-25T09:32:00Z"},
                "f8fa9fff557b": {"admitted": true, "created_at": "2026-11-25T09:33:00Z"},
                "e739a3c07ab1": {"admitted": true, "created_at": "2026-11-25T09:35:00Z"},
                "780085b0e4ef": {"admitted": true, "created_at": "2026-11-25T09:37:00Z"},
                "971819a2d3b6": {"admitted": true, "created_at": "2026-11-25T09:40:00Z"}
            },
            "events": [
                {"event": "development_stopped", "at": "2026-11-25T09:41:31Z"}
            ]
        });

        let mut entrant_states = HashMap::new();
        entrant_states.insert("deepseek-flash".to_owned(), kimi_state.clone());

        let data = RepeatData {
            lock: json!({
                "protocol_version": 2,
                "experiment": {
                    "protocol_version": 2,
                    "registry": locked_reg,
                    "panel": {
                        "id": "belshir-panel-v2",
                        "nomination": "all_admitted",
                        "opponents": [{"id": "raider_pressure"}, {"id": "macro_defense"}],
                        "seeds": [1741, 1747],
                        "starts": [[114.5, 25.5], [29.5, 134.5]]
                    }
                }
            }),
            state: kimi_state,
            entrant_states,
            ..RepeatData::default()
        };
        (locked_reg, data)
    }

    #[test]
    fn new_queue_fits_iteration_budget_and_preserves_explicit_choices() {
        let mut registry = base();
        assert_eq!(
            new_repeat_setup(registry.clone())["training_opponents"],
            json!([
                "blizzard-terran-easy",
                "blizzard-zerg-easy",
                "blizzard-protoss-easy"
            ])
        );
        registry["iteration_limit"] = json!(0);
        assert_eq!(
            new_repeat_setup(registry.clone())["training_opponents"],
            json!(["blizzard-terran-easy"])
        );
        registry["training_opponents"] = json!(["sc2ai"]);
        assert_eq!(
            new_repeat_setup(registry)["training_opponents"],
            json!(["sc2ai"])
        );
    }

    #[test]
    fn custom_locked_choices_are_recovered_but_rule_drift_is_read_only() {
        let registry = base();
        let mut custom = registry.clone();
        custom["entrants"][0]["model"] = json!("provider/custom");
        custom["entrants"][1]["thinking"] = json!("high");
        custom["iteration_limit"] = json!(6);
        custom["training_opponents"] = json!(["blizzard-terran-hard", "trusted_pressure"]);
        let mut data = RepeatData {
            lock: json!({"experiment": {"protocol_version": 2, "registry": custom}}),
            ..RepeatData::default()
        };
        assert!(data.compatible(&registry));
        assert_eq!(
            setup_override(&data.lock["experiment"]["registry"])["entrants"][0]["model"],
            "provider/custom"
        );
        assert_eq!(
            setup_override(&data.lock["experiment"]["registry"])["iteration_limit"],
            6
        );
        data.lock["experiment"]["registry"]["training_cycles"] = json!(10);
        assert!(!data.compatible(&registry));
        data.lock["experiment"]["registry"] = registry.clone();
        data.lock["experiment"]["protocol_version"] = json!(1);
        assert!(!data.compatible(&registry));
        data.lock["experiment"]["protocol_version"] = json!(2);
        data.lock["experiment"]["registry"]["entrants"][0]["name"] = json!("changed-slot");
        assert!(!data.compatible(&registry));
        data.lock["experiment"]["registry"] = registry.clone();
        data.schedule = json!({"non_rating": true});
        assert!(!data.compatible(&registry));
        data.schedule = Value::Null;
        data.errors.push("unsafe artifact path".to_owned());
        assert!(!data.compatible(&registry));
    }

    #[test]
    fn old_lock_override_does_not_invent_training_settings() {
        let mut registry = base();
        registry.as_object_mut().unwrap().remove("training_opponents");
        assert!(setup_override(&registry).get("training_opponents").is_none());
        assert_eq!(setup_override(&registry)["entrants"], registry["entrants"]);
    }

    #[test]
    fn new_setup_checks_both_models_efforts_and_training_order() {
        let mut registry = base();
        registry["entrants"][0]["model"] = json!("p/first");
        registry["entrants"][1]["model"] = json!("p/second");
        registry["entrants"][0]["thinking"] = json!("low");
        registry["entrants"][1]["thinking"] = json!("high");
        registry["training_opponents"] = json!(["second", "first"]);
        let mut catalog = json!({
            "max_iterations": 10,
            "models": [{"model": "p/first", "efforts": ["low"]}, {"model": "p/second", "efforts": ["high"]}],
            "opponents": [
                {"id": "first", "label": "Первый", "ready": true, "reason": ""},
                {"id": "second", "label": "Второй", "ready": true, "reason": ""}
            ]
        });
        assert!(valid_catalog(&catalog));
        assert!(setup_available(&registry, &catalog));
        assert_eq!(
            setup_override(&registry)["training_opponents"],
            json!(["second", "first"])
        );
        registry["entrants"][1]["thinking"] = json!("low");
        assert!(!setup_available(&registry, &catalog));
        registry["entrants"][1]["thinking"] = json!("high");
        catalog["opponents"][1]["ready"] = json!(false);
        assert!(!setup_available(&registry, &catalog));
        catalog["opponents"][1]["ready"] = json!(true);
        registry["training_opponents"] = json!([]);
        assert!(!setup_available(&registry, &catalog));
        registry["training_opponents"] = json!(["first", "first"]);
        assert!(!setup_available(&registry, &catalog));
        catalog["opponents"].as_array_mut().unwrap().push(json!({
            "id": "third", "label": "Третий", "ready": true, "reason": ""
        }));
        registry["training_cycles"] = json!(1);
        registry["training_opponents"] = json!(["first", "second", "third"]);
        assert!(!setup_available(&registry, &catalog));
    }

    #[test]
    fn malformed_catalog_is_not_accepted() {
        assert!(!valid_catalog(
            &json!({"models": [{"model": "p/m", "efforts": []}], "opponents": []})
        ));
        assert!(!valid_catalog(
            &json!({"models": [], "opponents": [{"id": "x"}]})
        ));
    }

    #[test]
    fn stopped_kimi_blocks_develop_and_freeze_but_routes_select_without_spend() {
        let base_reg = base();
        let (locked_reg, data) = kimi_repeat_data();
        let repeat = Path::new("runs/kimi-k31-pro-low-zerg-vh-c348cf17");

        // Display name uses real model from lock, never raw slot ID.
        assert_eq!(
            data.author_display(Some(&locked_reg), "deepseek-flash"),
            "opencode-go/kimi-k3.1-pro (low)"
        );

        let matrix = data.evaluate_actions(
            Some(&base_reg),
            Some(&locked_reg),
            true,
            Some(repeat),
            Some("deepseek-flash"),
            false,
        );
        assert!(matrix.check.enabled);
        assert!(!matrix.develop.enabled, "stopped author must never allow Develop");
        assert!(matrix.select.enabled, "stopped Kimi with 7 admitted and no champion must allow Select");
        assert!(matrix.select.scope.contains("до 56"));
        assert!(!matrix.freeze.enabled, "Freeze must stay blocked until both authors finish selection");
        assert!(!matrix.play.enabled);

        // Defense-in-depth: command builder refuses Develop on stopped Kimi.
        let dev_res = build_developer_command_args(
            Action::Develop,
            Some("deepseek-flash"),
            Some(repeat),
            &locked_reg,
            &data,
            &base_reg,
            true,
        );
        assert!(dev_res.is_err());

        // Select routes cleanly WITHOUT --authorize-spend.
        let (sel_args, sel_target) = build_developer_command_args(
            Action::Select,
            Some("deepseek-flash"),
            Some(repeat),
            &locked_reg,
            &data,
            &base_reg,
            true,
        )
        .unwrap();
        assert_eq!(sel_target, repeat.to_str().unwrap());
        assert!(sel_args.contains(&"select".to_owned()));
        assert!(sel_args.contains(&"--entrant".to_owned()));
        assert!(sel_args.contains(&"deepseek-flash".to_owned()));
        assert!(!sel_args.contains(&"--authorize-spend".to_owned()));

        // Author 2 (not started) allows Develop and blocks Select.
        let m2 = data.evaluate_actions(
            Some(&base_reg),
            Some(&locked_reg),
            true,
            Some(repeat),
            Some("gpt-6-2-sol-low"),
            false,
        );
        assert!(m2.develop.enabled);
        assert!(!m2.select.enabled);
        assert!(!m2.freeze.enabled);
    }

    #[test]
    fn freeze_and_play_unlock_only_when_both_authors_complete_selection() {
        let base_reg = base();
        let (locked_reg, mut data) = kimi_repeat_data();
        let repeat = Path::new("runs/kimi-k31-pro-low-zerg-vh-c348cf17");

        // Mark both authors stopped with complete panel selection & champions.
        let done_state = json!({
            "protocol_version": 2,
            "stop": "participant_stopped",
            "champion": "aaa",
            "snapshots": {"aaa": {"admitted": true, "created_at": "2026-11-25T09:26:00Z"}},
            "champion_history": [{"candidate": "aaa", "challenger_complete": true}]
        });
        data.entrant_states.insert("deepseek-flash".to_owned(), done_state.clone());
        data.entrant_states.insert("gpt-6-2-sol-low".to_owned(), done_state);

        let matrix = data.evaluate_actions(
            Some(&base_reg),
            Some(&locked_reg),
            true,
            Some(repeat),
            Some("deepseek-flash"),
            false,
        );
        assert!(!matrix.develop.enabled);
        assert!(!matrix.select.enabled);
        assert!(matrix.freeze.enabled);
        assert!(!matrix.play.enabled);

        let (freeze_args, _) = build_developer_command_args(
            Action::Freeze,
            Some("deepseek-flash"),
            Some(repeat),
            &locked_reg,
            &data,
            &base_reg,
            true,
        )
        .unwrap();
        assert!(freeze_args.contains(&"freeze".to_owned()));
        assert!(!freeze_args.contains(&"--authorize-spend".to_owned()));

        // After schedule.json is frozen, Freeze closes and Play opens.
        data.schedule = json!({"games": [{"id": "g1"}], "reference_games": [{"id": "r1"}]});
        let m_frozen = data.evaluate_actions(
            Some(&base_reg),
            Some(&locked_reg),
            true,
            Some(repeat),
            Some("deepseek-flash"),
            false,
        );
        assert!(!m_frozen.freeze.enabled);
        assert!(m_frozen.play.enabled);
        assert!(m_frozen.play.scope.contains("2 из 2"));

        // Once standing.complete == true, Play also closes.
        data.standing = json!({"complete": true});
        let m_done = data.evaluate_actions(
            Some(&base_reg),
            Some(&locked_reg),
            true,
            Some(repeat),
            Some("deepseek-flash"),
            false,
        );
        assert!(!m_done.play.enabled);
    }

    #[test]
    fn consequential_actions_require_confirmation_while_local_check_does_not() {
        assert!(!Action::Check.requires_confirmation());
        assert!(Action::Develop.requires_confirmation());
        assert!(Action::Select.requires_confirmation());
        assert!(Action::Freeze.requires_confirmation());
        assert!(Action::Play.requires_confirmation());
    }
}
