# LLM Distiller — Code Output

## requirements.txt

```text
customtkinter==5.2.2
openai==1.40.0
pydantic==2.8.2
```

---

## models.py

```python
from pydantic import BaseModel, Field
from typing import Optional


class WorkerConfig(BaseModel):
    name: str
    base_url: str = "https://api.groq.com/openai/v1"
    api_key: str
    model: str
    max_concurrency: int = 5


class PromptResult(BaseModel):
    prompt: str
    response: str
    model: str
    worker_id: int
    latency: float
    error: Optional[str] = None
```

---

## engine.py

```python
import asyncio
import time
import queue
from openai import AsyncOpenAI
from models import WorkerConfig, PromptResult


class DistillationEngine:
    def __init__(self, workers: list[WorkerConfig], prompts: list[str], mode: str, system_prompt: str, ui_queue: queue.Queue):
        self.workers = workers
        self.prompts = prompts
        self.mode = mode
        self.system_prompt = system_prompt
        self.ui_queue = ui_queue
        self.results: list[PromptResult] = []
        self.stop_event = asyncio.Event()
        self.total_tasks = len(self.prompts) * (len(self.workers) if mode == 'broadcast' else 1)
        self.completed_tasks = 0

    def log(self, msg: str):
        self.ui_queue.put(("log", msg))

    def update_progress(self):
        self.completed_tasks += 1
        self.ui_queue.put(("progress", self.completed_tasks / self.total_tasks))

    async def process_prompt(self, client: AsyncOpenAI, worker: WorkerConfig, prompt: str, worker_idx: int):
        start_time = time.time()
        try:
            response = await client.chat.completions.create(
                model=worker.model,
                messages=[
                    {"role": "system", "content": self.system_prompt or "You are a helpful assistant."},
                    {"role": "user", "content": prompt}
                ],
                temperature=0.7
            )
            elapsed = time.time() - start_time
            result = PromptResult(
                prompt=prompt,
                response=response.choices[0].message.content,
                model=worker.model,
                worker_id=worker_idx,
                latency=elapsed
            )
            self.results.append(result)
            self.log(f"[Worker {worker_idx}] Success: {prompt[:30]}...")
        except Exception as e:
            elapsed = time.time() - start_time
            result = PromptResult(
                prompt=prompt,
                response="",
                model=worker.model,
                worker_id=worker_idx,
                latency=elapsed,
                error=str(e)
            )
            self.results.append(result)
            self.log(f"[Worker {worker_idx}] Error: {str(e)}")
        finally:
            self.update_progress()

    async def run_worker(self, worker: WorkerConfig, prompt_queue: asyncio.Queue, worker_idx: int):
        client = AsyncOpenAI(api_key=worker.api_key, base_url=worker.base_url)
        sem = asyncio.Semaphore(worker.max_concurrency)

        while not self.stop_event.is_set():
            try:
                prompt = prompt_queue.get_nowait()
            except asyncio.QueueEmpty:
                break

            async with sem:
                await self.process_prompt(client, worker, prompt, worker_idx)
                prompt_queue.task_done()

    async def execute(self):
        if self.mode == 'broadcast':
            tasks = []
            for idx, worker in enumerate(self.workers):
                q = asyncio.Queue()
                for p in self.prompts:
                    q.put_nowait(p)
                tasks.append(self.run_worker(worker, q, idx))
            await asyncio.gather(*tasks)
        else:
            q = asyncio.Queue()
            for p in self.prompts:
                q.put_nowait(p)
            tasks = [self.run_worker(w, q, i) for i, w in enumerate(self.workers)]
            await asyncio.gather(*tasks)

        self.ui_queue.put(("done", self.results))

    def stop(self):
        self.stop_event.set()
```

---

## gui2.py

