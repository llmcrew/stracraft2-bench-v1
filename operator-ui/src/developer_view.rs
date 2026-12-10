use super::*;
use crate::theme::{
    self, BG_CARD, BG_CARD_ALT, BG_PANEL, BG_SELECTED, BG_WINDOW, BORDER_ACCENT, BORDER_SUBTLE,
    ERROR_BG, ERROR_FG, INFO_BG, INFO_FG, LLM_BG, LLM_BTN, LLM_FG, PRIMARY_BTN, READY_BG, READY_FG,
    TEXT_MUTED, TEXT_PRIMARY, TEXT_SECONDARY, UNAVAIL_BG, UNAVAIL_FG,
};
use egui::{Button, Frame, Margin, RichText, ScrollArea, Stroke, Ui};

#[path = "developer_history.rs"]
mod history;

impl eframe::App for DeveloperApp {
    fn logic(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        if self.catalog.is_none() && self.catalog_job.is_none() {
            self.load_catalog(ctx);
        }
        if let Some(job) = &mut self.catalog_job
            && job.update()
        {
            self.catalog = Some(match &job.outcome {
                Some(Ok(status)) if status.success() => job
                    .readiness
                    .take()
                    .filter(valid_catalog)
                    .ok_or_else(|| {
                        "Каталог вернул неверный JSON. Нажмите «Обновить (F5)».".to_owned()
                    }),
                Some(Err(error)) => Err(error.clone()),
                _ => Err(job
                    .log
                    .iter()
                    .rev()
                    .find(|(stderr, line)| *stderr && !line.trim().is_empty())
                    .map(|(_, line)| line.clone())
                    .unwrap_or_else(|| {
                        "Не удалось загрузить каталог. Нажмите «Обновить (F5)».".to_owned()
                    })),
            });
        }
        if let Some(job) = &mut self.job {
            let finished = job.update();
            if job.action != Action::Check && finished {
                if self
                    .repeat
                    .as_ref()
                    .is_some_and(|p| !self.root.join(p).exists())
                {
                    self.repeat = None;
                }
                self.repeats = list_repeats(&self.root);
                self.refresh_data();
            }
        }

        // Keyboard shortcuts: Esc cancels armed action or closes picker; F5 reloads.
        if ctx.input(|i| i.key_pressed(egui::Key::Escape)) {
            if self.armed_action.is_some() {
                self.disarm();
            } else if self.repeat_picker {
                self.repeat_picker = false;
            }
        }
        if !self.busy() && ctx.input(|i| i.key_pressed(egui::Key::F5)) {
            self.reload(ctx);
            self.error = None;
        }

        // Keep live watching active during development, post-stop selection, Author 2, and league play.
        let watching = self.repeat.is_some() && !self.data.is_fully_finished();
        if (watching || self.busy()) && self.last_refresh.elapsed() >= REFRESH {
            self.refresh_data();
        }
        if watching
            || self.busy()
            || self.catalog_job.as_ref().is_some_and(Job::running)
        {
            ctx.request_repaint_after(REFRESH);
        }
    }

    fn ui(&mut self, ui: &mut Ui, _frame: &mut eframe::Frame) {
        let ctx = ui.ctx().clone();
        self.render_header(ui, &ctx);
        self.render_right_panel(ui);
        egui::CentralPanel::default()
            .frame(Frame::new().fill(BG_WINDOW).inner_margin(Margin::same(14)))
            .show(ui, |ui| {
                ScrollArea::vertical()
                    .id_salt("developer_main")
                    .show(ui, |ui| {
                        ui.set_min_width(ui.available_width());
                        if self.repeat_picker {
                            self.render_repeat_picker(ui);
                            ui.add_space(10.0);
                        }
                        if let Some(error) = &self.error {
                            theme::callout_frame(ERROR_BG, ERROR_FG).show(ui, |ui| {
                                ui.set_min_width(ui.available_width());
                                ui.label(RichText::new(error).color(ERROR_FG));
                            });
                            ui.add_space(8.0);
                        }
                        if let Err(error) = &self.registry {
                            theme::callout_frame(ERROR_BG, ERROR_FG).show(ui, |ui| {
                                ui.set_min_width(ui.available_width());
                                ui.label(RichText::new(error).color(ERROR_FG));
                            });
                            ui.add_space(8.0);
                        }
                        if let Err(error) = &self.repeats {
                            theme::callout_frame(ERROR_BG, ERROR_FG).show(ui, |ui| {
                                ui.set_min_width(ui.available_width());
                                ui.label(RichText::new(error).color(ERROR_FG));
                            });
                            ui.add_space(8.0);
                        }

                        if self.repeat.is_some() {
                            self.render_saved_repeat(ui, &ctx);
                        } else {
                            self.render_new_repeat(ui, &ctx);
                        }
                    });
            });
    }
}

fn stage_colors(stage: AuthorStage) -> (egui::Color32, egui::Color32) {
    match stage {
        AuthorStage::NotStarted => (BG_CARD_ALT, TEXT_SECONDARY),
        AuthorStage::Developing => (LLM_BG, LLM_FG),
        AuthorStage::NeedsSelection => (UNAVAIL_BG, UNAVAIL_FG),
        AuthorStage::ReadyForFreeze => (READY_BG, READY_FG),
        AuthorStage::DidNotQualify => (ERROR_BG, ERROR_FG),
        AuthorStage::Frozen => (INFO_BG, INFO_FG),
    }
}

fn cost_colors(cost: CostClass) -> (egui::Color32, egui::Color32) {
    match cost {
        CostClass::LocalCheck => (BG_CARD_ALT, TEXT_SECONDARY),
        CostClass::PaidLlm => (LLM_BG, LLM_FG),
        CostClass::Sc2Only => (INFO_BG, INFO_FG),
        CostClass::StateOnly => (READY_BG, READY_FG),
    }
}

