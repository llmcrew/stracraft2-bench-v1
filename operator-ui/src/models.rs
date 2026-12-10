use serde::Deserialize;
use std::collections::HashMap;
use std::path::PathBuf;

#[derive(Debug, Clone, Default, Deserialize, PartialEq, Eq)]
pub struct ParticipantStatus {
    pub ready: bool,
    #[serde(default)]
    pub reason: Option<String>,
    #[serde(default)]
    pub model: Option<String>,
    #[serde(default)]
    pub weights_revision: Option<String>,
}

impl ParticipantStatus {
    pub fn clean_reason(&self) -> Option<&str> {
        self.reason
            .as_deref()
            .map(str::trim)
            .filter(|s| !s.is_empty())
    }
}

#[derive(Debug, Clone, Deserialize)]
pub struct CatalogResponse {
    pub opponents: Vec<Opponent>,
    #[serde(default)]
    pub participant: Option<ParticipantStatus>,
}

#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub enum OpponentKind {
    Blizzard,
    OpenSource,
    Checkpoint,
    Human,
    Other(String),
}

impl OpponentKind {
    pub fn from_raw(raw: &str) -> Self {
        match raw.trim().to_ascii_lowercase().as_str() {
            "blizzard" => Self::Blizzard,
            "opensource" | "open_source" | "open-source" => Self::OpenSource,
            "checkpoint" | "checkpoints" => Self::Checkpoint,
            "human" => Self::Human,
            other => Self::Other(other.to_string()),
        }
    }

    pub fn group_title_ru(&self) -> &str {
        match self {
            Self::Blizzard => "Blizzard AI",
            Self::OpenSource => "Open-source боты",
            Self::Checkpoint => "Исторические веса LLM",
            Self::Human => "Ручная игра (человек)",
            Self::Other(s) => s.as_str(),
        }
    }

    pub fn is_human(&self) -> bool {
        matches!(self, Self::Human)
    }
}

#[derive(Debug, Clone, Deserialize)]
pub struct Opponent {
    pub id: String,
    pub label: String,
    pub kind: String,
    pub ready: bool,
    #[serde(default)]
    pub reason: Option<String>,
    #[serde(default)]
    pub difficulty: Option<String>,
    #[serde(default)]
    pub race: Option<String>,
}

impl Opponent {
    pub fn parsed_kind(&self) -> OpponentKind {
        OpponentKind::from_raw(&self.kind)
    }

    pub fn clean_reason(&self) -> Option<&str> {
        self.reason
            .as_deref()
            .map(str::trim)
            .filter(|s| !s.is_empty())
    }
}

#[derive(Debug, Clone, Default)]
pub struct BlizzardMatrix {
    pub difficulties: Vec<String>,
    pub races: Vec<String>,
    /// Matrix of `[difficulty_row][race_col] -> index in catalog.opponents`.
    pub cells: Vec<Vec<Option<usize>>>,
    /// Any `blizzard` opponents that could not be mapped to a unique `(difficulty, race)` cell.
    pub overflow: Vec<usize>,
}

impl BlizzardMatrix {
    /// Builds a dynamic difficulty x race matrix strictly from the live `blizzard` opponents returned by Python.
    pub fn from_opponents(opponents: &[Opponent], indices: &[usize]) -> Self {
        let mut difficulties: Vec<String> = Vec::new();
        let mut diff_map: HashMap<String, usize> = HashMap::new();
        let mut races: Vec<String> = Vec::new();
        let mut race_map: HashMap<String, usize> = HashMap::new();
        let mut placed: Vec<(usize, usize, usize)> = Vec::new();
        let mut overflow: Vec<usize> = Vec::new();

        for &idx in indices {
            let opp = &opponents[idx];
            if let Some((diff, race)) = infer_blizzard_axes(opp) {
                let r_idx = *diff_map.entry(diff.clone()).or_insert_with(|| {
                    let pos = difficulties.len();
                    difficulties.push(diff);
                    pos
                });
                let c_idx = *race_map.entry(race.clone()).or_insert_with(|| {
                    let pos = races.len();
                    races.push(race);
                    pos
                });
                placed.push((r_idx, c_idx, idx));
            } else {
                overflow.push(idx);
            }
        }

        let mut cells = vec![vec![None; races.len()]; difficulties.len()];
        for (r, c, idx) in placed {
            if cells[r][c].is_none() {
                cells[r][c] = Some(idx);
            } else {
                overflow.push(idx);
            }
        }

        Self {
            difficulties,
            races,
            cells,
            overflow,
        }
    }
}

