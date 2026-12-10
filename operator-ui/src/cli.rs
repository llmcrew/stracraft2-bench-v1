use crate::models::{CatalogResponse, LaunchAction, RunMode, RunReport};
use crate::results::{inspect_run_directory, is_replay, verify_path_inside_run, verify_run_inside_runs_root};
use chrono::Local;
use eframe::egui;
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::mpsc::Sender;
use std::thread;
use uuid::Uuid;

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

#[derive(Debug)]
pub enum WorkerEvent {
    CatalogLoaded {
        command_display: String,
        result: Result<CatalogResponse, String>,
    },
    RunOutputLine {
        run_id: u64,
        is_stderr: bool,
        line: String,
    },
    RunFinished {
        run_id: u64,
        exit_code: Option<i32>,
        error: Option<String>,
        report: RunReport,
    },
}

/// Discovers the project root containing `.venv/Scripts/python.exe` and `arena/`.
pub fn discover_project_root() -> PathBuf {
    let mut candidates = Vec::new();
    if let Ok(cwd) = std::env::current_dir() {
        candidates.push(cwd);
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(parent) = exe.parent() {
            candidates.push(parent.to_path_buf());
        }
    }

    for start in &candidates {
        for ancestor in start.ancestors() {
            if is_project_root(ancestor) {
                return ancestor.to_path_buf();
            }
        }
    }

    std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."))
}

fn is_project_root(dir: &Path) -> bool {
    dir.join(".venv").join("Scripts").join("python.exe").is_file() && dir.join("arena").is_dir()
}

pub fn python_executable(project_root: &Path) -> PathBuf {
    project_root.join(".venv").join("Scripts").join("python.exe")
}

/// Allocates a brand-new unique path under `<project_root>/runs/` without pre-creating the run subfolder.
/// Returns `(absolute_run_dir, relative_arg_path)`.
pub fn allocate_unique_run_dir(
    project_root: &Path,
    action: &LaunchAction,
) -> Result<(PathBuf, PathBuf), String> {
    let runs_root = project_root.join("runs");
    if !runs_root.exists() {
        std::fs::create_dir_all(&runs_root)
            .map_err(|e| format!("Не удалось создать папку runs ({}): {e}", runs_root.display()))?;
    }

    let slug = action.slug();
    let stamp = Local::now().format("%Y%m%d-%H%M%S");
    for _ in 0..16 {
        let short_id = &Uuid::new_v4().simple().to_string()[..8];
        let folder_name = format!("season-{slug}-{stamp}-{short_id}");
        let abs = runs_root.join(&folder_name);
        if !abs.exists() {
            let rel = PathBuf::from("runs").join(&folder_name);
            return Ok((abs, rel));
        }
    }
    Err("Не удалось сгенерировать уникальное имя папки в runs/".to_string())
}

/// Redacts any occurrence of `SC2_API_KEY` from output or error text.
pub fn redact_secrets(text: &str) -> String {
    match std::env::var("SC2_API_KEY") {
        Ok(secret) => redact_with_secret(text, &secret),
        Err(_) => text.to_string(),
    }
}

pub fn redact_with_secret(text: &str, secret: &str) -> String {
    let trimmed = secret.trim();
    if !trimmed.is_empty() && text.contains(trimmed) {
        text.replace(trimmed, "<REDACTED>")
    } else {
        text.to_string()
    }
}

pub(crate) fn build_python_command(project_root: &Path, args: &[String]) -> Command {
    let python = python_executable(project_root);
    let mut cmd = Command::new(python);
    cmd.current_dir(project_root)
        .args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());

    #[cfg(windows)]
    {
        cmd.creation_flags(CREATE_NO_WINDOW);
    }

    cmd
}

pub fn catalog_args() -> Vec<String> {
    vec![
        "-X".to_string(),
        "utf8".to_string(),
        "-m".to_string(),
        "arena.season".to_string(),
        "catalog".to_string(),
    ]
}

