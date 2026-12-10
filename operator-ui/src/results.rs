use crate::models::{MatchEntry, RunReport};
use serde_json::Value;
use crate::cli::redact_secrets;
use std::fs;
use std::path::{Path, PathBuf};

/// Verifies that `candidate` exists and its canonical path stays strictly inside `run_dir`.
/// Prevents path traversal (`..`, absolute escape, or symlink escape) for report/replay buttons.
pub fn verify_path_inside_run(run_dir: &Path, candidate: &Path) -> Result<PathBuf, String> {
    let canon_run = fs::canonicalize(run_dir)
        .map_err(|e| format!("Папка запуска недоступна ({}): {e}", run_dir.display()))?;
    let resolved = if candidate.is_absolute() {
        candidate.to_path_buf()
    } else {
        canon_run.join(candidate)
    };
    let canon_target = fs::canonicalize(&resolved)
        .map_err(|e| format!("Файл недоступен ({}): {e}", resolved.display()))?;

    if !canon_target.starts_with(&canon_run) {
        return Err(format!(
            "Доступ запрещён: путь выходит за пределы папки запуска ({})",
            canon_run.display()
        ));
    }
    Ok(canon_target)
}

/// Verifies that `run_dir` exists and stays strictly inside `<project_root>/runs`.
pub fn verify_run_inside_runs_root(project_root: &Path, run_dir: &Path) -> Result<PathBuf, String> {
    let runs_root = project_root.join("runs");
    let canon_project = fs::canonicalize(project_root)
        .map_err(|e| format!("Корень проекта недоступен: {e}"))?;
    let canon_runs = fs::canonicalize(&runs_root)
        .map_err(|e| format!("Папка runs недоступна ({}): {e}", runs_root.display()))?;
    let canon_run = fs::canonicalize(run_dir)
        .map_err(|e| format!("Папка запуска недоступна ({}): {e}", run_dir.display()))?;
    if canon_runs != canon_project.join("runs") || !canon_run.starts_with(&canon_runs) || canon_run == canon_runs {
        return Err(format!(
            "Доступ запрещён: папка запуска должна находиться внутри {}",
            canon_runs.display()
        ));
    }
    Ok(canon_run)
}

/// Reads the official root report once; per-match files would double-count series outcomes.
pub fn inspect_run_directory(
    project_root: &Path,
    run_dir: &Path,
    stdout_lines: &[String],
    cli_exit_code: Option<i32>,
    cli_error: Option<&str>,
) -> RunReport {
    let mut report = RunReport::default();
    let verified_run = verify_run_inside_runs_root(project_root, run_dir).ok();
    let artifact = verified_run.as_deref()
        .and_then(|dir| verify_path_inside_run(dir, Path::new("result.json")).ok())
        .filter(|path| path.is_file())
        .and_then(|path| fs::read_to_string(path).ok())
        .and_then(|raw| serde_json::from_str::<Value>(&redact_secrets(&raw)).ok())
        .or_else(|| parse_last_json_object(stdout_lines));

    if let Some(artifact) = artifact.as_ref() {
        let status = artifact["status"].as_str();
        let series = artifact["schema_version"].as_str() == Some("season_series.v1");
        if series {
            let overall = &artifact["overall"];
            if let (Some(wins), Some(draws), Some(losses)) =
                (overall["wins"].as_u64(), overall["draws"].as_u64(), overall["losses"].as_u64())
            {
                report.wins = wins as usize;
                report.draws = draws as usize;
                report.losses = losses as usize;
                report.has_structured_results = true;
            }
            if let Some(matches) = artifact["matches"].as_array() {
                for item in matches {
                    record_match(project_root, verified_run.as_deref(), item, &mut report);
                }
            }
            if let Some(reason) = artifact["reason"].as_str().filter(|_| status != Some("completed")) {
                report.errors.push(reason.to_owned());
            }
        } else if status.is_some() {
            if matches!(status, Some("completed" | "participant_error")) {
                match artifact["outcome"].as_str() {
                    Some("win") => report.wins = 1,
                    Some("draw") => report.draws = 1,
                    Some("loss") => report.losses = 1,
                    _ => {}
                }
                report.has_structured_results = report.wins + report.draws + report.losses > 0;
            }
            record_match(project_root, verified_run.as_deref(), artifact, &mut report);
        }
    }

    report.error_count = report.errors.len();
    if let Some(error) = cli_error {
        if report.errors.is_empty() {
            report.error_count = 1;
        }
        report.errors.push(error.to_owned());
    } else if let Some(code) = cli_exit_code.filter(|&code| code != 0 && report.errors.is_empty()) {
        report.error_count = 1;
        report.errors.push(format!("CLI завершился с кодом выхода {code}"));
    }
    report
}

