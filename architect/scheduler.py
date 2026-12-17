import logging
import threading
import time

LOG=logging.getLogger("architect.scheduler")

class Scheduler:
    """Opt-in recurring internal planning cycles; never executes external actions."""
    def __init__(self,manager,poll_seconds=30):
        self.manager=manager
        self.poll_seconds=poll_seconds
        self.stop_event=threading.Event()
        self.thread=None

    def start(self):
        if self.thread and self.thread.is_alive(): return
        self.thread=threading.Thread(target=self._loop,name="architect-scheduler",daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread: self.thread.join(timeout=2)

    def _loop(self):
        while not self.stop_event.wait(self.poll_seconds):
            try:
                for item in self.manager.store.due_schedules():
                    try:
                        self.manager.run_project(item["project_id"],request_launch_approval=False)
                        self.manager.store.event(item["project_id"],"schedule.completed",item["name"])
                    except Exception:
                        LOG.exception("Scheduled review failed: %s",item["id"])
                        self.manager.store.event(item["project_id"],"schedule.failed",item["name"])
                    finally:
                        self.manager.store.mark_schedule_run(item["id"])
            except Exception:
                LOG.exception("Scheduler polling failed")