pub fn launch_args(action: &LaunchAction, mode: RunMode, run_arg: &Path) -> Vec<String> {
    let mut args = vec![
        "-X".to_string(),
        "utf8".to_string(),
        "-m".to_string(),
        "arena.season".to_string(),
    ];

    match action {
        LaunchAction::Play { opponent_id, .. } => {
            args.push("play".to_string());
            args.push("--opponent".to_string());
            args.push(opponent_id.clone());
            args.push("--run".to_string());
            args.push(run_arg.to_string_lossy().into_owned());
        }
        LaunchAction::Series { .. } => {
            args.push("series".to_string());
            args.push("--run".to_string());
            args.push(run_arg.to_string_lossy().into_owned());
        }
    }

    if mode.is_baseline() {
        args.push("--baseline".to_string());
    }

    args
}

pub fn format_command_display(args: &[String]) -> String {
    format!(".venv/Scripts/python.exe {}", args.join(" "))
}

pub fn spawn_catalog_fetch(
    project_root: PathBuf,
    tx: Sender<WorkerEvent>,
    ctx: egui::Context,
) {
    thread::spawn(move || {
        let args = catalog_args();
        let command_display = format_command_display(&args);
        let python = python_executable(&project_root);

        let result = if !python.is_file() {
            Err(format!(
                "Не найден интерпретатор Python: {}",
                python.display()
            ))
        } else {
            let mut cmd = build_python_command(&project_root, &args);
            match cmd.output() {
                Ok(output) => {
                    let stdout = redact_secrets(&String::from_utf8_lossy(&output.stdout));
                    let stderr = redact_secrets(&String::from_utf8_lossy(&output.stderr));
                    if !output.status.success() {
                        let code_str = output
                            .status
                            .code()
                            .map(|c| c.to_string())
                            .unwrap_or_else(|| "сигнал".to_string());
                        let detail = if !stderr.trim().is_empty() {
                            stderr.trim().to_string()
                        } else if !stdout.trim().is_empty() {
                            stdout.trim().to_string()
                        } else {
                            "пустой вывод ошибки".to_string()
                        };
                        Err(format!(
                            "Команда каталога завершилась с кодом {code_str}:\n{detail}"
                        ))
                    } else {
                        serde_json::from_str::<CatalogResponse>(stdout.trim()).map_err(|e| {
                            let snippet: String = stdout.trim().chars().take(400).collect();
                            format!(
                                "Некорректный JSON от arena.season catalog: {e}\nПолучено: {snippet}"
                            )
                        })
                    }
                }
                Err(e) => Err(format!(
                    "Не удалось запустить {}: {e}",
                    python.display()
                )),
            }
        };

        let _ = tx.send(WorkerEvent::CatalogLoaded {
            command_display,
            result,
        });
        ctx.request_repaint();
    });
}