impl DeveloperApp {
    fn render_header(&mut self, ui: &mut Ui, ctx: &egui::Context) {
        let busy = self.busy();
        let locked = self.repeat.is_some();
        let active_reg = self.active_registry().cloned();

        egui::Panel::top("developer_header")
            .frame(
                Frame::new()
                    .fill(BG_PANEL)
                    .stroke(Stroke::new(1.0, BORDER_SUBTLE))
                    .inner_margin(Margin::symmetric(14, 10)),
            )
            .show(ui, |ui| {
                ui.horizontal_wrapped(|ui| {
                    ui.label(
                        RichText::new("SC2 Developer")
                            .size(20.0)
                            .strong()
                            .color(TEXT_PRIMARY),
                    );
                    ui.add_space(6.0);

                    // Repeat selector trigger
                    let repeat_short = self
                        .repeat
                        .as_deref()
                        .and_then(|p| p.file_name().and_then(|n| n.to_str()))
                        .unwrap_or("Новый повтор");
                    let repeat_full = self
                        .repeat
                        .as_deref()
                        .and_then(Path::to_str)
                        .unwrap_or("Новый повтор (настройка до первого запуска)");
                    let picker_label = if self.repeat_picker {
                        format!("Повтор: {repeat_short} ▲")
                    } else {
                        format!("Повтор: {repeat_short} ▼")
                    };
                    let btn = ui.add_enabled(
                        !busy,
                        Button::new(RichText::new(picker_label).monospace().size(12.5))
                            .selected(self.repeat_picker),
                    );
                    if btn.on_hover_text(repeat_full).clicked() {
                        self.repeat_picker = !self.repeat_picker;
                    }
                    if locked {
                        theme::status_badge(ui, "Закреплён", BG_CARD_ALT, TEXT_SECONDARY);
                    } else {
                        theme::status_badge(ui, "Черновик", INFO_BG, INFO_FG);
                    }

                    // Author 1 / Author 2 switcher directly in header
                    if let Some(reg) = &active_reg {
                        ui.add_space(4.0);
                        let mut picked_author: Option<String> = None;
                        for (idx, entry) in rows(&reg["entrants"]).take(2).enumerate() {
                            let slot = text(entry, "name");
                            let short = self.data.author_short(Some(reg), slot);
                            let full = self.data.author_display(Some(reg), slot);
                            let selected = self.author.as_deref() == Some(slot);
                            let label = if locked {
                                let stage = self.data.author_stage(slot);
                                format!("{}. {short} · {}", idx + 1, stage.label_ru())
                            } else {
                                format!("Автор {}: {short}", idx + 1)
                            };
                            let resp = ui.add_enabled(
                                !busy,
                                Button::new(RichText::new(label).size(12.5)).selected(selected),
                            );
                            if resp
                                .on_hover_text(format!("{full}\nID слота: {slot}"))
                                .clicked()
                                && !selected
                            {
                                picked_author = Some(slot.to_owned());
                            }
                        }
                        if let Some(new_author) = picked_author {
                            self.disarm();
                            self.author = Some(new_author);
                            self.refresh_data();
                        }
                    }

                    ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                        if ui
                            .add_enabled(!busy, Button::new("Обновить (F5)"))
                            .on_hover_text("Перечитать реестр, каталог и файлы повтора с диска")
                            .clicked()
                        {
                            self.reload(ctx);
                            self.error = None;
                        }
                    });
                });
            });
    }

    fn render_repeat_picker(&mut self, ui: &mut Ui) {
        let busy = self.busy();
        let mut selection_changed = false;
        theme::surface_frame().show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.horizontal(|ui| {
                ui.label(
                    RichText::new("Выбор повтора турнира")
                        .strong()
                        .color(TEXT_PRIMARY),
                );
                ui.label(
                    RichText::new("Отсортировано по времени изменения (новые сверху)")
                        .size(12.0)
                        .color(TEXT_MUTED),
                );
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    if ui.button("Закрыть (Esc)").clicked() {
                        self.repeat_picker = false;
                    }
                });
            });
            ui.add_space(6.0);
            ScrollArea::vertical()
                .id_salt("repeat_picker")
                .max_height(210.0)
                .show(ui, |ui| {
                    ui.add_enabled_ui(!busy, |ui| {
                        if ui
                            .add(
                                Button::new("Новый повтор (настройка моделей и соперников)")
                                    .selected(self.repeat.is_none()),
                            )
                            .clicked()
                        {
                            self.repeat = None;
                            selection_changed = true;
                        }
                        if let Ok(repeats) = &self.repeats {
                            if repeats.is_empty() {
                                ui.label(
                                    RichText::new("Сохранённых повторов Developer в runs/ нет.")
                                        .size(12.0)
                                        .color(TEXT_MUTED),
                                );
                            }
                            for repeat in repeats {
                                let label = repeat.display().to_string();
                                if ui
                                    .add(
                                        Button::new(RichText::new(&label).monospace())
                                            .selected(self.repeat.as_ref() == Some(repeat)),
                                    )
                                    .clicked()
                                {
                                    self.repeat = Some(repeat.clone());
                                    selection_changed = true;
                                }
                            }
                        }
                    });
                });
        });

        if selection_changed {
            self.disarm();
            self.error = None;
            self.repeat_picker = false;
            self.locked_settings_open = false;
            self.refresh_data();
            if let Some(registry) = self.active_registry()
                && !rows(&registry["entrants"])
                    .any(|e| e["name"].as_str() == self.author.as_deref())
            {
                let author = rows(&registry["entrants"])
                    .next()
                    .map(|e| text(e, "name").to_owned());
                self.author = author;
                self.refresh_data();
            }
        }
    }

    fn render_right_panel(&mut self, ui: &mut Ui) {
        egui::Panel::right("developer_process")
            .resizable(true)
            .default_size(315.0)
            .size_range(270.0..=440.0)
            .frame(
                Frame::new()
                    .fill(BG_PANEL)
                    .stroke(Stroke::new(1.0, BORDER_SUBTLE))
                    .inner_margin(Margin::same(14)),
            )
            .show(ui, |ui| {
                ui.label(
                    RichText::new("Выполнение и состояние")
                        .size(16.0)
                        .strong()
                        .color(TEXT_PRIMARY),
                );
                ui.add_space(6.0);
                ScrollArea::vertical()
                    .id_salt("process_scroll")
                    .show(ui, |ui| {
                        ui.set_min_width(ui.available_width());

                        if let Some(author) = self.author.as_deref()
                            && self.repeat.is_some()
                        {
                            let reg = self.active_registry();
                            let disp = self.data.author_display(reg, author);
                            let stage = self.data.author_stage(author);
                            let (sbg, sfg) = stage_colors(stage);
                            theme::surface_frame().show(ui, |ui| {
                                ui.set_min_width(ui.available_width());
                                ui.horizontal_wrapped(|ui| {
                                    theme::status_badge(ui, stage.label_ru(), sbg, sfg);
                                    if let Some(limit) = self.data.lock["experiment"]["registry"]
                                        ["iteration_limit"]
                                        .as_u64()
                                    {
                                        let used = iterations_used(&self.data.state);
                                        theme::mono_badge(
                                            ui,
                                            &format!("Итерации: {used}/{limit}"),
                                            BG_CARD_ALT,
                                            TEXT_PRIMARY,
                                        );
                                    }
                                });
                                ui.label(
                                    RichText::new(&disp)
                                        .size(13.0)
                                        .strong()
                                        .color(TEXT_PRIMARY),
                                );
                                if let Some(activity) = &self.data.activity {
                                    ui.add_space(4.0);
                                    let title_color = match activity.kind {
                                        activity::ActivityKind::ModelError => ERROR_FG,
                                        activity::ActivityKind::Selection
                                        | activity::ActivityKind::Training
                                        | activity::ActivityKind::WaitingModel => INFO_FG,
                                        activity::ActivityKind::Finished => READY_FG,
                                        activity::ActivityKind::Idle => TEXT_PRIMARY,
                                    };
                                    ui.label(
                                        RichText::new(&activity.title)
                                            .size(14.0)
                                            .strong()
                                            .color(title_color),
                                    );
                                    ui.label(
                                        RichText::new(&activity.detail)
                                            .size(12.5)
                                            .color(TEXT_SECONDARY),
                                    );
                                    if let Some(at) = activity.at {
                                        if activity.is_live {
                                            let seconds =
                                                (chrono::Utc::now().timestamp() - at.timestamp())
                                                    .max(0);
                                            ui.label(
                                                RichText::new(format!(
                                                    "Событие {} · прошло {:02}:{:02}",
                                                    theme::format_local_hm_sec(at),
                                                    seconds / 60,
                                                    seconds % 60
                                                ))
                                                .monospace()
                                                .size(12.0)
                                                .color(TEXT_MUTED),
                                            )
                                            .on_hover_text(format!("UTC: {}", at.to_rfc3339()));
                                        } else {
                                            let prefix = if self.data.state["stop"].is_string() {
                                                "Завершено"
                                            } else {
                                                "Последнее событие"
                                            };
                                            ui.label(
                                                RichText::new(format!(
                                                    "{prefix}: {}",
                                                    theme::format_local_full(at)
                                                ))
                                                .monospace()
                                                .size(12.0)
                                                .color(TEXT_MUTED),
                                            )
                                            .on_hover_text(format!("UTC: {}", at.to_rfc3339()));
                                        }
                                    }
                                } else {
                                    ui.label(
                                        RichText::new(
                                            "Для этого автора ещё нет записей в developer-state.json.",
                                        )
                                        .size(12.5)
                                        .color(TEXT_MUTED),
                                    );
                                }
                            });
                            ui.add_space(8.0);
                        }

                        if let Some(job) = &self.job {
                            process(ui, job);
                        } else if self.repeat.is_none() {
                            theme::surface_frame().show(ui, |ui| {
                                ui.set_min_width(ui.available_width());
                                ui.label(
                                    RichText::new("Нет активного процесса")
                                        .strong()
                                        .color(TEXT_PRIMARY),
                                );
                                ui.label(
                                    RichText::new(
                                        "Откройте сохранённый повтор в верхней панели для анализа без запуска матчей или настройте новый повтор слева.",
                                    )
                                    .size(12.5)
                                    .color(TEXT_SECONDARY),
                                );
                            });
                        }
                    });
            });
    }

    fn render_action_bar(&mut self, ui: &mut Ui, ctx: &egui::Context, new_repeat: bool) {
        let matrix = self.action_matrix();
        let locked = self.repeat.is_some();
        let compatible = self
            .registry
            .as_ref()
            .is_ok_and(|reg| self.data.compatible(reg));
        let busy = self.busy();
        let mut clicked: Option<(Action, ActionState)> = None;

        theme::surface_frame().show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.horizontal_wrapped(|ui| {
                // 1. Check (safe, local, immediate)
                let check_tip = action_tooltip(&matrix.check);
                if ui
                    .add_enabled(matrix.check.enabled, Button::new("Проверить автора"))
                    .on_hover_text(check_tip)
                    .clicked()
                {
                    clicked = Some((Action::Check, matrix.check.clone()));
                }

                // 2. Develop (Paid LLM — guarded)
                let dev_btn = if matrix.develop.enabled {
                    Button::new(RichText::new("Разрабатывать (LLM)").color(TEXT_PRIMARY))
                        .fill(LLM_BTN)
                } else {
                    Button::new("Разрабатывать")
                };
                if ui
                    .add_enabled(matrix.develop.enabled, dev_btn)
                    .on_hover_text(action_tooltip(&matrix.develop))
                    .clicked()
                {
                    clicked = Some((Action::Develop, matrix.develop.clone()));
                }

                if !new_repeat {
                    // 3. Select (SC2 only, no LLM — guarded)
                    let sel_btn = if matrix.select.enabled {
                        Button::new(RichText::new("Провести отбор").color(TEXT_PRIMARY))
                            .fill(PRIMARY_BTN)
                    } else {
                        Button::new("Провести отбор")
                    };
                    if ui
                        .add_enabled(matrix.select.enabled, sel_btn)
                        .on_hover_text(action_tooltip(&matrix.select))
                        .clicked()
                    {
                        clicked = Some((Action::Select, matrix.select.clone()));
                    }

                    // 4. Freeze (state only — guarded)
                    if ui
                        .add_enabled(matrix.freeze.enabled, Button::new("Заморозить состав"))
                        .on_hover_text(action_tooltip(&matrix.freeze))
                        .clicked()
                    {
                        clicked = Some((Action::Freeze, matrix.freeze.clone()));
                    }

                    // 5. Play schedule (SC2 only — guarded)
                    let play_btn = if matrix.play.enabled {
                        Button::new(RichText::new("Сыграть расписание").color(TEXT_PRIMARY))
                            .fill(PRIMARY_BTN)
                    } else {
                        Button::new("Сыграть расписание")
                    };
                    if ui
                        .add_enabled(matrix.play.enabled, play_btn)
                        .on_hover_text(action_tooltip(&matrix.play))
                        .clicked()
                    {
                        clicked = Some((Action::Play, matrix.play.clone()));
                    }
                }
            });

            // Concise contextual guidance line (always factual)
            ui.add_space(4.0);
            if locked && !compatible && !busy {
                ui.label(
                    RichText::new(
                        "Только просмотр: lock не прочитан, протокол не Developer v2 или изменились правила реестра.",
                    )
                    .size(12.0)
                    .color(UNAVAIL_FG),
                );
            } else if new_repeat {
                ui.label(
                    RichText::new(
                        "«Проверить автора» работает локально и не создаёт повтор. «Разрабатывать» требует подтверждения, фиксирует настройки обоих слотов и отправляет запросы в Pi.",
                    )
                    .size(12.0)
                    .color(TEXT_SECONDARY),
                );
            } else if let Some(reason) = &matrix.develop.reason
                && matrix.select.enabled
            {
                ui.label(
                    RichText::new(format!("{reason} Объём отбора: {}.", matrix.select.scope))
                        .size(12.0)
                        .color(INFO_FG),
                );
            } else if matrix.freeze.enabled {
                ui.label(
                    RichText::new("Оба автора завершили разработку и отбор — можно заморозить состав.")
                        .size(12.0)
                        .color(READY_FG),
                );
            } else if matrix.play.enabled {
                ui.label(
                    RichText::new(format!("Состав заморожен. {}", matrix.play.scope))
                        .size(12.0)
                        .color(INFO_FG),
                );
            } else if self.data.is_fully_finished() {
                ui.label(
                    RichText::new("Повтор полностью завершён; все матчи расписания сыграны.")
                        .size(12.0)
                        .color(READY_FG),
                );
            } else if let Some(reason) = &matrix.freeze.reason {
                ui.label(RichText::new(reason).size(12.0).color(TEXT_SECONDARY));
            }

            // Inline armed confirmation bar (two-step safety, zero modals)
            if let Some(armed) = self.armed_action.clone() {
                ui.add_space(8.0);
                let (cbg, cfg) = cost_colors(armed.cost);
                let border = if armed.cost == CostClass::PaidLlm {
                    LLM_FG
                } else {
                    BORDER_ACCENT
                };
                theme::callout_frame(cbg, border).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    ui.horizontal_wrapped(|ui| {
                        ui.label(
                            RichText::new(format!("Подтверждение: {}", armed.title))
                                .strong()
                                .color(TEXT_PRIMARY),
                        );
                        theme::status_badge(ui, armed.cost.badge_ru(), BG_CARD, cfg);
                    });
                    ui.label(
                        RichText::new(format!("Цель: {}", armed.target_summary))
                            .size(12.5)
                            .color(TEXT_PRIMARY),
                    );
                    ui.label(
                        RichText::new(format!("Объём: {}", armed.scope_summary))
                            .size(12.5)
                            .color(TEXT_SECONDARY),
                    );
                    if armed.cost == CostClass::PaidLlm {
                        ui.label(
                            RichText::new(
                                "Внимание: команда передаёт --authorize-spend и отправляет платные запросы в Pi.",
                            )
                            .size(12.0)
                            .color(LLM_FG),
                        );
                    }
                    ui.add_space(4.0);
                    ui.horizontal_wrapped(|ui| {
                        let confirm_fill = if armed.cost == CostClass::PaidLlm {
                            LLM_BTN
                        } else {
                            PRIMARY_BTN
                        };
                        if ui
                            .add_enabled(
                                !busy,
                                Button::new(RichText::new("Подтвердить запуск").color(TEXT_PRIMARY))
                                    .fill(confirm_fill),
                            )
                            .clicked()
                        {
                            self.error = self.start(armed.action, ctx).err();
                        }
                        if ui.button("Отмена (Esc)").clicked() {
                            self.disarm();
                        }
                    });
                });
            }
        });

        if let Some((action, state)) = clicked {
            self.arm_or_run(action, &state, ctx);
        }
    }

    fn render_saved_repeat(&mut self, ui: &mut Ui, ctx: &egui::Context) {
        let Some(repeat) = self.repeat.clone() else {
            return;
        };
        let directory = self.root.join(&repeat);
        let reg = self.active_registry().cloned();

        // Compact repeat & selected author summary strip (locked settings collapsed by default!)
        theme::surface_frame().show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.horizontal_wrapped(|ui| {
                if let Some(author) = self.author.as_deref() {
                    let disp = self.data.author_display(reg.as_ref(), author);
                    let stage = self.data.author_stage(author);
                    let (sbg, sfg) = stage_colors(stage);
                    ui.label(
                        RichText::new(&disp)
                            .size(15.0)
                            .strong()
                            .color(TEXT_PRIMARY),
                    );
                    theme::status_badge(ui, stage.label_ru(), sbg, sfg);
                }

                // Snapshot pointers in tabular monospace
                if self.data.state.is_object() {
                    let v2 = self.data.state["protocol_version"].as_u64() == Some(2);
                    let current_key = if v2 { "working_candidate" } else { "active" };
                    for (label, key) in [("v0", "v0"), ("Текущая", current_key), ("Чемпион", "champion")]
                    {
                        let hash = if key == "champion" && !v2 {
                            "—"
                        } else {
                            text(&self.data.state, key)
                        };
                        ui.label(
                            RichText::new(format!("{label}: {}", hash_label(hash)))
                                .monospace()
                                .size(12.0)
                                .color(TEXT_SECONDARY),
                        )
                        .on_hover_text(hash);
                    }
                    let usage = &self.data.state["usage"];
                    if usage.is_object() {
                        ui.label(
                            RichText::new(format!(
                                "Запросы: {} · правки: {} · тренировки: {}",
                                usage["requests"], usage["changes"], usage["training"]
                            ))
                            .monospace()
                            .size(12.0)
                            .color(TEXT_MUTED),
                        )
                        .on_hover_text(
                            "Счётчики из developer-state.json. Исправления запуска и откаты к ранним версиям тоже расходуют итерации.",
                        );
                    }
                }
            });

            // Quick artifact buttons + collapsible locked settings toggle
            ui.add_space(4.0);
            ui.horizontal_wrapped(|ui| {
                let mut artifacts = Artifacts {
                    root: &self.root,
                    directory: &directory,
                    error: &mut self.error,
                };
                if ui.button("Папка повтора").clicked() {
                    *artifacts.error = open_run_folder(artifacts.root, artifacts.directory).err();
                }
                for (val, file) in [
                    (&self.data.lock, LOCK),
                    (&self.data.schedule, SCHEDULE),
                    (&self.data.standing, STANDING),
                ] {
                    if val.is_object() {
                        artifacts.file(ui, file, Path::new(file));
                    }
                }
                if let Some(author) = self.author.as_deref()
                    && self.data.state.is_object()
                {
                    let st_path = PathBuf::from(format!("entrant-{author}")).join(STATE);
                    artifacts.file(ui, STATE, &st_path);
                }

                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    let toggle_text = if self.locked_settings_open {
                        "Скрыть параметры повтора ▲"
                    } else {
                        "Параметры повтора (закреплены) ▼"
                    };
                    if ui
                        .add(Button::new(RichText::new(toggle_text).size(12.0)))
                        .clicked()
                    {
                        self.locked_settings_open = !self.locked_settings_open;
                    }
                });
            });

            if self.locked_settings_open
                && let Some(reg) = &reg
            {
                ui.add_space(6.0);
                ui.separator();
                ui.add_space(4.0);
                ui.label(
                    RichText::new("Закреплено в league-lock.json (только чтение):")
                        .size(12.0)
                        .color(TEXT_MUTED),
                );
                for (i, entry) in rows(&reg["entrants"]).take(2).enumerate() {
                    let slot = text(entry, "name");
                    ui.label(
                        RichText::new(format!(
                            "Автор {}: {} ({})  ·  слот {}",
                            i + 1,
                            text(entry, "model"),
                            text(entry, "thinking"),
                            slot
                        ))
                        .size(12.5)
                        .color(TEXT_SECONDARY),
                    );
                }
                let limit = reg["iteration_limit"]
                    .as_u64()
                    .or(reg["training_cycles"].as_u64())
                    .unwrap_or(0);
                let opps: Vec<&str> = rows(&reg["training_opponents"])
                    .filter_map(Value::as_str)
                    .collect();
                let opp_text = if opps.is_empty() {
                    "по умолчанию".to_owned()
                } else {
                    opps.join(", ")
                };
                ui.label(
                    RichText::new(format!(
                        "Лимит итераций: {limit}  ·  Очередь обучения: {opp_text}"
                    ))
                    .size(12.5)
                    .color(TEXT_SECONDARY),
                );
            }
        });

        for error in &self.data.errors {
            ui.add_space(4.0);
            theme::callout_frame(ERROR_BG, ERROR_FG).show(ui, |ui| {
                ui.label(RichText::new(error).color(ERROR_FG));
            });
        }

        ui.add_space(8.0);
        self.render_action_bar(ui, ctx, false);
        ui.add_space(10.0);

        // Tabs directly above the fold on 1280x800
        let match_count = self.data.state["matches"].as_array().map_or(0, Vec::len);
        let (_, sched_total) = self.data.schedule_remaining();
        let league_label = if sched_total > 0 {
            format!("Отбор и лига ({sched_total})")
        } else {
            "Отбор и лига".to_owned()
        };
        ui.horizontal_wrapped(|ui| {
            ui.selectable_value(&mut self.active_tab, DeveloperTab::History, "История и diff");
            ui.selectable_value(
                &mut self.active_tab,
                DeveloperTab::Matches,
                format!("Тренировочные матчи ({match_count})"),
            );
            ui.selectable_value(&mut self.active_tab, DeveloperTab::League, league_label);
        });
        ui.add_space(6.0);

        let author_slot = self.author.clone();
        let author_label = author_slot
            .as_deref()
            .map(|a| self.data.author_display(reg.as_ref(), a))
            .unwrap_or_else(|| "—".to_owned());

        let mut artifacts = Artifacts {
            root: &self.root,
            directory: &directory,
            error: &mut self.error,
        };

        match self.active_tab {
            DeveloperTab::History => {
                if let Some(author) = &author_slot {
                    if self.data.state.is_object() {
                        let entrant = PathBuf::from(format!("entrant-{author}"));
                        history::show(
                            ui,
                            &self.data.state,
                            &entrant,
                            &author_label,
                            &mut self.history_newest_first,
                            &mut artifacts,
                        );
                    } else {
                        theme::surface_frame().show(ui, |ui| {
                            ui.set_min_width(ui.available_width());
                            ui.label(
                                RichText::new(format!(
                                    "Разработка автора {author_label} ещё не запускалась — developer-state.json отсутствует."
                                ))
                                .color(TEXT_SECONDARY),
                            );
                        });
                    }
                }
            }
            DeveloperTab::Matches => {
                if let Some(author) = &author_slot {
                    let entrant = PathBuf::from(format!("entrant-{author}"));
                    render_training_matches(ui, &self.data.state, &entrant, &mut artifacts);
                }
            }
            DeveloperTab::League => {
                if let Some(author) = &author_slot {
                    let entrant = PathBuf::from(format!("entrant-{author}"));
                    render_selection_panel(ui, &self.data, author, &entrant, &mut artifacts);
                    ui.add_space(10.0);
                }
                render_league(ui, &self.data, reg.as_ref(), &mut artifacts);
            }
        }
    }

    fn render_new_repeat(&mut self, ui: &mut Ui, ctx: &egui::Context) {
        let busy = self.busy();

        // Catalog status line
        match &self.catalog {
            None => {
                theme::callout_frame(INFO_BG, BORDER_ACCENT).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    ui.label(
                        RichText::new("Загружается локальный каталог моделей Pi и соперников…")
                            .color(INFO_FG),
                    );
                });
                ui.add_space(8.0);
            }
            Some(Err(error)) => {
                theme::callout_frame(ERROR_BG, ERROR_FG).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    ui.label(RichText::new(error).color(ERROR_FG));
                });
                ui.add_space(8.0);
            }
            Some(Ok(catalog)) => {
                let model_count = rows(&catalog["models"]).count();
                let opp_total = rows(&catalog["opponents"]).count();
                let opp_ready = rows(&catalog["opponents"])
                    .filter(|o| o["ready"] == true)
                    .count();
                ui.label(
                    RichText::new(format!(
                        "Подготовка нового повтора  ·  в локальном каталоге {model_count} моделей Pi и {opp_ready} из {opp_total} готовых соперников"
                    ))
                    .size(12.5)
                    .color(TEXT_SECONDARY),
                );
                ui.add_space(6.0);
            }
        }

        if let Some(registry) = self.active_registry().cloned() {
            // 1. Two authors (2-column responsive)
            let avail_w = ui.available_width();
            let two_cols = avail_w >= 660.0;
            let catalog_ok = self.catalog.as_ref().and_then(|r| r.as_ref().ok()).cloned();

            if two_cols {
                let col_w = (avail_w - 10.0) * 0.5;
                ui.horizontal_top(|ui| {
                    for index in 0..2 {
                        if let Some(entry) = rows(&registry["entrants"]).nth(index) {
                            ui.allocate_ui_with_layout(
                                egui::vec2(col_w, 0.0),
                                egui::Layout::top_down(egui::Align::Min),
                                |ui| {
                                    self.render_author_setup_card(
                                        ui,
                                        index,
                                        entry,
                                        catalog_ok.as_ref(),
                                        busy,
                                    );
                                },
                            );
                            if index == 0 {
                                ui.add_space(2.0);
                            }
                        }
                    }
                });
            } else {
                for (index, entry) in rows(&registry["entrants"]).take(2).enumerate() {
                    self.render_author_setup_card(ui, index, entry, catalog_ok.as_ref(), busy);
                    ui.add_space(6.0);
                }
            }

            // Factual warning if both slots use identical model + thinking
            if self.setup["entrants"][0]["model"] == self.setup["entrants"][1]["model"]
                && self.setup["entrants"][0]["thinking"] == self.setup["entrants"][1]["thinking"]
                && self.setup["entrants"][0]["model"].is_string()
            {
                ui.add_space(6.0);
                theme::callout_frame(UNAVAIL_BG, UNAVAIL_FG).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    ui.label(
                        RichText::new(
                            "Для обоих авторов выбрана одна и та же модель и уровень рассуждения — проверьте, что это соответствует цели повтора.",
                        )
                        .size(12.5)
                        .color(UNAVAIL_FG),
                    );
                });
            }

            ui.add_space(10.0);

            // 2. Iteration limit + Training opponents queue
            theme::surface_frame().show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                let mut cycles = registry["iteration_limit"]
                    .as_u64()
                    .or(registry["training_cycles"].as_u64())
                    .unwrap_or(0);
                let max_iter = catalog_ok
                    .as_ref()
                    .and_then(|c| c["max_iterations"].as_u64());

                ui.horizontal_wrapped(|ui| {
                    ui.label(
                        RichText::new("Лимит итераций на автора:")
                            .strong()
                            .color(TEXT_PRIMARY),
                    );
                    if let Some(max) = max_iter {
                        if ui
                            .add_enabled(!busy && cycles > 0, Button::new("−"))
                            .on_hover_text("Уменьшить лимит")
                            .clicked()
                        {
                            cycles -= 1;
                            self.setup["iteration_limit"] = Value::from(cycles);
                            self.disarm();
                        }
                        theme::mono_badge(
                            ui,
                            &format!("{cycles} из {max}"),
                            BG_CARD_ALT,
                            TEXT_PRIMARY,
                        );
                        if ui
                            .add_enabled(!busy && cycles < max, Button::new("+"))
                            .on_hover_text("Увеличить лимит")
                            .clicked()
                        {
                            cycles += 1;
                            self.setup["iteration_limit"] = Value::from(cycles);
                            self.disarm();
                        }
                    } else {
                        theme::mono_badge(ui, &cycles.to_string(), BG_CARD_ALT, TEXT_PRIMARY);
                    }
                    ui.label(
                        RichText::new(
                            "0 — только первая версия. Исправление запуска и откат тоже расходуют итерацию.",
                        )
                        .size(12.0)
                        .color(TEXT_MUTED),
                    );
                });

                ui.add_space(8.0);
                ui.separator();
                ui.add_space(6.0);

                let limit = cycles.saturating_add(1) as usize;
                let selected: Vec<Value> = self.setup["training_opponents"]
                    .as_array()
                    .cloned()
                    .unwrap_or_default();

                ui.horizontal_wrapped(|ui| {
                    ui.label(
                        RichText::new("Очередь тренировочных соперников")
                            .strong()
                            .color(TEXT_PRIMARY),
                    );
                    theme::mono_badge(
                        ui,
                        &format!("{} из {limit} макс.", selected.len()),
                        if selected.is_empty() || selected.len() > limit {
                            UNAVAIL_BG
                        } else {
                            BG_CARD_ALT
                        },
                        if selected.is_empty() || selected.len() > limit {
                            UNAVAIL_FG
                        } else {
                            TEXT_PRIMARY
                        },
                    );
                });

                if selected.is_empty() {
                    ui.label(
                        RichText::new("Выберите хотя бы одного готового соперника ниже.")
                            .size(12.5)
                            .color(UNAVAIL_FG),
                    );
                } else {
                    if selected.len() > limit {
                        ui.label(
                            RichText::new(format!(
                                "При текущем лимите итераций оставьте не больше {limit} соперников или увеличьте лимит."
                            ))
                            .size(12.5)
                            .color(UNAVAIL_FG),
                        );
                    }
                    let mut move_up: Option<usize> = None;
                    let mut move_down: Option<usize> = None;
                    let mut remove_idx: Option<usize> = None;
                    for (index, id) in selected.iter().enumerate() {
                        let opp = catalog_ok
                            .as_ref()
                            .and_then(|c| rows(&c["opponents"]).find(|o| &o["id"] == id));
                        ui.horizontal_wrapped(|ui| {
                            ui.label(
                                RichText::new(format!("{}.", index + 1))
                                    .monospace()
                                    .color(TEXT_MUTED),
                            );
                            if let Some(o) = opp {
                                theme::status_badge(
                                    ui,
                                    text(o, "race"),
                                    BG_CARD_ALT,
                                    TEXT_SECONDARY,
                                );
                                ui.label(RichText::new(text(o, "label")).color(TEXT_PRIMARY));
                                if o["ready"] != true {
                                    theme::status_badge(ui, "Недоступен", UNAVAIL_BG, UNAVAIL_FG);
                                }
                            } else {
                                ui.label(
                                    RichText::new(id.as_str().unwrap_or("—"))
                                        .monospace()
                                        .color(TEXT_PRIMARY),
                                );
                            }
                            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                                if ui.add_enabled(!busy, Button::new("Убрать")).clicked() {
                                    remove_idx = Some(index);
                                }
                                if ui
                                    .add_enabled(!busy && index + 1 < selected.len(), Button::new("↓"))
                                    .on_hover_text("Опустить в очереди")
                                    .clicked()
                                {
                                    move_down = Some(index);
                                }
                                if ui
                                    .add_enabled(!busy && index > 0, Button::new("↑"))
                                    .on_hover_text("Поднять в очереди")
                                    .clicked()
                                {
                                    move_up = Some(index);
                                }
                            });
                        });
                    }
                    if let Some(arr) = self.setup["training_opponents"].as_array_mut() {
                        if let Some(i) = remove_idx {
                            arr.remove(i);
                            self.disarm();
                        } else if let Some(i) = move_up
                            && i > 0
                        {
                            arr.swap(i, i - 1);
                            self.disarm();
                        } else if let Some(i) = move_down
                            && i + 1 < arr.len()
                        {
                            arr.swap(i, i + 1);
                            self.disarm();
                        }
                    }
                }

                // Dynamic race filter + search from live catalog
                if let Some(catalog) = &catalog_ok {
                    ui.add_space(6.0);
                    ui.separator();
                    ui.add_space(6.0);

                    let mut races: Vec<String> = Vec::new();
                    for o in rows(&catalog["opponents"]) {
                        if let Some(r) = o["race"].as_str()
                            && !races.iter().any(|x| x == r)
                        {
                            races.push(r.to_owned());
                        }
                    }
                    if !races.is_empty()
                        && self.training_race != "all"
                        && !races.iter().any(|r| r == &self.training_race)
                    {
                        self.training_race = races[0].clone();
                    }

                    ui.horizontal_wrapped(|ui| {
                        ui.selectable_value(&mut self.training_race, "all".to_owned(), "Все расы");
                        for race in &races {
                            let label = match race.as_str() {
                                "Terran" => "Терраны",
                                "Zerg" => "Зерги",
                                "Protoss" => "Протоссы",
                                other => other,
                            };
                            ui.selectable_value(&mut self.training_race, race.clone(), label);
                        }
                        ui.add_space(8.0);
                        ui.add(
                            egui::TextEdit::singleline(&mut self.opponent_search)
                                .hint_text("Поиск соперника…")
                                .desired_width(180.0),
                        );
                        if !self.opponent_search.is_empty() && ui.button("×").clicked() {
                            self.opponent_search.clear();
                        }
                    });

                    ui.add_space(4.0);
                    let query = self.opponent_search.to_lowercase();
                    let selected_race = self.training_race.clone();
                    let current_selected: Vec<Value> = self.setup["training_opponents"]
                        .as_array()
                        .cloned()
                        .unwrap_or_default();

                    ScrollArea::vertical()
                        .id_salt(("training_picker", &selected_race))
                        .max_height(165.0)
                        .show(ui, |ui| {
                            let mut shown = 0usize;
                            for opponent in rows(&catalog["opponents"]).filter(|o| {
                                (selected_race == "all" || o["race"] == selected_race)
                                    && (query.is_empty()
                                        || text(o, "label").to_lowercase().contains(&query)
                                        || text(o, "id").to_lowercase().contains(&query))
                            }) {
                                shown += 1;
                                let id = &opponent["id"];
                                let mut checked = current_selected.contains(id);
                                let ready = opponent["ready"] == true;
                                let enabled = !busy
                                    && (checked || (ready && current_selected.len() < limit));
                                ui.horizontal_wrapped(|ui| {
                                    if ui
                                        .add_enabled(
                                            enabled,
                                            egui::Checkbox::new(
                                                &mut checked,
                                                text(opponent, "label"),
                                            ),
                                        )
                                        .changed()
                                    {
                                        let opponents = self.setup["training_opponents"]
                                            .as_array_mut()
                                            .unwrap();
                                        if checked {
                                            opponents.push(id.clone());
                                        } else {
                                            opponents.retain(|v| v != id);
                                        }
                                        self.disarm();
                                    }
                                    if selected_race == "all" {
                                        theme::status_badge(
                                            ui,
                                            text(opponent, "race"),
                                            BG_CARD_ALT,
                                            TEXT_MUTED,
                                        );
                                    }
                                    if let Some(reason) = opponent["reason"]
                                        .as_str()
                                        .filter(|s| !s.is_empty())
                                    {
                                        ui.label(
                                            RichText::new(reason).size(12.0).color(UNAVAIL_FG),
                                        );
                                    }
                                });
                            }
                            if shown == 0 {
                                ui.label(
                                    RichText::new("По этому фильтру соперники не найдены.")
                                        .size(12.5)
                                        .color(TEXT_MUTED),
                                );
                            }
                        });
                }

                ui.add_space(4.0);
                ui.label(
                    RichText::new(
                        "Одна версия — один тренировочный матч. Оба автора идут по очереди сверху вниз; после последнего соперника цикл повторяется.",
                    )
                    .size(12.0)
                    .color(TEXT_MUTED),
                );
            });
        }

        ui.add_space(10.0);
        self.render_action_bar(ui, ctx, true);
    }

    fn render_author_setup_card(
        &mut self,
        ui: &mut Ui,
        index: usize,
        entry: &Value,
        catalog_ok: Option<&Value>,
        busy: bool,
    ) {
        let slot = text(entry, "name");
        let is_selected = self.author.as_deref() == Some(slot);
        let border = if is_selected {
            BORDER_ACCENT
        } else {
            BORDER_SUBTLE
        };
        Frame::new()
            .fill(BG_CARD)
            .stroke(Stroke::new(1.0, border))
            .corner_radius(egui::CornerRadius::same(8))
            .inner_margin(Margin::same(12))
            .show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.push_id(("author_slot", index), |ui| {
                    ui.horizontal_wrapped(|ui| {
                        if ui
                            .add_enabled(
                                !busy,
                                Button::new(format!("Автор {}", index + 1)).selected(is_selected),
                            )
                            .clicked()
                        {
                            self.disarm();
                            self.author = Some(slot.to_owned());
                            self.refresh_data();
                        }
                        if is_selected {
                            theme::status_badge(ui, "Активен для запуска", BG_SELECTED, INFO_FG);
                        }
                        ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                            ui.label(
                                RichText::new(format!("слот: {slot}"))
                                    .monospace()
                                    .size(11.5)
                                    .color(TEXT_MUTED),
                            );
                        });
                    });

                    ui.add_space(6.0);
                    ui.add_enabled_ui(!busy, |ui| {
                        if let Some(catalog) = catalog_ok {
                            let current = text(&self.setup["entrants"][index], "model").to_owned();
                            let combo_w = (ui.available_width() - 8.0).clamp(220.0, 380.0);
                            egui::ComboBox::from_id_salt("model")
                                .selected_text(&current)
                                .width(combo_w)
                                .show_ui(ui, |ui| {
                                    ui.horizontal(|ui| {
                                        ui.add(
                                            egui::TextEdit::singleline(
                                                &mut self.model_search[index],
                                            )
                                            .hint_text("Поиск модели Pi…")
                                            .desired_width((combo_w - 42.0).max(160.0)),
                                        );
                                        if !self.model_search[index].is_empty()
                                            && ui.button("×").clicked()
                                        {
                                            self.model_search[index].clear();
                                        }
                                    });
                                    let query = self.model_search[index].to_lowercase();
                                    let mut count = 0;
                                    for model in rows(&catalog["models"]).filter(|m| {
                                        text(m, "model").to_lowercase().contains(&query)
                                    }) {
                                        count += 1;
                                        let id = text(model, "model");
                                        if ui.selectable_label(current == id, id).clicked() {
                                            let effort =
                                                self.setup["entrants"][index]["thinking"].clone();
                                            self.setup["entrants"][index]["model"] =
                                                model["model"].clone();
                                            if !rows(&model["efforts"]).any(|e| e == &effort) {
                                                self.setup["entrants"][index]["thinking"] =
                                                    model["efforts"][0].clone();
                                            }
                                            self.model_search[index].clear();
                                            self.disarm();
                                        }
                                    }
                                    if count == 0 {
                                        ui.label(
                                            RichText::new("Моделей по этому запросу нет.")
                                                .color(TEXT_MUTED),
                                        );
                                    }
                                });

                            ui.add_space(4.0);
                            let entrant_val = &mut self.setup["entrants"][index];
                            if let Some(model) =
                                rows(&catalog["models"]).find(|m| m["model"] == entrant_val["model"])
                            {
                                let prev = entrant_val["thinking"].clone();
                                egui::ComboBox::from_id_salt("effort")
                                    .selected_text(format!(
                                        "Рассуждение: {}",
                                        text(entrant_val, "thinking")
                                    ))
                                    .show_ui(ui, |ui| {
                                        for effort in rows(&model["efforts"]) {
                                            ui.selectable_value(
                                                &mut entrant_val["thinking"],
                                                effort.clone(),
                                                effort.as_str().unwrap_or("—"),
                                            );
                                        }
                                    });
                                if entrant_val["thinking"] != prev {
                                    self.disarm();
                                }
                            } else {
                                ui.label(
                                    RichText::new(
                                        "Этой модели нет в текущем каталоге Pi. Выберите доступную.",
                                    )
                                    .size(12.0)
                                    .color(UNAVAIL_FG),
                                );
                            }
                        } else {
                            ui.label(
                                RichText::new(format!(
                                    "{} ({})",
                                    text(entry, "model"),
                                    text(entry, "thinking")
                                ))
                                .color(TEXT_SECONDARY),
                            );
                        }
                    });
                });
            });
    }
}