fn infer_blizzard_axes(opp: &Opponent) -> Option<(String, String)> {
    if let (Some(diff), Some(race)) = (
        opp.difficulty.as_deref().map(str::trim).filter(|s| !s.is_empty()),
        opp.race.as_deref().map(str::trim).filter(|s| !s.is_empty()),
    ) {
        return Some((diff.to_string(), normalize_race_display(race)));
    }

    let source = if !opp.label.trim().is_empty() {
        opp.label.trim()
    } else {
        opp.id.trim()
    };

    let (race_label, matched_token) = detect_race(source)
        .or_else(|| detect_race(&opp.id))?;

    let mut diff = remove_token_case_insensitive(source, matched_token);
    if diff.trim().is_empty() {
        diff = remove_token_case_insensitive(&opp.id, matched_token);
    }

    // Strip common leading prefixes like "Blizzard" / "AI" and stray punctuation.
    let diff = clean_difficulty_label(&diff);
    if diff.is_empty() {
        None
    } else {
        Some((diff, race_label.to_string()))
    }
}

fn normalize_race_display(raw: &str) -> String {
    match raw.trim().to_ascii_lowercase().as_str() {
        "terran" | "терран" | "терраны" | "t" => "Терран".to_string(),
        "protoss" | "протосс" | "протоссы" | "p" => "Протосс".to_string(),
        "zerg" | "зерг" | "зерги" | "z" => "Зерг".to_string(),
        "random" | "случайная" | "рандом" | "r" => "Случайная".to_string(),
        _ => raw.trim().to_string(),
    }
}

fn detect_race(text: &str) -> Option<(&'static str, &'static str)> {
    let lower = text.to_lowercase();
    const CANDIDATES: &[(&str, &str)] = &[
        ("терраны", "Терран"),
        ("терран", "Терран"),
        ("terran", "Терран"),
        ("протоссы", "Протосс"),
        ("протосс", "Протосс"),
        ("protoss", "Протосс"),
        ("зерги", "Зерг"),
        ("зерг", "Зерг"),
        ("zerg", "Зерг"),
        ("случайная", "Случайная"),
        ("рандом", "Случайная"),
        ("random", "Случайная"),
    ];

    for &(needle, display) in CANDIDATES {
        if contains_word_boundary(&lower, needle) {
            return Some((display, needle));
        }
    }
    None
}

fn contains_word_boundary(haystack: &str, needle: &str) -> bool {
    let mut start = 0;
    while let Some(pos) = haystack[start..].find(needle) {
        let abs = start + pos;
        let before_ok = haystack[..abs]
            .chars()
            .next_back()
            .is_none_or(|c| !c.is_alphanumeric());
        let after_idx = abs + needle.len();
        let after_ok = haystack[after_idx..]
            .chars()
            .next()
            .is_none_or(|c| !c.is_alphanumeric());
        if before_ok && after_ok {
            return true;
        }
        start = abs + needle.len();
    }
    false
}

fn remove_token_case_insensitive(text: &str, needle_lower: &str) -> String {
    let lower = text.to_lowercase();
    let mut start = 0;
    while let Some(pos) = lower[start..].find(needle_lower) {
        let abs = start + pos;
        let before_ok = lower[..abs]
            .chars()
            .next_back()
            .is_none_or(|c| !c.is_alphanumeric());
        let after_idx = abs + needle_lower.len();
        let after_ok = lower[after_idx..]
            .chars()
            .next()
            .is_none_or(|c| !c.is_alphanumeric());
        if before_ok && after_ok {
            // Map character counts because lowercase length can differ for some Unicode chars.
            let char_start = lower[..abs].chars().count();
            let char_len = needle_lower.chars().count();
            let chars: Vec<char> = text.chars().collect();
            let mut out = String::with_capacity(text.len());
            for (i, ch) in chars.iter().enumerate() {
                if i < char_start || i >= char_start + char_len {
                    out.push(*ch);
                }
            }
            return out;
        }
        start = abs + needle_lower.len();
    }
    text.to_string()
}

