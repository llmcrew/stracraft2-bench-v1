"""Read-only companion status window, terminal instructions, and Windows SC2 window helpers.

Invariant: This UI NEVER plays the game, NEVER sends actions to StarCraft II, NEVER reads
human gameplay inputs, and NEVER displays fog-of-war or model internal state during a match.
"""
import ctypes
from ctypes import wintypes
import platform
import queue
import sys
import threading

CONTROLS_GUIDE = {
    'how_to_play': (
        'Играйте в нативном окне StarCraft II мышью и клавиатурой со своим туманом войны '
        '(локальный матч без Battle.net). Этот интерфейс и терминал в игру не играют.'
    ),
    'how_to_finish': (
        'Доиграйте до победы/поражения или сдавайтесь штатно через игровое меню SC2: '
        'F10 → Surrender (исход фиксирует StarCraft II).'
    ),
    'how_to_exit': (
        'Досрочный выход: Alt+F4 в окне StarCraft II, Ctrl+C в терминале или '
        'кнопка «Завершить матч и выйти» в окне статуса.'
    ),
    'league_note': (
        'Режим human_realtime (вне рейтинга пошаговой лиги: league_eligible=False, ranked=False). '
        'Просроченные ответы LLM в реальном времени отсекаются; человеческий ввод в LLM не передаётся.'
    ),
}


def format_instructions(
    *,
    match_id,
    map_name,
    model_name,
    decision_deadline_seconds,
    max_stale_loops,
):
    lines = [
        '=' * 78,
        'LLM Battleground — Human (Native SC2 Window) vs LLM Commander [REALTIME]',
        '=' * 78,
        f'Матч (match_id): {match_id}',
        f'Карта:           {map_name}',
        f'Соперник (LLM):  {model_name}',
        f'Режим:           human_realtime (вне рейтинга пошаговой лиги, локально без Battle.net)',
        f'Отсечка LLM:     дедлайн {decision_deadline_seconds:.1f}s / не старше {max_stale_loops} game_loop',
        '-' * 78,
        f'КАК ИГРАТЬ:      {CONTROLS_GUIDE["how_to_play"]}',
        f'КАК ЗАКОНЧИТЬ:   {CONTROLS_GUIDE["how_to_finish"]}',
        f'КАК ВЫЙТИ:       {CONTROLS_GUIDE["how_to_exit"]}',
        f'ПРАВИЛА РЕЖИМА:  {CONTROLS_GUIDE["league_note"]}',
        '=' * 78,
    ]
    return '\n'.join(lines)


def print_instructions(**kwargs):
    text = format_instructions(**kwargs)
    print(text, flush=True)
    return text


def tag_sc2_window(pid, title, *, hide=False):
    """Label the native human window or hide the model window by process ID."""
    if platform.system() != 'Windows' or not pid:
        return 0
    try:
        user32 = ctypes.windll.user32
        user32.IsWindowVisible.argtypes = (wintypes.HWND,)
        user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        user32.SetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPCWSTR)
        user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
        matched = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def enum_cb(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            owner_pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner_pid))
            if owner_pid.value == int(pid):
                matched.append(hwnd)
            return True

        user32.EnumWindows(enum_cb, 0)
        for hwnd in matched:
            user32.SetWindowTextW(hwnd, str(title))
            if hide:
                user32.ShowWindow(hwnd, 0)  # SW_HIDE
        return len(matched)
    except Exception:
        return 0


def _show_window_no_activate(root):
    """Show a Tkinter window without stealing keyboard/mouse focus on Windows."""
    root.update_idletasks()
    if platform.system() == 'Windows':
        try:
            user32 = ctypes.windll.user32
            user32.GetParent.argtypes = (wintypes.HWND,)
            user32.GetParent.restype = wintypes.HWND
            user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
            hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
            user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
            return
        except Exception:
            pass
    root.deiconify()


