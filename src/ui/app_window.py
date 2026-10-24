"""CustomTkinter two-column GUI. Worker runs on its own thread; logs arrive via a queue."""
from __future__ import annotations

import queue
from tkinter import filedialog, messagebox
from typing import Optional

import customtkinter as ctk

from src.engine.browser_worker import CampaignConfig, CampaignWorker
from src.utils.logger import get_logger, gui_queue

ctk.set_appearance_mode("system")
ctk.set_default_color_theme("green")


class AppWindow(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Relive WhatsApp Campaign Manager")
        self.geometry("1020x680")
        self.minsize(900, 600)
        self.grid_columnconfigure(0, weight=0)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self.log = get_logger()
        self.worker: Optional[CampaignWorker] = None
        self._paused = False

        self._build_left()
        self._build_right()
        self.after(150, self._drain_log)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---- layout ----
    def _build_left(self) -> None:
        left = ctk.CTkScrollableFrame(self, width=360, label_text="Campaign Settings")
        left.grid(row=0, column=0, sticky="nsw", padx=(12, 6), pady=12)

        self.excel_var = ctk.StringVar()
        self._section(left, "1. Lead sheet (.xlsx)")
        row = ctk.CTkFrame(left, fg_color="transparent")
        row.pack(fill="x", pady=2)
        ctk.CTkEntry(row, textvariable=self.excel_var).pack(side="left", fill="x", expand=True)
        ctk.CTkButton(row, text="Browse", width=70, command=self._pick_excel).pack(side="left", padx=(6, 0))

        self._section(left, "2. Default message (used when the sheet has none)")
        self.message_box = ctk.CTkTextbox(left, height=130)
        self.message_box.pack(fill="x", pady=2)
        self.message_box.insert("1.0", "{Hi|Hello} {Name}, this is Relive. {Hope you're well.|Hope you're doing great.}")
        ctk.CTkLabel(left, text="Use {Name} for columns and {a|b} to vary wording.", text_color="gray").pack(anchor="w")

        self._section(left, "3. Attachment (optional, sent to everyone)")
        self.attach_var = ctk.StringVar()
        row = ctk.CTkFrame(left, fg_color="transparent")
        row.pack(fill="x", pady=2)
        ctk.CTkEntry(row, textvariable=self.attach_var).pack(side="left", fill="x", expand=True)
        ctk.CTkButton(row, text="Browse", width=70, command=self._pick_attachment).pack(side="left", padx=(6, 0))

        self._section(left, "4. Safety timings")
        self.min_delay = self._field(left, "Min delay between contacts (s)", "20")
        self.max_delay = self._field(left, "Max delay between contacts (s)", "45")
        self.batch_size = self._field(left, "Messages per batch before a break", "20")
        self.break_min = self._field(left, "Batch break min (s)", "120")
        self.break_max = self._field(left, "Batch break max (s)", "300")
        self.max_msgs = self._field(left, "Max messages this run (0 = all)", "0")
        self.country = self._field(left, "Default country code", "91")

        self.resume_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(left, text="Skip rows already marked Sent", variable=self.resume_var).pack(anchor="w", pady=8)

    def _build_right(self) -> None:
        right = ctk.CTkFrame(self)
        right.grid(row=0, column=1, sticky="nsew", padx=(6, 12), pady=12)
        right.grid_rowconfigure(2, weight=1)
        right.grid_columnconfigure(0, weight=1)

        bar = ctk.CTkFrame(right, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 4))
        self.start_btn = ctk.CTkButton(bar, text="Start", width=100, command=self._start)
        self.start_btn.pack(side="left")
        self.pause_btn = ctk.CTkButton(bar, text="Pause", width=100, state="disabled", command=self._toggle_pause)
        self.pause_btn.pack(side="left", padx=6)
        self.stop_btn = ctk.CTkButton(
            bar, text="Stop", width=100, state="disabled", fg_color="#b3261e", hover_color="#8c1d18", command=self._stop
        )
        self.stop_btn.pack(side="left")

        prog = ctk.CTkFrame(right, fg_color="transparent")
        prog.grid(row=1, column=0, sticky="ew", padx=10, pady=4)
        prog.grid_columnconfigure(0, weight=1)
        self.progress = ctk.CTkProgressBar(prog)
        self.progress.set(0)
        self.progress.grid(row=0, column=0, sticky="ew")
        self.progress_label = ctk.CTkLabel(prog, text="Idle")
        self.progress_label.grid(row=0, column=1, padx=(10, 0))

        self.log_box = ctk.CTkTextbox(right, state="disabled", wrap="word")
        self.log_box.grid(row=2, column=0, sticky="nsew", padx=10, pady=(4, 10))

    @staticmethod
    def _section(parent, text: str) -> None:
        ctk.CTkLabel(parent, text=text, font=ctk.CTkFont(weight="bold")).pack(anchor="w", pady=(12, 2))

    @staticmethod
    def _field(parent, label: str, default: str) -> ctk.StringVar:
        var = ctk.StringVar(value=default)
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", pady=1)
        ctk.CTkLabel(row, text=label, anchor="w").pack(side="left")
        ctk.CTkEntry(row, textvariable=var, width=70).pack(side="right")
        return var

    # ---- actions ----
    def _pick_excel(self) -> None:
        p = filedialog.askopenfilename(filetypes=[("Excel", "*.xlsx")])
        if p:
            self.excel_var.set(p)

    def _pick_attachment(self) -> None:
        p = filedialog.askopenfilename(filetypes=[("Media", "*.mp4 *.jpg *.jpeg *.png *.pdf")])
        if p:
            self.attach_var.set(p)

    def _config(self) -> Optional[CampaignConfig]:
        path = self.excel_var.get().strip()
        if not path:
            messagebox.showerror("Missing file", "Please choose your Excel lead sheet first.")
            return None
        try:
            cfg = CampaignConfig(
                excel_path=path,
                default_country_code=self.country.get().strip() or "91",
                default_message=self.message_box.get("1.0", "end").strip(),
                attachment=self.attach_var.get().strip(),
                min_delay=float(self.min_delay.get()),
                max_delay=float(self.max_delay.get()),
                batch_size=int(self.batch_size.get()),
                batch_break_min=float(self.break_min.get()),
                batch_break_max=float(self.break_max.get()),
                max_messages=int(self.max_msgs.get()),
                resume=self.resume_var.get(),
            )
        except ValueError:
            messagebox.showerror("Invalid number", "Timing fields must be plain numbers.")
            return None
        if cfg.min_delay < 5:
            messagebox.showwarning("Too fast", "Delays under 5 seconds risk a ban. Please raise the minimum delay.")
            return None
        return cfg

    def _start(self) -> None:
        cfg = self._config()
        if cfg is None:
            return
        self.progress.set(0)
        self.progress_label.configure(text="Starting...")
        self.worker = CampaignWorker(cfg, on_progress=self._on_progress, on_finished=self._on_finished)
        self._paused = False
        self.start_btn.configure(state="disabled")
        self.pause_btn.configure(state="normal", text="Pause")
        self.stop_btn.configure(state="normal")
        self.worker.start()

    def _toggle_pause(self) -> None:
        if not self.worker:
            return
        if self._paused:
            self.worker.resume()
            self.pause_btn.configure(text="Pause")
        else:
            self.worker.pause()
            self.pause_btn.configure(text="Resume")
        self._paused = not self._paused

    def _stop(self) -> None:
        if self.worker:
            self.worker.stop()
            self.stop_btn.configure(state="disabled")

    # ---- worker callbacks (worker thread -> schedule onto Tk thread) ----
    def _on_progress(self, done: int, total: int) -> None:
        self.after(0, lambda: self._set_progress(done, total))

    def _set_progress(self, done: int, total: int) -> None:
        self.progress.set(done / total if total else 0)
        self.progress_label.configure(text=f"{done} / {total}")

    def _on_finished(self, summary: str) -> None:
        self.after(0, lambda: self._finish(summary))

    def _finish(self, summary: str) -> None:
        self.log.info(summary)
        self.progress_label.configure(text="Finished")
        self.start_btn.configure(state="normal")
        self.pause_btn.configure(state="disabled", text="Pause")
        self.stop_btn.configure(state="disabled")

    def _drain_log(self) -> None:
        lines = []
        try:
            while True:
                lines.append(gui_queue.get_nowait()[1])
        except queue.Empty:
            pass
        if lines:
            self.log_box.configure(state="normal")
            self.log_box.insert("end", "\n".join(lines) + "\n")
            self.log_box.see("end")
            self.log_box.configure(state="disabled")
        self.after(150, self._drain_log)

    def _on_close(self) -> None:
        if self.worker and self.worker.is_alive():
            if not messagebox.askyesno("Quit", "A campaign is running. Stop it and quit?"):
                return
            self.worker.stop()
        self.destroy()
