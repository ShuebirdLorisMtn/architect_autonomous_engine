import logging
import threading
import uuid

from .config import SETTINGS

LOG = logging.getLogger("architect.scheduler")


class Scheduler:
    """Runs recurring public discovery and internal reviews; never executes external actions."""

    def __init__(self, manager, poll_seconds=30):
        self.manager = manager
        self.poll_seconds = poll_seconds
        self.stop_event = threading.Event()
        self.thread = None
        self.lease_owner = str(uuid.uuid4())
        self.lease_name = "agency-scheduler"
        self.lease_seconds = 120

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(
            target=self._loop, name="architect-scheduler", daemon=True
        )
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=2)

    def run_once(self):
        work_packages = getattr(self.manager, "work_packages", None)
        if work_packages is not None:
            recovered = work_packages.recover_interrupted()
            if recovered:
                LOG.warning("Recovered %s interrupted work packages", len(recovered))
        deployment_monitor = getattr(self.manager, "deployment", None)
        if deployment_monitor is not None:
            try:
                health_results = deployment_monitor.check_due_health()
                for health in health_results:
                    LOG.info("Scheduled deployment health check %s: %s",
                             health.get("deployment_id"), health.get("overall_status"))
            except Exception:
                LOG.exception("Scheduled deployment health monitoring failed")

        crm_monitor = getattr(self.manager, "crm", None)
        if crm_monitor is not None:
            for project in self.manager.store.projects():
                try:
                    paused = crm_monitor.pause_underperforming_channels(project["id"])
                    for result in paused:
                        LOG.warning("Channel control %s: %s", result.get("campaign"), result.get("status"))
                except Exception:
                    LOG.exception("Automatic channel performance review failed")

        interval = max(5, SETTINGS.discovery_interval_minutes)
        if self.manager.venture.discovery_due(interval):
            try:
                result = self.manager.scan_market_discovery()
                LOG.info(
                    "Discovery scan %s: %s signals retrieved, %s new records",
                    result.get("discovery_run_id"),
                    result.get("retrieved_count", 0),
                    result.get("stored_count", 0),
                )
            except Exception as exc:
                LOG.exception("Scheduled market discovery failed")
                self.manager.venture.record_discovery_run({
                    "status": "error", "retrieved_count": 0,
                    "error": str(exc),
                })

        workflow_step_completed = False
        if self.manager.can_autorun_local_research:
            try:
                task_result = self.manager.execute_next_ready_work_package()
                if task_result.get("status") not in ("idle", "paused"):
                    workflow_step_completed = True
                    LOG.info(
                        "Autonomous local specialist task %s: %s",
                        task_result.get("work_package", {}).get("id"),
                        task_result.get("status"),
                    )
            except Exception:
                LOG.exception("Autonomous local specialist execution failed")
        if not workflow_step_completed:
            investigation_result = self.manager.investigate_next_signal()
            if investigation_result.get("status") != "idle":
                LOG.info(
                    "Autonomous signal investigation %s: %s",
                    investigation_result.get("signal_topic"),
                    investigation_result.get("status"),
                )

        for item in self.manager.store.due_schedules():
            try:
                self.manager.run_project(
                    item["project_id"], request_launch_approval=False
                )
                self.manager.store.event(
                    item["project_id"], "schedule.completed", item["name"]
                )
            except Exception:
                LOG.exception("Scheduled review failed: %s", item["id"])
                self.manager.store.event(
                    item["project_id"], "schedule.failed", item["name"]
                )
            finally:
                self.manager.store.mark_schedule_run(item["id"])

    def _heartbeat(self, stop_heartbeat):
        while not stop_heartbeat.wait(30):
            try:
                if not self.manager.store.heartbeat_scheduler_lease(
                    self.lease_name, self.lease_owner, self.lease_seconds
                ):
                    LOG.error("Scheduler lease was lost; stopping this worker")
                    return
            except Exception:
                LOG.exception("Scheduler lease heartbeat failed")
                return

    def _loop(self):
        while not self.stop_event.is_set():
            lease_acquired = False
            heartbeat_stop = threading.Event()
            heartbeat_thread = None
            try:
                lease_acquired = self.manager.store.acquire_scheduler_lease(
                    self.lease_name, self.lease_owner, self.lease_seconds
                )
                if lease_acquired:
                    heartbeat_thread = threading.Thread(
                        target=self._heartbeat, args=(heartbeat_stop,),
                        name="architect-scheduler-heartbeat", daemon=True,
                    )
                    heartbeat_thread.start()
                    self.run_once()
                else:
                    LOG.debug("Another scheduler worker holds the persisted lease")
            except Exception:
                LOG.exception("Scheduler polling failed")
            finally:
                heartbeat_stop.set()
                if heartbeat_thread:
                    heartbeat_thread.join(timeout=2)
                if lease_acquired:
                    try:
                        self.manager.store.release_scheduler_lease(
                            self.lease_name, self.lease_owner
                        )
                    except Exception:
                        LOG.exception("Could not release scheduler lease")
            if self.stop_event.wait(self.poll_seconds):
                break