fn clean_difficulty_label(raw: &str) -> String {
    let mut s = raw
        .replace(['(', ')', '[', ']', '|'], " ")
        .replace("—", " ")
        .replace("–", " ")
        .replace(['_', '/'], " ");

    // Collapse whitespace and trim separators.
    let mut tokens: Vec<&str> = s
        .split_whitespace()
        .map(|t| t.trim_matches(|c: char| c == '-' || c == ':' || c == ',' || c == '.'))
        .filter(|t| !t.is_empty())
        .collect();

    while let Some(first) = tokens.first() {
        let fl = first.to_lowercase();
        if fl == "blizzard" || fl == "ai" || fl == "ии" || fl == "bot" || fl == "бот" {
            tokens.remove(0);
        } else {
            break;
        }
    }

    s = tokens.join(" ");
    s.trim().to_string()
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RunMode {
    Baseline,
    Llm,
}

impl RunMode {
    pub fn title_ru(self) -> &'static str {
        match self {
            Self::Baseline => "Калибровка (baseline)",
            Self::Llm => "Настоящий LLM (платный API)",
        }
    }

    pub fn is_baseline(self) -> bool {
        matches!(self, Self::Baseline)
    }

    pub fn is_llm(self) -> bool {
        matches!(self, Self::Llm)
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum LaunchAction {
    Play {
        opponent_id: String,
        opponent_label: String,
        is_human: bool,
    },
    Series {
        non_human_total: usize,
        non_human_ready: usize,
    },
}

impl LaunchAction {
    pub fn title_ru(&self) -> String {
        match self {
            Self::Play {
                opponent_label,
                is_human: true,
                ..
            } => format!("Ручной матч (человек): {opponent_label}"),
            Self::Play {
                opponent_label,
                is_human: false,
                ..
            } => format!("Матч против: {opponent_label}"),
            Self::Series {
                non_human_total,
                non_human_ready,
            } => format!(
                "Серия ({non_human_total} без human; готовы {non_human_ready})"
            ),
        }
    }

    pub fn slug(&self) -> String {
        match self {
            Self::Play { opponent_id, .. } => sanitize_slug(&format!("play-{opponent_id}")),
            Self::Series { .. } => "series".to_string(),
        }
    }
}

pub fn sanitize_slug(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len().min(48));
    let mut prev_dash = false;
    for ch in raw.chars() {
        if ch.is_ascii_alphanumeric() {
            out.push(ch.to_ascii_lowercase());
            prev_dash = false;
        } else if !prev_dash && !out.is_empty() {
            out.push('-');
            prev_dash = true;
        }
        if out.len() >= 40 {
            break;
        }
    }
    let trimmed = out.trim_matches('-').to_string();
    if trimmed.is_empty() {
        "match".to_string()
    } else {
        trimmed
    }
}

/// Snapshot of SC2 LLM environment variables.
/// SECURITY: Never stores or exposes `SC2_API_KEY` value; only records whether it is non-empty.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct EnvStatus {
    pub model: Option<String>,
    pub api_base: Option<String>,
    pub api_key_present: bool,
}

impl EnvStatus {
    pub fn read_from_env() -> Self {
        let model = std::env::var("SC2_MODEL")
            .ok()
            .map(|v| v.trim().to_string())
            .filter(|v| !v.is_empty());
        let api_base = std::env::var("SC2_API_BASE")
            .ok()
            .map(|v| v.trim().to_string())
            .filter(|v| !v.is_empty());
        let api_key_present = std::env::var("SC2_API_KEY")
            .ok()
            .is_some_and(|v| !v.trim().is_empty());
        Self {
            model,
            api_base,
            api_key_present,
        }
    }

    pub fn missing_for_llm(&self) -> Vec<&'static str> {
        let mut missing = Vec::new();
        if self.model.is_none() {
            missing.push("SC2_MODEL");
        }
        if self.api_base.is_none() {
            missing.push("SC2_API_BASE");
        }
        if !self.api_key_present {
            missing.push("SC2_API_KEY");
        }
        missing
    }
}

#[derive(Debug, Clone, Default)]
pub struct MatchEntry {
    pub id: String,
    pub opponent: Option<String>,
    pub outcome: Option<String>,
    pub status: Option<String>,
    pub reason: Option<String>,
    pub game_loop: Option<u64>,
}

#[derive(Debug, Clone, Default)]
pub struct RunReport {
    pub wins: usize,
    pub draws: usize,
    pub losses: usize,
    pub error_count: usize,
    pub matches: Vec<MatchEntry>,
    pub replays: Vec<PathBuf>,
    pub errors: Vec<String>,
    pub has_structured_results: bool,
}

/// Determines whether a Commander launch must pass through inline confirmation before spawning Python/SC2.
/// Any paid LLM mode, full series, or historical LLM checkpoint opponent requires confirmation.
pub fn commander_requires_confirmation(
    action: &LaunchAction,
    mode: RunMode,
    opponent_kind: Option<&OpponentKind>,
) -> bool {
    mode.is_llm()
        || matches!(action, LaunchAction::Series { .. })
        || matches!(opponent_kind, Some(OpponentKind::Checkpoint))
}