fn action_tooltip(state: &ActionState) -> String {
    let mut parts = vec![
        format!("Тип: {}", state.cost.badge_ru()),
        format!("Объём: {}", state.scope),
    ];
    if let Some(reason) = &state.reason {
        parts.push(format!("Недоступно: {reason}"));
    }
    parts.join("\n")
}

fn process(ui: &mut Ui, job: &Job) {
    theme::surface_frame().show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        ui.horizontal_wrapped(|ui| {
            ui.label(
                RichText::new(job.action.title_ru())
                    .strong()
                    .color(TEXT_PRIMARY),
            );
            match &job.outcome {
                None => {
                    let secs = job.started.elapsed().as_secs();
                    theme::mono_badge(
                        ui,
                        &format!("Выполняется {:02}:{:02}", secs / 60, secs % 60),
                        INFO_BG,
                        INFO_FG,
                    );
                }
                Some(Ok(status)) if status.success() => {
                    theme::status_badge(ui, "Готово · код 0", READY_BG, READY_FG);
                }
                Some(Ok(status)) => {
                    theme::status_badge(ui, &format!("Ошибка · {status}"), ERROR_BG, ERROR_FG);
                }
                Some(Err(_)) => {
                    theme::status_badge(ui, "Ошибка запуска", ERROR_BG, ERROR_FG);
                }
            }
        });
        if job.action != Action::Check {
            ui.label(
                RichText::new(format!("{} · {}", job.action.cli(), job.target))
                    .monospace()
                    .size(11.5)
                    .color(TEXT_MUTED),
            );
        }
        match &job.outcome {
            Some(Ok(status)) if !status.success() => {
                if let Some((_, line)) = job
                    .log
                    .iter()
                    .rev()
                    .find(|(stderr, line)| *stderr && !line.trim().is_empty())
                {
                    ui.label(RichText::new(line).size(12.0).color(ERROR_FG));
                }
            }
            Some(Err(error)) => {
                ui.label(RichText::new(error).size(12.0).color(ERROR_FG));
            }
            _ => {}
        }

        if let Some(report) = &job.readiness
            && let Some(entry) =
                rows(&report["results"]).find(|r| r["name"].as_str() == Some(&job.target))
        {
            ui.add_space(6.0);
            ui.separator();
            ui.add_space(4.0);
            if entry["ready"].as_bool() == Some(true) {
                theme::status_badge(ui, "Автор готов", READY_BG, READY_FG);
            } else {
                theme::status_badge(ui, "Автор не готов", UNAVAIL_BG, UNAVAIL_FG);
            }
            ui.label(
                RichText::new(format!(
                    "{} · Pi {}",
                    text(entry, "model"),
                    text(report, "pi_version")
                ))
                .size(12.5)
                .color(TEXT_PRIMARY),
            );
            ui.label(
                RichText::new(format!("Авторизация: {}", text(entry, "auth_status")))
                    .size(12.0)
                    .color(TEXT_SECONDARY),
            );
            if let Some(reason) = entry["auth_reason"].as_str() {
                ui.label(RichText::new(reason).size(12.0).color(UNAVAIL_FG));
            }
            for (label, field) in [
                ("Модель в каталоге", "exact_model_available"),
                ("Поддержка thinking", "thinking_supported"),
                ("Изолированный RPC", "empty_rpc_commands_and_context"),
            ] {
                let value = match entry[field].as_bool() {
                    Some(true) => "да",
                    Some(false) => "нет",
                    None => "—",
                };
                ui.label(
                    RichText::new(format!("{label}: {value}"))
                        .size(12.0)
                        .color(TEXT_SECONDARY),
                );
            }
        }

        if !job.log.is_empty() {
            ui.add_space(6.0);
            egui::CollapsingHeader::new(format!("Вывод процесса ({})", job.log.len()))
                .default_open(false)
                .show(ui, |ui| {
                    for (stderr, line) in job.log.iter().rev() {
                        ui.label(
                            RichText::new(line)
                                .monospace()
                                .size(11.5)
                                .color(if *stderr { UNAVAIL_FG } else { TEXT_PRIMARY }),
                        );
                    }
                });
        }
    });
}

