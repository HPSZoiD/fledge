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