/// Evaluates whether LLM mode is currently blocked based on live env vars and catalog `participant` status.
pub fn commander_llm_block_reason(
    mode: RunMode,
    env: &EnvStatus,
    participant: Option<&ParticipantStatus>,
) -> Option<String> {
    if !mode.is_llm() {
        return None;
    }
    let missing = env.missing_for_llm();
    if !missing.is_empty() {
        return Some(format!(
            "Не заданы переменные окружения: {}",
            missing.join(", ")
        ));
    }
    if let Some(p) = participant
        && !p.ready
    {
        return Some(
            p.clean_reason()
                .unwrap_or("участник LLM не готов по данным arena.season catalog")
                .to_owned(),
        );
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_live_catalog_and_builds_blizzard_matrix() {
        let json = r#"{
            "participant": {"ready": false, "reason": "missing SC2_MODEL"},
            "opponents": [
                {"id": "blizz-very-easy-terran", "label": "Blizzard Very Easy — Terran", "kind": "blizzard", "ready": true, "reason": null},
                {"id": "blizz-very-easy-protoss", "label": "Blizzard Very Easy — Protoss", "kind": "blizzard", "ready": true, "reason": ""},
                {"id": "blizz-very-easy-zerg", "label": "Blizzard Very Easy — Zerg", "kind": "blizzard", "ready": false, "reason": "map missing"},
                {"id": "blizz-elite-terran", "label": "Blizzard Elite — Terran", "kind": "blizzard", "ready": true},
                {"id": "blizz-elite-protoss", "label": "Blizzard Elite — Protoss", "kind": "blizzard", "ready": true},
                {"id": "blizz-elite-zerg", "label": "Blizzard Elite — Zerg", "kind": "blizzard", "ready": true},
                {"id": "os-bot-1", "label": "MicroMachine", "kind": "opensource", "ready": false, "reason": "binary missing"},
                {"id": "ckpt-1", "label": "Commander v1", "kind": "checkpoint", "ready": true, "reason": null},
                {"id": "human", "label": "Человек (локальная игра)", "kind": "human", "ready": true, "reason": null}
            ]
        }"#;
        let parsed: CatalogResponse = serde_json::from_str(json).unwrap();
        assert_eq!(parsed.opponents.len(), 9);
        assert_eq!(
            parsed.participant.as_ref().and_then(ParticipantStatus::clean_reason),
            Some("missing SC2_MODEL")
        );
        assert_eq!(parsed.opponents[6].parsed_kind(), OpponentKind::OpenSource);
        assert_eq!(parsed.opponents[7].parsed_kind(), OpponentKind::Checkpoint);
        assert_eq!(parsed.opponents[8].parsed_kind(), OpponentKind::Human);
        assert_eq!(parsed.opponents[1].clean_reason(), None);
        assert_eq!(parsed.opponents[2].clean_reason(), Some("map missing"));

        let blizz_indices: Vec<usize> = parsed
            .opponents
            .iter()
            .enumerate()
            .filter(|(_, o)| o.parsed_kind() == OpponentKind::Blizzard)
            .map(|(i, _)| i)
            .collect();
        let matrix = BlizzardMatrix::from_opponents(&parsed.opponents, &blizz_indices);
        assert_eq!(matrix.difficulties, vec!["Very Easy", "Elite"]);
        assert_eq!(matrix.races, vec!["Терран", "Протосс", "Зерг"]);
        assert!(matrix.overflow.is_empty());
        assert_eq!(matrix.cells[0][0], Some(0));
        assert_eq!(matrix.cells[1][2], Some(5));
    }

    #[test]
    fn sanitizes_slug_safely() {
        assert_eq!(sanitize_slug("blizzard/very_easy:Terran.."), "blizzard-very-easy-terran");
        assert_eq!(sanitize_slug("../../etc/passwd"), "etc-passwd");
        assert_eq!(sanitize_slug("///"), "match");
    }

    #[test]
    fn commander_guard_requires_confirmation_for_llm_series_and_checkpoints() {
        let play_blizz = LaunchAction::Play {
            opponent_id: "blizzard-terran-easy".into(),
            opponent_label: "Blizzard Terran Easy".into(),
            is_human: false,
        };
        let series = LaunchAction::Series {
            non_human_total: 35,
            non_human_ready: 35,
        };

        assert!(!commander_requires_confirmation(
            &play_blizz,
            RunMode::Baseline,
            Some(&OpponentKind::Blizzard)
        ));
        assert!(commander_requires_confirmation(
            &play_blizz,
            RunMode::Llm,
            Some(&OpponentKind::Blizzard)
        ));
        assert!(commander_requires_confirmation(
            &play_blizz,
            RunMode::Baseline,
            Some(&OpponentKind::Checkpoint)
        ));
        assert!(commander_requires_confirmation(
            &series,
            RunMode::Baseline,
            None
        ));
        assert!(commander_requires_confirmation(&series, RunMode::Llm, None));

        let ready_env = EnvStatus {
            model: Some("m".into()),
            api_base: Some("https://example".into()),
            api_key_present: true,
        };
        let unready_participant = ParticipantStatus {
            ready: false,
            reason: Some("provider unreachable".into()),
            ..ParticipantStatus::default()
        };
        assert_eq!(
            commander_llm_block_reason(RunMode::Baseline, &EnvStatus::default(), Some(&unready_participant)),
            None
        );
        assert!(
            commander_llm_block_reason(RunMode::Llm, &ready_env, Some(&unready_participant))
                .is_some_and(|r| r.contains("provider unreachable"))
        );
    }
}