struct Artifacts<'a> {
    root: &'a Path,
    directory: &'a Path,
    error: &'a mut Option<String>,
}

impl Artifacts<'_> {
    fn file_exists(&self, rel: &Path) -> bool {
        let abs = self.directory.join(rel);
        verify_run_inside_runs_root(self.root, self.directory)
            .and_then(|run| verify_path_inside_run(&run, &abs))
            .is_ok_and(|p| p.is_file())
    }

    fn file(&mut self, ui: &mut Ui, label: &str, path: &Path) {
        let exists = self.file_exists(path);
        let tip = if exists {
            format!("Показать в Проводнике: {}", path.display())
        } else {
            format!("Файл отсутствует на диске: {}", path.display())
        };
        if ui
            .add_enabled(exists, Button::new(label))
            .on_hover_text(tip)
            .clicked()
        {
            *self.error = reveal_run_file(self.root, self.directory, path).err();
        }
    }

    fn match_files_inline(&mut self, ui: &mut Ui, path: &Path, row: &Value) {
        self.file(ui, "Результат", &path.join("result.json"));
        if let Some(replay) = row["replay"].as_str().filter(|s| !s.is_empty()) {
            self.file(ui, "Реплей", &path.join(replay));
        }
    }

    fn match_files(&mut self, ui: &mut Ui, path: &Path, row: &Value) {
        ui.horizontal_wrapped(|ui| {
            self.match_files_inline(ui, path, row);
        });
    }
}