fn parse_last_json_object(stdout_lines: &[String]) -> Option<Value> {
    stdout_lines.iter().rev()
        .filter(|line| line.trim_start().starts_with('{'))
        .filter_map(|line| serde_json::from_str::<Value>(line).ok())
        .find(|value| matches!(value["schema_version"].as_str(), Some("season_play.v1" | "season_series.v1")))
}

fn record_match(project_root: &Path, run_dir: Option<&Path>, val: &Value, report: &mut RunReport) {
    let text = |key: &str| val[key].as_str().map(str::to_owned);
    let id = text("match_id")
        .or_else(|| text("opponent_id"))
        .unwrap_or_else(|| "Матч".to_owned());
    let opponent = text("opponent_label")
        .or_else(|| val["opponent"]["label"].as_str().map(str::to_owned))
        .or_else(|| text("opponent"));
    let status = text("status");
    let reason = text("reason");
    if let Some(st) = status.as_deref().filter(|&st| !matches!(st, "completed" | "not_started")) {
        report.errors.push(match &reason {
            Some(reason) => format!("{}: {st} — {reason}", opponent.as_deref().unwrap_or(&id)),
            None => format!("{}: {st}", opponent.as_deref().unwrap_or(&id)),
        });
    }

    if let (Some(run_dir), Some(link)) = (run_dir, val["replay"].as_str()) {
        let link = Path::new(link);
        let candidate = if link.starts_with("runs") { project_root.join(link) } else { run_dir.join(link) };
        if let Ok(path) = verify_path_inside_run(run_dir, &candidate)
            && is_replay(&path)
            && !report.replays.contains(&path)
        {
            report.replays.push(path);
        }
    }

    report.matches.push(MatchEntry {
        id,
        opponent,
        outcome: text("outcome"),
        status,
        reason,
        game_loop: val["game_loop"].as_u64(),
    });
}

pub fn is_replay(path: &Path) -> bool {
    path.extension()
        .is_some_and(|extension| extension.eq_ignore_ascii_case("SC2Replay"))
        && path.is_file()
}

/// Formats a verified replay path cleanly for UI display: relative to `run_dir` when possible,
/// and never showing Windows `\\?\` verbatim prefixes.
pub fn display_replay_path(run_dir: &Path, replay_path: &Path) -> String {
    let strip = |p: &Path| -> PathBuf {
        let s = p.to_string_lossy();
        if let Some(rest) = s.strip_prefix(r"\\?\") {
            PathBuf::from(rest)
        } else {
            p.to_path_buf()
        }
    };
    let clean_replay = strip(replay_path);
    let clean_run = fs::canonicalize(run_dir)
        .map(|p| strip(&p))
        .unwrap_or_else(|_| strip(run_dir));
    if let Ok(rel) = clean_replay.strip_prefix(&clean_run) {
        return rel.to_string_lossy().replace('\\', "/");
    }
    clean_replay.to_string_lossy().replace('\\', "/")
}

pub fn is_commander_journal_name(name: &str) -> bool {
    name.strip_prefix("commander-player-")
        .and_then(|rest| rest.strip_suffix(".jsonl"))
        .and_then(|num| num.parse::<u64>().ok())
        .is_some()
}

/// Checks whether a verified run directory contains at least one `commander-player-*.jsonl` log
/// (without following symlinks/junctions outside `run_dir`).
pub fn has_commander_journal(run_dir: &Path) -> bool {
    fn walk(run: &Path, dir: &Path, depth: usize) -> bool {
        if depth > 3 {
            return false;
        }
        let Ok(entries) = fs::read_dir(dir) else {
            return false;
        };
        for entry in entries.flatten() {
            let Ok(kind) = entry.file_type() else {
                continue;
            };
            let path = entry.path();
            if kind.is_file() {
                if entry
                    .file_name()
                    .to_str()
                    .is_some_and(is_commander_journal_name)
                {
                    return true;
                }
            } else if kind.is_dir()
                && verify_path_inside_run(run, &path).is_ok_and(|verified| verified == path)
                && walk(run, &path, depth + 1)
            {
                return true;
            }
        }
        false
    }
    let Ok(canon) = fs::canonicalize(run_dir) else {
        return false;
    };
    walk(&canon, &canon, 0)
}