class CompanionWindow:
    """Read-only non-focus-stealing Tkinter status & instructions panel.

    NEVER touches StarCraft II, NEVER sends actions, NEVER exposes fog-of-war or model orders.
    Provides only match instructions, public timer/deadline counters, and an Abort/Exit signal.
    """

    def __init__(
        self,
        *,
        match_id,
        map_name,
        model_name,
        decision_deadline_seconds,
        max_stale_loops,
        on_abort=None,
        auto_close_seconds=None,
        preview_only=False,
    ):
        self.match_id = str(match_id)
        self.map_name = str(map_name)
        self.model_name = str(model_name)
        self.decision_deadline_seconds = float(decision_deadline_seconds)
        self.max_stale_loops = int(max_stale_loops)
        self._on_abort = on_abort
        self._auto_close_seconds = auto_close_seconds
        self._preview_only = bool(preview_only)

        self._queue = queue.Queue()
        self._ready = threading.Event()
        self._closed = threading.Event()
        self._thread = None
        self.started = False
        self.error = None

    def start(self, *, wait_seconds=2.0):
        if self._thread is not None:
            return self.started
        self._thread = threading.Thread(target=self._run, name='sc2-human-hud', daemon=True)
        self._thread.start()
        self._ready.wait(timeout=wait_seconds)
        return self.started

    def update_status(
        self,
        *,
        phase=None,
        game_loop=None,
        rounds_started=None,
        rounds_expired=None,
        note=None,
    ):
        if not self.started or self._closed.is_set():
            return
        self._queue.put({
            'kind': 'update',
            'phase': phase,
            'game_loop': game_loop,
            'rounds_started': rounds_started,
            'rounds_expired': rounds_expired,
            'note': note,
        })

    def close(self, *, timeout=3.0):
        self._queue.put({'kind': 'close'})
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        self._closed.set()

    def _trigger_abort(self):
        if callable(self._on_abort):
            try:
                self._on_abort()
            except Exception:
                pass

    def _run(self):
        try:
            import tkinter as tk
            from tkinter import ttk
        except Exception as exc:
            self.error = f'{type(exc).__name__}: {exc}'
            self._ready.set()
            self._closed.set()
            return

        try:
            root = tk.Tk()
        except Exception as exc:
            self.error = f'{type(exc).__name__}: {exc}'
            self._ready.set()
            self._closed.set()
            return

        try:
            root.withdraw()
            title_suffix = ' [Предпросмотр / Проверка]' if self._preview_only else ''
            root.title(f'LLM Battleground — Human Realtime Status{title_suffix}')
            root.geometry('540x430+24+24')
            root.resizable(False, False)

            frame = ttk.Frame(root, padding=14)
            frame.pack(fill='both', expand=True)

            ttk.Label(
                frame,
                text='Human vs LLM Commander (Local Realtime — вне пошаговой лиги)',
                font=('Segoe UI', 10, 'bold'),
                wraplength=500,
            ).pack(anchor='w', pady=(0, 8))

            meta_text = (
                f'Match ID: {self.match_id}\n'
                f'Карта: {self.map_name}\n'
                f'LLM Commander: {self.model_name}\n'
                f'Дедлайн LLM: {self.decision_deadline_seconds:.1f}s / {self.max_stale_loops} game_loop | '
                f'Рейтинг лиги: НЕТ (unranked)'
            )
            ttk.Label(frame, text=meta_text, justify='left', wraplength=500).pack(anchor='w', pady=(0, 8))

            status_var = tk.StringVar(
                value='Статус: Предпросмотр (автозакрытие, ввод не требуется)'
                if self._preview_only
                else 'Статус: Подготовка локальных клиентов StarCraft II...'
            )
            clock_var = tk.StringVar(value='Игровой цикл: — | Раунды LLM: 0 | Отсечено просроченных: 0')
            ttk.Label(frame, textvariable=status_var, font=('Segoe UI', 9, 'bold'), wraplength=500).pack(anchor='w')
            ttk.Label(frame, textvariable=clock_var, wraplength=500).pack(anchor='w', pady=(2, 10))

            guide_box = ttk.LabelFrame(frame, text='Инструкция (UI сам в игру не играет)', padding=10)
            guide_box.pack(fill='both', expand=True, pady=(0, 10))
            guide_text = (
                f'• Как играть:\n  {CONTROLS_GUIDE["how_to_play"]}\n\n'
                f'• Как закончить партию:\n  {CONTROLS_GUIDE["how_to_finish"]}\n\n'
                f'• Как выйти:\n  {CONTROLS_GUIDE["how_to_exit"]}\n\n'
                f'• Приватность и честность:\n  {CONTROLS_GUIDE["league_note"]}'
            )
            ttk.Label(guide_box, text=guide_text, justify='left', wraplength=480).pack(anchor='w')

            btn_row = ttk.Frame(frame)
            btn_row.pack(fill='x')

            def on_abort_click():
                status_var.set('Статус: Запрошен выход — завершение матча и сохранение артефактов...')
                self._trigger_abort()
                if self._preview_only:
                    root.destroy()

            def on_wm_close():
                if not self._preview_only:
                    self._trigger_abort()
                root.destroy()

            root.protocol('WM_DELETE_WINDOW', on_wm_close)
            btn_label = 'Закрыть предпросмотр' if self._preview_only else 'Завершить матч и выйти (Abort)'
            ttk.Button(btn_row, text=btn_label, command=on_abort_click).pack(side='right')

            state = {'rounds': 0, 'expired': 0, 'loop': None}

            def poll_queue():
                try:
                    while True:
                        msg = self._queue.get_nowait()
                        if msg['kind'] == 'close':
                            root.destroy()
                            return
                        if msg['kind'] == 'update':
                            if msg.get('phase'):
                                note = f" ({msg['note']})" if msg.get('note') else ''
                                status_var.set(f"Статус: {msg['phase']}{note}")
                            if msg.get('game_loop') is not None:
                                state['loop'] = int(msg['game_loop'])
                            if msg.get('rounds_started') is not None:
                                state['rounds'] = int(msg['rounds_started'])
                            if msg.get('rounds_expired') is not None:
                                state['expired'] = int(msg['rounds_expired'])
                            if state['loop'] is None:
                                loop_text = '—'
                            else:
                                secs = int(state['loop'] / 22.4)
                                loop_text = f"{state['loop']} ({secs // 60:02d}:{secs % 60:02d})"
                            clock_var.set(
                                f"Игровой цикл: {loop_text} | "
                                f"Раунды LLM: {state['rounds']} | Отсечено просроченных: {state['expired']}"
                            )
                except queue.Empty:
                    pass
                root.after(100, poll_queue)

            _show_window_no_activate(root)
            self.started = True
            self._ready.set()

            if self._auto_close_seconds is not None:
                root.after(max(100, int(float(self._auto_close_seconds) * 1000)), root.destroy)
            root.after(100, poll_queue)
            root.mainloop()
        except Exception as exc:
            self.error = f'{type(exc).__name__}: {exc}'
            if not self._ready.is_set():
                self._ready.set()
        finally:
            self._closed.set()


def preview_window(seconds=1.5, *, map_name='BelShirVestigeLE.SC2Map', model_name='preview_only_no_match'):
    """Open a brief, non-focus-stealing read-only companion status window and auto-close it.

    Requires NO user actions, steals NO focus/input, launches NO SC2 client, and starts NO match.
    """
    hud = CompanionWindow(
        match_id='ui-preview',
        map_name=map_name,
        model_name=model_name,
        decision_deadline_seconds=10.0,
        max_stale_loops=336,
        auto_close_seconds=seconds,
        preview_only=True,
    )
    started = hud.start(wait_seconds=3.0)
    if started and hud._thread is not None:
        hud._thread.join(timeout=max(5.0, float(seconds) + 3.0))
    return {'started': started, 'error': hud.error, 'auto_closed': hud._closed.is_set(), 'seconds': float(seconds)}