fn render_training_matches(
    ui: &mut Ui,
    state: &Value,
    entrant: &Path,
    artifacts: &mut Artifacts<'_>,
) {
    let Some(matches) = state["matches"].as_array().filter(|m| !m.is_empty()) else {
        theme::surface_frame().show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.label(
                RichText::new("Тренировочные матчи для выбранного автора ещё не сохранены.")
                    .color(TEXT_SECONDARY),
            );
        });
        return;
    };

    for row in matches.iter().rev() {
        let id = text(row, "match_id");
        let hash = text(row, "hash");
        let opponent = &row["training_opponent"];
        let opp_label = opponent["label"].as_str().unwrap_or(id);
        let race = opponent["race"].as_str().unwrap_or("—");
        let (out_ru, obg, ofg) = theme::localize_outcome(text(row, "outcome"));
        let status_ru = theme::localize_status(text(row, "status"));
        let dur = theme::format_game_loop(row["game_loop"].as_u64());

        theme::surface_frame().show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.horizontal_wrapped(|ui| {
                theme::status_badge(ui, out_ru, obg, ofg);
                ui.label(
                    RichText::new(format!("{opp_label} ({race})"))
                        .strong()
                        .color(TEXT_PRIMARY),
                );
                ui.label(
                    RichText::new(format!("· {status_ru} · {dur}"))
                        .monospace()
                        .size(12.0)
                        .color(TEXT_SECONDARY),
                );
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    ui.label(
                        RichText::new(format!("версия {}", hash_label(hash)))
                            .monospace()
                            .size(12.0)
                            .color(TEXT_MUTED),
                    )
                    .on_hover_text(hash);
                });
            });
            history::show_match_diagnostics(ui, row);
            ui.add_space(4.0);
            artifacts.match_files(ui, &entrant.join(id), row);
        });
        ui.add_space(6.0);
    }
}

