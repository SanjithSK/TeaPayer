import logging
import os
import sys
import threading

from django.conf import settings

logger = logging.getLogger(__name__)
_started = False
_lock = threading.Lock()


def _should_start() -> bool:
    if not settings.DEBUG or not getattr(settings, "DEV_SCHEDULER", False):
        return False
    if "pytest" in sys.modules:
        return False
    argv_str = " ".join(sys.argv).lower()
    if any(cmd in argv_str for cmd in ("migrate", "makemigrations", "collectstatic", "shell", "createsuperuser", "test", "seed_demo", "simulate_days", "send_test_email")):
        return False
    # Under Django's autoreloader, only start in the child process (RUN_MAIN == "true") or if --noreload / daphne is used
    if "runserver" in argv_str and "--noreload" not in argv_str and os.environ.get("RUN_MAIN") != "true":
        return False
    return True


def start_dev_scheduler() -> None:
    global _started
    if not _should_start():
        return
    with _lock:
        if _started:
            return
        _started = True

    def _loop() -> None:
        stop_event = threading.Event()
        # Small initial delay so DB/apps are fully ready
        stop_event.wait(3.0)
        while not stop_event.is_set():
            try:
                from tea.tasks import send_closing_reminders, sweep_daily_polls
                sweep_daily_polls()
                send_closing_reminders()
            except Exception as exc:
                logger.warning("Dev scheduler sweep failed: %s", exc)
            stop_event.wait(30.0)

    t = threading.Thread(target=_loop, name="chairound-dev-scheduler", daemon=True)
    t.start()
    logger.info("Started in-process dev scheduler (30s interval).")