pub fn spawn_run(
    run_id: u64,
    project_root: PathBuf,
    action: LaunchAction,
    mode: RunMode,
    abs_run_dir: PathBuf,
    rel_run_arg: PathBuf,
    tx: Sender<WorkerEvent>,
    ctx: egui::Context,
) {
    thread::spawn(move || {
        let args = launch_args(&action, mode, &rel_run_arg);
        let python = python_executable(&project_root);

        if !python.is_file() {
            let err_msg = format!("Не найден интерпретатор Python: {}", python.display());
            let report = inspect_run_directory(&project_root, &abs_run_dir, &[], None, Some(&err_msg));
            let _ = tx.send(WorkerEvent::RunFinished {
                run_id,
                exit_code: None,
                error: Some(err_msg),
                report,
            });
            ctx.request_repaint();
            return;
        }

        let mut cmd = build_python_command(&project_root, &args);
        let mut child = match cmd.spawn() {
            Ok(c) => c,
            Err(e) => {
                let err_msg = redact_secrets(&format!("Не удалось запустить Python CLI: {e}"));
                let report = inspect_run_directory(&project_root, &abs_run_dir, &[], None, Some(&err_msg));
                let _ = tx.send(WorkerEvent::RunFinished {
                    run_id,
                    exit_code: None,
                    error: Some(err_msg),
                    report,
                });
                ctx.request_repaint();
                return;
            }
        };

        let stdout_pipe = child.stdout.take();
        let stderr_pipe = child.stderr.take();

        let tx_out = tx.clone();
        let ctx_out = ctx.clone();
        let stdout_handle = thread::spawn(move || {
            let mut collected = Vec::new();
            if let Some(pipe) = stdout_pipe {
                let reader = BufReader::new(pipe);
                for line in reader.lines().map_while(Result::ok) {
                    let clean = redact_secrets(&line);
                    collected.push(clean.clone());
                    let _ = tx_out.send(WorkerEvent::RunOutputLine {
                        run_id,
                        is_stderr: false,
                        line: clean,
                    });
                    ctx_out.request_repaint();
                }
            }
            collected
        });

        let tx_err = tx.clone();
        let ctx_err = ctx.clone();
        let stderr_handle = thread::spawn(move || {
            let mut collected = Vec::new();
            if let Some(pipe) = stderr_pipe {
                let reader = BufReader::new(pipe);
                for line in reader.lines().map_while(Result::ok) {
                    let clean = redact_secrets(&line);
                    collected.push(clean.clone());
                    let _ = tx_err.send(WorkerEvent::RunOutputLine {
                        run_id,
                        is_stderr: true,
                        line: clean,
                    });
                    ctx_err.request_repaint();
                }
            }
            collected
        });

        let wait_result = child.wait();
        let stdout_lines = stdout_handle.join().unwrap_or_default();
        let stderr_lines = stderr_handle.join().unwrap_or_default();

        let (exit_code, error) = match wait_result {
            Ok(status) => {
                let code = status.code();
                if status.success() {
                    (code, None)
                } else {
                    let code_label = code
                        .map(|c| c.to_string())
                        .unwrap_or_else(|| "сигнал".to_string());
                    let tail: Vec<&str> = stderr_lines
                        .iter()
                        .rev()
                        .take(4)
                        .map(String::as_str)
                        .collect::<Vec<_>>()
                        .into_iter()
                        .rev()
                        .collect();
                    let detail = if !tail.is_empty() {
                        format!(
                            "CLI завершился с кодом {code_label}: {}",
                            tail.join(" | ")
                        )
                    } else {
                        format!("CLI завершился с кодом {code_label}")
                    };
                    (code, Some(detail))
                }
            }
            Err(e) => (
                None,
                Some(redact_secrets(&format!(
                    "Ошибка ожидания процесса Python CLI: {e}"
                ))),
            ),
        };

        let report = inspect_run_directory(
            &project_root,
            &abs_run_dir,
            &stdout_lines,
            exit_code,
            error.as_deref(),
        );

        let _ = tx.send(WorkerEvent::RunFinished {
            run_id,
            exit_code,
            error,
            report,
        });
        ctx.request_repaint();
    });
}

/// Strips Windows `\\?\` verbatim prefix AFTER canonical path validation so `explorer.exe` accepts it.
fn strip_windows_verbatim_prefix(path: &Path) -> PathBuf {
    #[cfg(windows)]
    {
        let s = path.to_string_lossy();
        if let Some(stripped) = s.strip_prefix(r"\\?\") {
            return PathBuf::from(stripped);
        }
    }
    path.to_path_buf()
}

/// Opens the verified run folder in Windows Explorer (no shell; strictly confined inside `<project_root>/runs`).
pub fn open_run_folder(project_root: &Path, run_dir: &Path) -> Result<(), String> {
    let canon = verify_run_inside_runs_root(project_root, run_dir)?;
    let display_path = strip_windows_verbatim_prefix(&canon);
    Command::new("explorer.exe")
        .arg(&display_path)
        .spawn()
        .map_err(|e| format!("Не удалось открыть папку в Проводнике: {e}"))?;
    Ok(())
}