fn render_selection_panel(
    ui: &mut Ui,
    data: &RepeatData,
    author: &str,
    entrant: &Path,
    artifacts: &mut Artifacts<'_>,
) {
    theme::surface_frame().show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        let (remaining, nominated) = data.selection_pending_for(author);
        ui.horizontal_wrapped(|ui| {
            ui.label(
                RichText::new("Отборочная панель чемпиона")
                    .size(15.0)
                    .strong()
                    .color(TEXT_PRIMARY),
            );
            if let Some(pid) = data.lock["experiment"]["panel"]["id"].as_str() {
                theme::mono_badge(ui, pid, BG_CARD_ALT, TEXT_SECONDARY);
            }
            if nominated > 0 {
                let done = nominated.saturating_sub(remaining);
                theme::mono_badge(
                    ui,
                    &format!("Оценено версий: {done}/{nominated}"),
                    if remaining == 0 { READY_BG } else { UNAVAIL_BG },
                    if remaining == 0 { READY_FG } else { UNAVAIL_FG },
                );
            }
            if data.panel.is_object() {
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    artifacts.file(ui, PANEL, &entrant.join(PANEL));
                });
            }
        });

        if !data.panel.is_object() {
            ui.add_space(4.0);
            ui.label(
                RichText::new(if nominated > 0 {
                    "Отбор ещё не запускался (panel.json отсутствует). Нажмите «Провести отбор» — матчи пройдут без LLM."
                } else {
                    "Нет допущенных версий для отборочной панели."
                })
                .size(12.5)
                .color(TEXT_SECONDARY),
            );
            return;
        }

        ui.add_space(6.0);
        for candidate in rows(&data.panel["candidates"]) {
            let hash = text(candidate, "hash");
            let header = format!(
                "{}  ·  {}/{} матчей  ·  {} очков",
                hash_label(hash),
                candidate["played"],
                candidate["total"],
                candidate["points"]
            );
            egui::CollapsingHeader::new(RichText::new(header).monospace())
                .id_salt(("panel-cand", hash))
                .show(ui, |ui| {
                    for (id, row) in fields(&candidate["fixtures"]) {
                        let (out_ru, obg, ofg) = theme::localize_outcome(text(row, "outcome"));
                        ui.horizontal_wrapped(|ui| {
                            theme::status_badge(ui, out_ru, obg, ofg);
                            ui.label(
                                RichText::new(format!(
                                    "{} · {}",
                                    hash_label(id),
                                    theme::localize_status(text(row, "status"))
                                ))
                                .monospace()
                                .size(12.0),
                            );
                        });
                        history::show_match_diagnostics(ui, row);
                        if let Some(path) = row["artifact"].as_str() {
                            artifacts.match_files(ui, &entrant.join(path), row);
                        }
                    }
                });
        }
    });
}