```python
import asyncio
import csv
import json
import queue
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path
from typing import Any

import customtkinter as ctk
from models import WorkerConfig, PromptResult
from engine import DistillationEngine

class App(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        self.title("LLM Distiller")
        self.geometry("1200x800")

        self.workers: list[WorkerConfig] = []
        self.ui_queue: queue.Queue = queue.Queue()
        self.engine: DistillationEngine | None = None
        self.is_running: bool = False

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.setup_ui()
        self.poll_queue()

    def setup_ui(self) -> None:
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self.sidebar = ctk.CTkFrame(self, width=300)
        self.sidebar.grid(row=0, column=0, sticky="nsew")

        self.main_area = ctk.CTkFrame(self)
        self.main_area.grid(row=0, column=1, sticky="nsew")

        self.setup_sidebar(self.sidebar)
        self.setup_main_area(self.main_area)

    def setup_sidebar(self, parent: ctk.CTkFrame) -> None:
        title = ctk.CTkLabel(parent, text="Workers", font=("Helvetica", 20))
        title.pack(pady=(15, 10), padx=10)

        self.worker_list_frame = ctk.CTkScrollableFrame(parent, height=380, fg_color="transparent")
        self.worker_list_frame.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        add_btn = ctk.CTkButton(parent, text="Add Worker", command=self.add_worker)
        add_btn.pack(pady=(0, 8), padx=10)

        self.mode_var = ctk.StringVar(value="distribute")
        mode_label = ctk.CTkLabel(parent, text="Execution Mode:")
        mode_label.pack(padx=10, pady=(8, 2))
        mode_dropdown = ctk.CTkOptionMenu(parent, variable=self.mode_var, values=["broadcast", "distribute"])
        mode_dropdown.pack(fill="x", padx=10)

        prompt_label = ctk.CTkLabel(parent, text="System Prompt:")
        prompt_label.pack(padx=10, pady=(8, 2))
        self.system_prompt_textbox = ctk.CTkTextbox(parent, height=60, font=("Consolas", 9))
        self.system_prompt_textbox.pack(fill="x", padx=10, pady=(0, 5))

    def setup_main_area(self, parent: ctk.CTkFrame) -> None:
        tabs = ctk.CTkTabview(parent)
        tabs.pack(fill="both", expand=True)

        prompts_tab = tabs.add("Prompts")
        self.prompt_textbox = ctk.CTkTextbox(prompts_tab, height=400, font=("Consolas", 12))
        self.prompt_textbox.pack(fill="both", expand=True, padx=5, pady=5)

        load_btn = ctk.CTkButton(prompts_tab, text="Load from File", command=self._load_prompt_file)
        load_btn.pack(pady=(0, 2), padx=5)

        self.prompt_count_label = ctk.CTkLabel(prompts_tab, text="Prompts: 0")
        self.prompt_count_label.pack(pady=(0, 2), padx=5)

        exec_tab = tabs.add("Execution")
        self.start_btn = ctk.CTkButton(exec_tab, text="Start", command=self.start_execution)
        self.start_btn.pack(fill="x", pady=2)

        self.stop_btn = ctk.CTkButton(exec_tab, text="Stop", state="disabled", command=self.stop_execution)
        self.stop_btn.pack(fill="x", pady=2)

        self.progress_bar = ctk.CTkProgressBar(exec_tab)
        self.progress_bar.set(0.0)
        self.progress_bar.pack(pady=(15, 5))

        self.log_textbox = ctk.CTkTextbox(exec_tab, height=200, state="disabled", font=("Consolas", 9))
        self.log_textbox.pack(fill="both", expand=True, padx=5, pady=5)

        results_tab = tabs.add("Results")
        tree_frame = ctk.CTkFrame(results_tab)
        tree_frame.pack(fill="both", expand=True, padx=5, pady=5)
        
        style = ttk.Style()
        style.theme_use("default")
        style.configure("Treeview", background="#2a2d2e", foreground="white", fieldbackground="#2a2d2e", borderwidth=0)
        style.configure("Treeview.Heading", background="#1f538d", foreground="white")
        style.map("Treeview", background=[("selected", "#1f538d")])

        self.tree = ttk.Treeview(tree_frame, columns=("prompt", "response", "model", "worker", "latency"), show="headings")
        self.tree.heading("prompt", text="Prompt")
        self.tree.heading("response", text="Response")
        self.tree.heading("model", text="Model")
        self.tree.heading("worker", text="Worker")
        self.tree.heading("latency", text="Latency")
        
        self.tree.column("prompt", width=200)
        self.tree.column("response", width=400)
        self.tree.column("model", width=100)
        self.tree.column("worker", width=100)
        self.tree.column("latency", width=80)

        vsb = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        export_jsonl_btn = ctk.CTkButton(results_tab, text="Export JSONL", command=lambda: self.export("jsonl"))
        export_jsonl_btn.pack(pady=(5, 2))

        export_csv_btn = ctk.CTkButton(results_tab, text="Export CSV", command=lambda: self.export("csv"))
        export_csv_btn.pack(pady=(0, 5), padx=5)

    def add_worker(self) -> None:
        dialog = ctk.CTkToplevel(self)
        dialog.title("Add Worker")
        dialog.geometry("420x360")
        dialog.resizable(False, False)

        fields = {
            "Name": ("name", ""),
            "Base URL": ("base_url", "https://api.groq.com/openai/v1"),
            "API Key": ("api_key", ""),
            "Model": ("model", ""),
            "Concurrency": ("max_concurrency", "5"),
        }

        entries: dict[str, ctk.CTkEntry] = {}
        for label_text, (var_name, default) in fields.items():
            row_frame = ctk.CTkFrame(dialog)
            row_frame.pack(fill="x", padx=10, pady=3)
            lbl = ctk.CTkLabel(row_frame, text=label_text)
            lbl.pack(side="left")
            entry = ctk.CTkEntry(row_frame, width=280)
            entry.insert("0", str(default))
            entry.pack(fill="x", padx=(15, 0), pady=3)
            entries[var_name] = entry

        save_btn = ctk.CTkButton(dialog, text="Save", command=lambda: self._save_worker(dialog, entries))
        save_btn.pack(pady=15)

    def _save_worker(self, dialog: ctk.CTkToplevel, entries: dict[str, ctk.CTkEntry]) -> None:
        try:
            config = WorkerConfig(
                name=str(entries["name"].get()).strip(),
                base_url=str(entries["base_url"].get()).strip(),
                api_key=str(entries["api_key"].get()).strip(),
                model=str(entries["model"].get()).strip(),
                max_concurrency=int(entries["max_concurrency"].get()) or 5,
            )
        except Exception:
            messagebox.showerror("Error", "Invalid worker configuration.")
            dialog.destroy()
            return

        if not config.name:
            messagebox.showerror("Error", "Worker name is required.")
            dialog.destroy()
            return

        self.workers.append(config)
        self.refresh_workers()
        dialog.destroy()

    def refresh_workers(self) -> None:
        for widget in self.worker_list_frame.winfo_children():
            widget.destroy()

        for i, worker in enumerate(self.workers):
            frame = ctk.CTkFrame(self.worker_list_frame)
            frame.pack(fill="x", padx=5, pady=(2, 5))

            info_label = ctk.CTkLabel(frame, text=f"{worker.name} ({worker.model})", font=("Consolas", 10))
            info_label.pack(side="left")

            delete_btn = ctk.CTkButton(frame, text="X", width=24, command=lambda w=worker: self._delete_worker(w))
            delete_btn.pack(side="right")

    def _delete_worker(self, worker: WorkerConfig) -> None:
        self.workers.remove(worker)
        self.refresh_workers()

    def start_execution(self) -> None:
        prompts_text = self.prompt_textbox.get("1.0", "end").strip()
        prompts = [p for p in prompts_text.split('\n') if p.strip()]
        
        if not prompts:
            messagebox.showerror("Error", "No prompts to execute.")
            return

        if len(self.workers) == 0:
            messagebox.showerror("Error", "No workers configured.")
            return

        mode = self.mode_var.get()
        system_prompt = self.system_prompt_textbox.get("1.0", "end").strip()

        self.engine = DistillationEngine(
            workers=self.workers, 
            prompts=prompts, 
            mode=mode, 
            system_prompt=system_prompt, 
            ui_queue=self.ui_queue
        )
        self.is_running = True

        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")

        threading.Thread(target=self.run_async_loop, daemon=True).start()

    def run_async_loop(self) -> None:
        try:
            asyncio.run(self.engine.execute())
        except Exception as exc:
            self.ui_queue.put(("log", f"Engine error: {exc}"))
        finally:
            self.is_running = False

    def stop_execution(self) -> None:
        if self.engine is not None:
            self.engine.stop()
        self.is_running = False

    def poll_queue(self) -> None:
        try:
            while True:
                msg_type, payload = self.ui_queue.get_nowait()
                if msg_type == "log":
                    self.log_textbox.configure(state="normal")
                    self.log_textbox.insert("end", payload + "\n")
                    self.log_textbox.see("end")
                    self.log_textbox.configure(state="disabled")
                elif msg_type == "progress":
                    self.progress_bar.set(payload)
                elif msg_type == "done":
                    self.is_running = False
                    self.start_btn.configure(state="normal")
                    self.stop_btn.configure(state="disabled")
                    self.populate_results(payload)
        except queue.Empty:
            pass
        
        if self.winfo_exists():
            self.after(100, self.poll_queue)

    def populate_results(self, results: list[PromptResult]) -> None:
        for i in self.tree.get_children():
            self.tree.delete(i)
            
        for r in results:
            prompt_short = (r.prompt[:40] + "...") if len(r.prompt) > 40 else r.prompt
            response_short = (r.response[:40] + "...") if len(r.response) > 40 else r.response
            error_str = f" [ERROR: {r.error}]" if r.error else ""
            self.tree.insert("", "end", values=(
                prompt_short, 
                response_short + error_str, 
                r.model, 
                f"Worker {r.worker_id}", 
                f"{r.latency:.2f}s"
            ))

    def export(self, fmt: str) -> None:
        if not self.engine or not self.engine.results:
            messagebox.showerror("Error", "No results to export.")
            return

        if fmt == "jsonl":
            filepath = filedialog.asksaveasfilename(
                title="Save JSONL", defaultextension=".jsonl", filetypes=[("JSONL files", "*.jsonl")]
            )
            if not filepath: return
            with open(filepath, "w", encoding="utf-8") as f:
                for r in self.engine.results:
                    f.write(r.model_dump_json() + "\n")
        elif fmt == "csv":
            filepath = filedialog.asksaveasfilename(
                title="Save CSV", defaultextension=".csv", filetypes=[("CSV files", "*.csv")]
            )
            if not filepath: return
            with open(filepath, "w", encoding="utf-8", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["prompt", "response", "model", "worker_id", "latency", "error"])
                for r in self.engine.results:
                    writer.writerow([r.prompt, r.response, r.model, r.worker_id, r.latency, r.error or ""])
        
        messagebox.showinfo("Success", f"Exported to {filepath}")

    def _load_prompt_file(self) -> None:
        filepath = filedialog.askopenfilename(
            title="Load Prompts", filetypes=[("Text files", "*.txt"), ("All files", "*.*")]
        )
        if not filepath: return

        try:
            with open(filepath, "r", encoding="utf-8") as f:
                text = f.read()
        except OSError as exc:
            messagebox.showerror("Error", f"Could not read file: {exc}")
            return

        self.prompt_textbox.insert("end", text)
        count = len([line for line in text.splitlines() if line.strip()])
        self.prompt_count_label.configure(text=f"Prompts: {count}")
```

---

## main.py

```python
import customtkinter as ctk
from gui import App

if __name__ == "__main__":
    ctk.set_appearance_mode("Dark")
    ctk.set_default_color_theme("Blue")
    app = App()
    app.mainloop()
```
