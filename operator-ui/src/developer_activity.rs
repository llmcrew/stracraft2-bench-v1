use super::*;
use crate::theme::{format_game_loop, localize_outcome, localize_status};
use std::collections::HashSet;
use std::io::{Read, Seek, SeekFrom};

// Read only complete records; SC2 may be appending the next observation during refresh.
fn last_record(root: &Path, path: &Path) -> Option<Value> {
    let mut file = fs::File::open(verify_path_inside_run(root, path).ok()?).ok()?;
    let size = file.metadata().ok()?.len();
    let len = size.min(8192);
    file.seek(SeekFrom::Start(size - len)).ok()?;
    let mut bytes = Vec::with_capacity(len as usize);
    file.take(len).read_to_end(&mut bytes).ok()?;
    bytes
        .split_inclusive(|&b| b == b'\n')
        .rev()
        .filter(|line| line.ends_with(b"\n"))
        .find_map(|line| serde_json::from_slice(line).ok())
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(super) enum ActivityKind {
    Training,
    Selection,
    WaitingModel,
    ModelError,
    Finished,
    Idle,
}

pub(super) struct Activity {
    pub kind: ActivityKind,
    pub is_live: bool,
    pub title: String,
    pub detail: String,
    pub at: Option<chrono::DateTime<chrono::FixedOffset>>,
}

pub(super) fn stop_reason(reason: &str) -> &str {
    match reason {
        "participant_stopped" => "Автор решил не менять бота дальше.",
        "iteration_limit" => "Достигнут лимит итераций.",
        "budget before v0" => "Лимит исчерпан до появления первой рабочей версии.",
        "configured cycle limit or protective budget reached" => "Достигнут лимит разработки.",
        "offline_snapshot_audit_imported" => "Импорт сохранённых версий завершён.",
        other => other,
    }
}

fn candidate_hashes(state: &Value) -> Vec<String> {
    let mut hashes = Vec::new();
    let mut seen = HashSet::new();
    let mut admitted: Vec<(&str, &str)> = fields(&state["snapshots"])
        .filter(|(_, v)| v["admitted"].as_bool() == Some(true))
        .map(|(h, v)| (h.as_str(), v["created_at"].as_str().unwrap_or("")))
        .collect();
    admitted.sort_by(|a, b| a.1.cmp(b.1).then_with(|| a.0.cmp(b.0)));
    for (hash, _) in admitted {
        if seen.insert(hash.to_owned()) {
            hashes.push(hash.to_owned());
        }
    }
    if let Some(wc) = state["working_candidate"].as_str()
        && seen.insert(wc.to_owned())
    {
        hashes.push(wc.to_owned());
    }
    hashes
}

fn fixture_ids_for(root: &Path, series: &Path, state: &Value) -> Vec<String> {
    if let Some(ids) = state["panel"]["fixture_ids"].as_array() {
        let list: Vec<String> = ids
            .iter()
            .filter_map(|v| v.as_str().map(str::to_owned))
            .collect();
        if !list.is_empty() {
            return list;
        }
    }
    let Ok(verified_series) = verify_path_inside_run(root, series) else {
        return Vec::new();
    };
    let Ok(entries) = fs::read_dir(&verified_series) else {
        return Vec::new();
    };
    let mut dirs: Vec<String> = entries
        .filter_map(Result::ok)
        .filter(|e| e.file_type().is_ok_and(|k| k.is_dir()))
        .filter_map(|e| e.file_name().into_string().ok())
        .collect();
    dirs.sort_unstable();
    dirs
}

struct PanelScanHit {
    in_progress: bool,
    timestamp: i64,
    activity: Activity,
}

fn scan_panel_activity(
    root: &Path,
    entrant: &Path,
    state: &Value,
    allow_finished_when_running: bool,
) -> Option<Activity> {
    let candidates = candidate_hashes(state);
    if candidates.is_empty() {
        return None;
    }
    let total_candidates = candidates.len();
    let mut best_live: Option<PanelScanHit> = None;
    let mut best_recent: Option<PanelScanHit> = None;

    for (cand_idx, hash) in candidates.iter().enumerate() {
        let series = entrant.join("panel").join(hash);
        let ids = fixture_ids_for(root, &series, state);
        if ids.is_empty() {
            continue;
        }
        for (i, id) in ids.iter().enumerate() {
            let slot = series.join(id);
            let Some(start) = last_record(root, &slot.join("attempts.jsonl")) else {
                continue;
            };
            let Some(game) = start["match_id"].as_str() else {
                continue;
            };
            let match_dir = slot.join(game);
            let has_result = verify_path_inside_run(root, &match_dir.join("result.json"))
                .is_ok_and(|p| p.is_file());
            let observation = last_record(root, &match_dir.join("events.jsonl"));
            let last = observation.as_ref().unwrap_or(&start);
            let finished_event = last["event"] == "match_finished";
            let in_progress = !has_result && !finished_event;
            if !in_progress && !allow_finished_when_running {
                continue;
            }
            let title = if total_candidates > 1 {
                format!(
                    "Отбор чемпиона · версия {} из {} · матч {} из {}",
                    cand_idx + 1,
                    total_candidates,
                    i + 1,
                    ids.len()
                )
            } else {
                format!("Отбор бота · матч {} из {}", i + 1, ids.len())
            };
            let mut detail = format!("{} · {} · попытка {}", hash_label(hash), id, start["attempt"]);
            if let Some(tick) = last["game_loop"].as_u64() {
                detail.push_str(&format!(" · игровое время {}", format_game_loop(Some(tick))));
            }
            if finished_event {
                detail.push_str(&format!(
                    " · {}: {}",
                    localize_status(text(last, "status")),
                    text(last, "reason")
                ));
            }
            let at = last["at"]
                .as_str()
                .and_then(|raw| chrono::DateTime::parse_from_rfc3339(raw).ok());
            let ts = at.map_or(0, |dt| dt.timestamp());
            let hit = PanelScanHit {
                in_progress,
                timestamp: ts,
                activity: Activity {
                    kind: ActivityKind::Selection,
                    is_live: in_progress,
                    title,
                    detail,
                    at,
                },
            };
            if hit.in_progress {
                if best_live.as_ref().is_none_or(|cur| hit.timestamp >= cur.timestamp) {
                    best_live = Some(hit);
                }
            } else if best_recent.as_ref().is_none_or(|cur| hit.timestamp >= cur.timestamp) {
                best_recent = Some(hit);
            }
        }
    }
    best_live.or(best_recent).map(|h| h.activity)
}

impl Activity {
    fn record(kind: ActivityKind, is_live: bool, title: String, detail: String, event: &Value) -> Self {
        Self {
            kind,
            is_live,
            title,
            detail,
            at: event["at"]
                .as_str()
                .and_then(|at| chrono::DateTime::parse_from_rfc3339(at).ok()),
        }
    }

    fn game(root: &Path, dir: &Path, title: String, mut detail: String, start: &Value) -> Self {
        let observation = last_record(root, &dir.join("events.jsonl"));
        let last = observation.as_ref().unwrap_or(start);
        if let Some(tick) = last["game_loop"].as_u64() {
            detail.push_str(&format!(" · игровое время {}", format_game_loop(Some(tick))));
        }
        let finished = last["event"] == "match_finished";
        if finished {
            detail.push_str(&format!(
                " · {}: {}",
                localize_status(text(last, "status")),
                text(last, "reason")
            ));
        }
        Self::record(ActivityKind::Training, !finished, title, detail, last)
    }

    pub fn read(root: &Path, entrant: &Path, state: &Value) -> Option<Self> {
        let last = rows(&state["events"]).next_back()?;
        let event = text(last, "event");

        // 1. Active training match always takes priority.
        if let Some(id) = state["pending"]["match_id"].as_str() {
            let opp = text(&state["pending"]["training_opponent"], "label");
            return Some(Self::game(
                root,
                &entrant.join(id),
                "Тренировочный матч".into(),
                format!("{opp} · {id}"),
                last,
            ));
        }

        // 2. Active selection panel match takes priority EVEN AFTER state["stop"] is set.
        let allow_finished_panel = state["stop"].is_null()
            && matches!(
                event,
                "panel_bound"
                    | "first_working_snapshot"
                    | "match_result"
                    | "panel_evaluated"
                    | "champion_updated"
            );
        if let Some(panel_activity) = scan_panel_activity(root, entrant, state, allow_finished_panel) {
            return Some(panel_activity);
        }

        // 3. Stopped development (no active training or panel match running right now).
        if let Some(stop) = state["stop"].as_str() {
            let end = rows(&state["events"])
                .rev()
                .find(|e| e["event"] == "development_stopped");
            let admitted = fields(&state["snapshots"])
                .filter(|(_, v)| v["admitted"].as_bool() == Some(true))
                .count();
            let mut detail = stop_reason(stop).to_owned();
            if admitted > 0 && state["champion"].is_null() {
                detail.push_str(" Чемпион ещё не выбран — требуется отбор.");
            }
            return Some(Self::record(
                ActivityKind::Finished,
                false,
                "Разработка завершена".into(),
                detail,
                end.unwrap_or(&Value::Null),
            ));
        }

        // 4. Other live or idle states during development.
        let (kind, is_live, title, detail) = match event {
            "model_request" => (
                ActivityKind::WaitingModel,
                true,
                format!("Запрос №{} отправлен в Pi", last["request"]),
                match text(last, "phase") {
                    "initial" => "Ожидается первая версия bot.py".into(),
                    "change" => {
                        "Отчёт тренировки передан. Ожидается решение: изменить код, вернуть версию или остановиться"
                            .into()
                    }
                    _ => "Ожидается ответ автора с исправлением".into(),
                },
            ),
            "model_response"
                if last["error"].is_string()
                    || last["exit_code"].as_i64().is_some_and(|c| c != 0) =>
            {
                (
                    ActivityKind::ModelError,
                    false,
                    "Ошибка запроса к модели".into(),
                    last["error"]
                        .as_str()
                        .unwrap_or("Проверьте вывод процесса Pi")
                        .into(),
                )
            }
            "model_response" => (
                ActivityKind::Idle,
                false,
                "Pi вернул ответ".into(),
                format!("Запрос №{}", last["request"]),
            ),
            "match_result" => {
                let (out_ru, _, _) = localize_outcome(text(last, "outcome"));
                (
                    ActivityKind::Idle,
                    false,
                    "Тренировка завершена".into(),
                    format!("{out_ru} · {}", text(last, "reason")),
                )
            }
            "champion_updated" => (
                ActivityKind::Selection,
                false,
                "Отбор завершён".into(),
                format!(
                    "Сыграно {} из {}",
                    last["challenger_played"], last["total_fixtures"]
                ),
            ),
            _ => (
                ActivityKind::Idle,
                false,
                "Последнее событие автора".into(),
                event.into(),
            ),
        };
        Some(Self::record(kind, is_live, title, detail, last))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn stopped_time_comes_from_stop_not_later_selection() {
        let mut state = json!({"stop":"participant_stopped","events":[
            {"event":"development_stopped","at":"2026-11-25T09:41:31Z"},
            {"event":"panel_evaluated","at":"2026-11-25T10:01:00Z"}
        ]});
        let read = |s: &Value| Activity::read(Path::new("."), Path::new("."), s).unwrap().at;
        assert_eq!(read(&state).unwrap().to_rfc3339(), "2026-11-25T09:41:31+00:00");
        state["events"].as_array_mut().unwrap().remove(0);
        assert!(read(&state).is_none());
    }

    #[test]
    fn panel_retry_shows_last_complete_observation_not_previous_training_result() {
        let root = std::env::temp_dir().join(Uuid::new_v4().to_string());
        let dir = root.join("panel/abc/f2/match-retry");
        fs::create_dir_all(&dir).unwrap();
        fs::write(
            dir.parent().unwrap().join("attempts.jsonl"),
            b"{\"attempt\":2,\"match_id\":\"match-retry\"}\n",
        )
        .unwrap();
        fs::write(
            dir.join("events.jsonl"),
            b"{\"event\":\"observation\",\"game_loop\":1344}\n{\"unfinished\":",
        )
        .unwrap();
        let state = json!({"events":[{"event":"match_result"}],"working_candidate":"abc","panel":{"fixture_ids":["f1","f2"]}});
        let status = Activity::read(&root, &root, &state).unwrap();
        assert_eq!(status.kind, ActivityKind::Selection);
        assert!(status.is_live);
        assert_eq!(status.title, "Отбор бота · матч 2 из 2");
        assert!(status.detail.contains("попытка 2 · игровое время 01:00"));
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn active_selection_after_stop_reports_live_match_for_non_working_admitted_snapshot() {
        let root = std::env::temp_dir().join(Uuid::new_v4().to_string());
        let dir = root.join("panel/aaa111222333/f1/match-sel-1");
        fs::create_dir_all(&dir).unwrap();
        fs::write(
            dir.parent().unwrap().join("attempts.jsonl"),
            b"{\"attempt\":1,\"match_id\":\"match-sel-1\",\"at\":\"2026-11-25T10:05:00Z\"}\n",
        )
        .unwrap();
        fs::write(
            dir.join("events.jsonl"),
            b"{\"event\":\"observation\",\"game_loop\":2688,\"at\":\"2026-11-25T10:06:00Z\"}\n",
        )
        .unwrap();
        let state = json!({
            "stop": "participant_stopped",
            "working_candidate": "bbb444555666",
            "champion": null,
            "snapshots": {
                "aaa111222333": {"admitted": true, "created_at": "2026-11-25T09:10:00Z"},
                "bbb444555666": {"admitted": true, "created_at": "2026-11-25T09:20:00Z"}
            },
            "panel": {"fixture_ids": ["f1", "f2"]},
            "events": [
                {"event": "development_stopped", "at": "2026-11-25T09:41:31Z"}
            ]
        });

        let status = Activity::read(&root, &root, &state).unwrap();
        assert_eq!(status.kind, ActivityKind::Selection);
        assert!(status.is_live);
        assert!(status.title.contains("Отбор чемпиона"));
        assert!(status.title.contains("матч 1 из 2"));
        assert!(status.detail.contains("aaa111222333"));
        assert!(status.detail.contains("02:00"));

        // Once the selection match completes, Activity returns to Finished with stop timestamp.
        fs::write(dir.join("result.json"), b"{\"status\":\"completed\"}").unwrap();
        let finished = Activity::read(&root, &root, &state).unwrap();
        assert_eq!(finished.kind, ActivityKind::Finished);
        assert!(!finished.is_live);
        assert_eq!(finished.at.unwrap().to_rfc3339(), "2026-11-25T09:41:31+00:00");
        fs::remove_dir_all(root).unwrap();
    }
}