fn render_league(
    ui: &mut Ui,
    data: &RepeatData,
    fallback_reg: Option<&Value>,
    artifacts: &mut Artifacts<'_>,
) {
    theme::surface_frame().show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        ui.label(
            RichText::new("Игры лиги и эталонные матчи")
                .size(15.0)
                .strong()
                .color(TEXT_PRIMARY),
        );
        ui.add_space(4.0);

        fixture_progress(ui, data, "Личные встречи", "games", "fixtures");
        fixture_progress(
            ui,
            data,
            "Матчи с эталоном",
            "reference_games",
            "reference_fixtures",
        );

        let standing = &data.standing;
        let provenance = standing
            .get("champion_provenance")
            .unwrap_or(&data.schedule["champion_provenance"]);
        for (slot, row) in fields(provenance) {
            let hash = text(row, "champion");
            let name = data.author_display(fallback_reg, slot);
            ui.label(
                RichText::new(format!("{name} · замороженный чемпион: {}", hash_label(hash)))
                    .monospace()
                    .size(12.5)
                    .color(TEXT_PRIMARY),
            )
            .on_hover_text(format!("{slot}: {hash}"));
        }

        let did_not_qualify = standing
            .get("did_not_qualify")
            .unwrap_or(&data.schedule["did_not_qualify"]);
        for (slot, reason) in fields(did_not_qualify) {
            let name = data.author_display(fallback_reg, slot);
            ui.label(
                RichText::new(format!(
                    "{name} · не прошёл отбор: {}",
                    reason.as_str().unwrap_or("—")
                ))
                .color(UNAVAIL_FG),
            );
        }

        if !standing.is_object() {
            ui.label(
                RichText::new("Таблица и результаты лиги появятся в standing.json после заморозки и запуска расписания.")
                    .size(12.5)
                    .color(TEXT_SECONDARY),
            );
            return;
        }

        ui.add_space(6.0);
        let non_rating = standing["non_rating"].as_bool() == Some(true);
        let complete = standing["complete"].as_bool() == Some(true);
        ui.horizontal_wrapped(|ui| {
            if complete {
                theme::status_badge(ui, "Серия завершена", READY_BG, READY_FG);
            } else {
                theme::status_badge(ui, "Серия не завершена", UNAVAIL_BG, UNAVAIL_FG);
            }
            if non_rating {
                theme::status_badge(ui, "Без рейтинга", BG_CARD_ALT, TEXT_SECONDARY);
            }
        });

        ui.add_space(6.0);
        standings(
            ui,
            "developer_standings",
            &standing["standings"],
            data,
            fallback_reg,
            complete && !non_rating,
        );
        league_matches(
            ui,
            "Матчи лиги",
            &standing["fixtures"],
            data,
            fallback_reg,
            artifacts,
        );

        if standing["reference_standings"].is_object() || standing["reference_fixtures"].is_object() {
            ui.add_space(10.0);
            let label = match standing["reference_complete"].as_bool() {
                Some(true) => "Матчи с эталоном · завершены",
                Some(false) => "Матчи с эталоном · не завершены",
                None => "Матчи с эталоном",
            };
            ui.label(RichText::new(label).strong().color(TEXT_PRIMARY));
            standings(
                ui,
                "developer_reference_standings",
                &standing["reference_standings"],
                data,
                fallback_reg,
                false,
            );
            league_matches(
                ui,
                "Матчи с эталоном",
                &standing["reference_fixtures"],
                data,
                fallback_reg,
                artifacts,
            );
        }
    });
}