/// Reveals a verified replay file in Windows Explorer (no shell; strictly confined inside `run_dir`).
pub fn reveal_replay_in_explorer(project_root: &Path, run_dir: &Path, replay_path: &Path) -> Result<(), String> {
    let run_dir = verify_run_inside_runs_root(project_root, run_dir)?;
    let canon = verify_path_inside_run(&run_dir, replay_path)?;
    if !is_replay(&canon) {
        return Err("Реплей .SC2Replay недоступен.".to_owned());
    }
    reveal_in_explorer(&canon)
}

pub(crate) fn reveal_run_file(project_root: &Path, run_dir: &Path, path: &Path) -> Result<(), String> {
    let run_dir = verify_run_inside_runs_root(project_root, run_dir)?;
    let file = verify_path_inside_run(&run_dir, path)?;
    if !file.is_file() {
        return Err(format!("Файл недоступен: {}", path.display()));
    }
    reveal_in_explorer(&file)
}

fn reveal_in_explorer(path: &Path) -> Result<(), String> {
    let display_path = strip_windows_verbatim_prefix(path);
    let mut arg = std::ffi::OsString::from("/select,");
    arg.push(display_path.as_os_str());
    Command::new("explorer.exe")
        .arg(arg)
        .spawn()
        .map_err(|e| format!("Не удалось показать файл в Проводнике: {e}"))?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn redacts_secret_value_without_leaking() {
        let secret = "sk-live-super-secret-9999";
        let raw = "HTTP 401 for key sk-live-super-secret-9999 on endpoint";
        let redacted = redact_with_secret(raw, secret);
        assert!(!redacted.contains(secret));
        assert!(redacted.contains("<REDACTED>"));
    }

    #[test]
    fn builds_expected_cli_args_without_shell() {
        let play = LaunchAction::Play {
            opponent_id: "blizz-easy-terran".to_string(),
            opponent_label: "Blizzard Easy — Terran".to_string(),
            is_human: false,
        };
        let run_arg = PathBuf::from("runs/season-test-1");
        assert_eq!(
            launch_args(&play, RunMode::Baseline, &run_arg),
            vec![
                "-X",
                "utf8",
                "-m",
                "arena.season",
                "play",
                "--opponent",
                "blizz-easy-terran",
                "--run",
                "runs/season-test-1",
                "--baseline",
            ]
        );
        assert_eq!(
            launch_args(&play, RunMode::Llm, &run_arg),
            vec![
                "-X",
                "utf8",
                "-m",
                "arena.season",
                "play",
                "--opponent",
                "blizz-easy-terran",
                "--run",
                "runs/season-test-1",
            ]
        );

        let series = LaunchAction::Series {
            non_human_total: 3,
            non_human_ready: 2,
        };
        assert_eq!(
            launch_args(&series, RunMode::Baseline, &run_arg),
            vec![
                "-X",
                "utf8",
                "-m",
                "arena.season",
                "series",
                "--run",
                "runs/season-test-1",
                "--baseline",
            ]
        );
    }

    #[test]
    fn allocates_unique_paths_inside_runs() {
        let tmp = std::env::temp_dir().join(format!("sc2-op-runs-{}", Uuid::new_v4().simple()));
        std::fs::create_dir_all(&tmp).unwrap();
        let action = LaunchAction::Series {
            non_human_total: 4,
            non_human_ready: 4,
        };
        let (abs1, rel1) = allocate_unique_run_dir(&tmp, &action).unwrap();
        let (abs2, rel2) = allocate_unique_run_dir(&tmp, &action).unwrap();
        assert_ne!(abs1, abs2);
        assert!(rel1.starts_with("runs"));
        assert!(rel2.starts_with("runs"));
        assert!(abs1.starts_with(tmp.join("runs")));
        let _ = std::fs::remove_dir_all(&tmp);
    }
}