#[derive(Debug, Clone)]
pub struct CommanderRunInfo {
    pub path: PathBuf,
    pub name: String,
    pub has_journal: bool,
    pub summary_hint: Option<String>,
}

fn is_developer_run(dir: &Path) -> bool {
    ["league-lock.json", "schedule.json", "standing.json", "developer-state.json"]
        .iter()
        .any(|f| dir.join(f).is_file())
}

fn read_result_summary(dir: &Path) -> (bool, bool, Option<String>) {
    let result_path = dir.join("result.json");
    if !result_path.is_file() {
        return (false, false, None);
    }
    let Ok(raw) = fs::read_to_string(&result_path) else {
        return (true, false, None);
    };
    let Ok(val) = serde_json::from_str::<Value>(&raw) else {
        return (true, false, None);
    };
    let is_season_schema = matches!(
        val["schema_version"].as_str(),
        Some("season_play.v1" | "season_series.v1")
    );
    let hint = if val["schema_version"].as_str() == Some("season_series.v1") {
        let ov = &val["overall"];
        if let (Some(w), Some(d), Some(l)) = (
            ov["wins"].as_u64(),
            ov["draws"].as_u64(),
            ov["losses"].as_u64(),
        ) {
            Some(format!("Серия {w}/{d}/{l}"))
        } else {
            val["status"].as_str().map(str::to_owned)
        }
    } else {
        let outcome = val["outcome"].as_str().map(|o| match o {
            "win" => "Победа",
            "draw" => "Ничья",
            "loss" => "Поражение",
            other => other,
        });
        let opponent = val["opponent_label"]
            .as_str()
            .or_else(|| val["opponent"]["label"].as_str())
            .or_else(|| {
                val["replay_players"]
                    .as_array()
                    .and_then(|arr| arr.iter().find(|p| p["side"] == "b"))
                    .and_then(|p| p["player_name"].as_str())
            });
        match (outcome, opponent) {
            (Some(o), Some(opp)) => Some(format!("{o} · {opp}")),
            (Some(o), None) => Some(o.to_owned()),
            (None, Some(opp)) => Some(opp.to_owned()),
            (None, None) => val["status"].as_str().map(str::to_owned),
        }
    };
    (true, is_season_schema, hint)
}