fn fixture_progress(ui: &mut Ui, data: &RepeatData, label: &str, games: &str, fixtures: &str) {
    if let Some(games) = data.schedule[games].as_array() {
        let played = fields(&data.standing[fixtures])
            .filter(|(_, row)| row["outcome"].is_string())
            .count();
        ui.label(
            RichText::new(format!("{label}: {played} из {} с результатом", games.len()))
                .monospace()
                .size(12.5)
                .color(TEXT_SECONDARY),
        );
    }
}

fn standings(
    ui: &mut Ui,
    id: &str,
    standings: &Value,
    data: &RepeatData,
    fallback_reg: Option<&Value>,
    show_tier: bool,
) {
    if !standings.as_object().is_some_and(|rows| !rows.is_empty()) {
        return;
    }
    egui::Grid::new(id)
        .striped(true)
        .spacing([14.0, 6.0])
        .show(ui, |ui| {
            for title in ["Участник", "W / D / L", "Очки"] {
                ui.strong(title);
            }
            if show_tier {
                ui.strong("Тир");
            }
            ui.strong("Тех. поражения");
            ui.end_row();
            for (slot, row) in fields(standings) {
                let display = data.author_display(fallback_reg, slot);
                ui.label(&display).on_hover_text(slot);
                ui.monospace(format!(
                    "{} / {} / {}",
                    row["wins"], row["draws"], row["losses"]
                ));
                ui.monospace(row["points"].to_string());
                if show_tier {
                    ui.monospace(text(row, "tier"));
                }
                ui.monospace(row["technical_losses"].to_string());
                ui.end_row();
            }
        });
}

fn league_matches(
    ui: &mut Ui,
    label: &str,
    fixtures: &Value,
    data: &RepeatData,
    fallback_reg: Option<&Value>,
    artifacts: &mut Artifacts<'_>,
) {
    if let Some(fixtures) = fixtures.as_object().filter(|f| !f.is_empty()) {
        ui.add_space(6.0);
        egui::CollapsingHeader::new(format!("{label} · {}", fixtures.len())).show(ui, |ui| {
            for (id, row) in fixtures {
                let fixture = &row["fixture"];
                let a = data.author_short(fallback_reg, text(fixture, "a"));
                let b = data.author_short(fallback_reg, text(fixture, "b"));
                let title = format!(
                    "{a} vs {b} · {} · {}",
                    text(fixture, "scenario"),
                    theme::localize_status(text(row, "status"))
                );
                egui::CollapsingHeader::new(title)
                    .id_salt(("league-match", id))
                    .show(ui, |ui| {
                        for (side, key) in [("a", "hash_a"), ("b", "hash_b")] {
                            let name = data.author_display(fallback_reg, text(fixture, side));
                            let hash = text(fixture, key);
                            ui.label(
                                RichText::new(format!("{name}: {}", hash_label(hash)))
                                    .monospace()
                                    .size(12.0),
                            )
                            .on_hover_text(hash);
                        }
                        let outcome = match row["outcome"].as_str() {
                            Some(side @ ("a" | "b")) => {
                                data.author_display(fallback_reg, text(fixture, side))
                            }
                            Some("draw") => "Ничья".to_owned(),
                            _ => "Нет результата".to_owned(),
                        };
                        ui.label(format!("Исход: {outcome}"));
                        history::show_match_diagnostics(ui, row);
                        if let Some(path) = row["artifact"].as_str() {
                            artifacts.match_files(ui, Path::new(path), row);
                        }
                    });
            }
        });
    }
}