/// Lists real Commander runs inside `<project_root>/runs/` (excluding Developer repeats and
/// unrelated replay/probe folders), sorted newest-first by modification time.
pub fn list_commander_runs(project_root: &Path) -> Result<Vec<CommanderRunInfo>, String> {
    let dir = project_root.join("runs");
    if !dir.try_exists().map_err(|e| e.to_string())? {
        return Ok(Vec::new());
    }
    let project = fs::canonicalize(project_root).map_err(|e| e.to_string())?;
    if fs::canonicalize(&dir).map_err(|e| e.to_string())? != project.join("runs") {
        return Err("Доступ запрещён: путь runs выходит за пределы проекта.".into());
    }
    let mut found: Vec<(std::time::SystemTime, CommanderRunInfo)> = Vec::new();
    for entry in fs::read_dir(&dir).map_err(|e| e.to_string())? {
        let entry = entry.map_err(|e| e.to_string())?;
        if !entry.file_type().is_ok_and(|k| k.is_dir()) {
            continue;
        }
        let path = entry.path();
        if verify_run_inside_runs_root(project_root, &path).is_err() || is_developer_run(&path) {
            continue;
        }
        let has_journal = has_commander_journal(&path);
        let (_, is_season_schema, summary_hint) = read_result_summary(&path);
        if !has_journal && !is_season_schema {
            continue;
        }
        let mtime = entry
            .metadata()
            .and_then(|m| m.modified())
            .unwrap_or(std::time::SystemTime::UNIX_EPOCH);
        let name = entry.file_name().to_string_lossy().into_owned();
        found.push((
            mtime,
            CommanderRunInfo {
                path,
                name,
                has_journal,
                summary_hint,
            },
        ));
    }
    found.sort_by(|a, b| b.0.cmp(&a.0).then_with(|| a.1.name.cmp(&b.1.name)));
    Ok(found.into_iter().map(|(_, info)| info).collect())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn make_temp_dir(tag: &str) -> PathBuf {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!("sc2-op-ui-test-{tag}-{nanos}"));
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn blocks_path_traversal_outside_run_dir() {
        let base = make_temp_dir("traversal");
        let run_dir = base.join("run-1");
        let outside_file = base.join("secret.txt");
        fs::create_dir_all(&run_dir).unwrap();
        fs::write(&outside_file, "secret").unwrap();

        let inside_file = run_dir.join("match.SC2Replay");
        fs::write(&inside_file, "replay-bytes").unwrap();

        assert!(verify_path_inside_run(&run_dir, &inside_file).is_ok());
        assert!(verify_path_inside_run(&run_dir, Path::new("match.SC2Replay")).is_ok());
        assert!(verify_path_inside_run(&run_dir, Path::new("../secret.txt")).is_err());
        assert!(verify_path_inside_run(&run_dir, &outside_file).is_err());

        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn series_uses_official_totals_and_in_run_replay_only() {
        let base = make_temp_dir("series");
        let run_dir = base.join("runs/run-2");
        let match_dir = run_dir.join("matches/001");
        fs::create_dir_all(&match_dir).unwrap();
        let real_replay = match_dir.join("match.SC2Replay");
        fs::write(&real_replay, "real").unwrap();
        fs::write(base.join("outside.SC2Replay"), "outside").unwrap();

        let result_json = serde_json::json!({
            "schema_version": "season_series.v1",
            "status": "incomplete",
            "overall": {"wins": 1, "draws": 0, "losses": 0},
            "matches": [
                {"opponent_id": "first", "status": "completed", "outcome": "win", "replay": "runs/run-2/matches/001/match.SC2Replay"},
                {"opponent_id": "second", "status": "arena_error", "outcome": null, "replay": "../../outside.SC2Replay"}
            ]
        });
        fs::write(run_dir.join("result.json"), result_json.to_string()).unwrap();
        fs::write(
            match_dir.join("result.json"),
            r#"{"match_id":"first","status":"completed","outcome":"win","replay":"match.SC2Replay"}"#,
        )
        .unwrap();

        let report = inspect_run_directory(&base, &run_dir, &[], Some(1), None);
        assert_eq!(
            (report.wins, report.draws, report.losses, report.error_count),
            (1, 0, 0, 1)
        );
        assert_eq!(report.matches.len(), 2);
        assert_eq!(report.replays, [fs::canonicalize(&real_replay).unwrap()]);
        assert_eq!(
            display_replay_path(&run_dir, &report.replays[0]),
            "matches/001/match.SC2Replay"
        );
        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn commander_run_listing_excludes_developer_and_probe_folders() {
        let base = make_temp_dir("cmd-filter");
        let runs = base.join("runs");
        fs::create_dir_all(runs.join("dev-repeat")).unwrap();
        fs::write(runs.join("dev-repeat/league-lock.json"), "{}").unwrap();

        fs::create_dir_all(runs.join("replay-probe-1")).unwrap();
        fs::write(
            runs.join("replay-probe-1/result.json"),
            r#"{"status":"completed","outcome":"draw"}"#,
        )
        .unwrap();

        fs::create_dir_all(runs.join("cmd-with-journal")).unwrap();
        fs::write(runs.join("cmd-with-journal/commander-player-1.jsonl"), "{}\n").unwrap();
        fs::write(
            runs.join("cmd-with-journal/result.json"),
            r#"{"status":"completed","outcome":"win"}"#,
        )
        .unwrap();

        fs::create_dir_all(runs.join("season-play-1")).unwrap();
        fs::write(
            runs.join("season-play-1/result.json"),
            r#"{"schema_version":"season_play.v1","status":"completed","outcome":"loss","opponent_label":"WickedBot"}"#,
        )
        .unwrap();

        let list = list_commander_runs(&base).unwrap();
        let names: Vec<&str> = list.iter().map(|r| r.name.as_str()).collect();
        assert_eq!(names.len(), 2);
        assert!(names.contains(&"cmd-with-journal"));
        assert!(names.contains(&"season-play-1"));
        assert!(!names.contains(&"dev-repeat"));
        assert!(!names.contains(&"replay-probe-1"));

        let _ = fs::remove_dir_all(&base);
    }
}
