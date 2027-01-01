"""Runs the paper bot and starts it again if it crashes or hangs, with an iMessage each time.

    .venv/bin/python scripts/keep_running.py

Ctrl+C, or a normal stop signal to this program or to the bot, stops both for good.
It can't help while the Mac sleeps or is switched off.
"""
import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

log = logging.getLogger("omega.keeper")
POLL_SEC = 10
HUNG_POLLS = 30                 # five minutes awake without one round of the bot's main loop
WAITS = (5, 15, 60, 300)        # seconds before each new try; the last one repeats
STEADY_SEC = 600                # running this long means the last trouble is over
QUIET_SEC = 1800                # a bot that keeps crashing is not a message a minute
DELIBERATE = (0, -signal.SIGINT, -signal.SIGTERM)


class Keeper:
    def __init__(self, command, notify, alive: Path, out: Path, sleep=time.sleep, clock=time.monotonic):
        self.command, self.notify, self.alive, self.out = command, notify, alive, out
        self.sleep, self.clock = sleep, clock
        self.child, self.stopping, self._told = None, False, None

    def stop(self, *_) -> None:
        self.stopping = True
        if self.child and self.child.poll() is None:
            self.child.terminate()

    def _beat(self) -> str:
        try:
            return self.alive.read_text()
        except OSError:
            return ""

    def _watch(self) -> str:
        """Wait for the bot to end. Returns why it must be started again, or "" if it was stopped on purpose."""
        beat, same = self._beat(), 0
        while (code := self.child.poll()) is None:
            self.sleep(POLL_SEC)
            now = self._beat()                       # counted in our own polls, which also stop when the Mac sleeps
            beat, same = now, same + 1 if now == beat else 0
            if same >= HUNG_POLLS and not self.stopping:
                self.child.terminate()
                try:
                    self.child.wait(20)
                except subprocess.TimeoutExpired:
                    self.child.kill()
                    self.child.wait()
                return "stopped responding"
        return "" if self.stopping or code in DELIBERATE else f"crashed (code {code})"

    def _tell(self, why: str, wait: int) -> None:
        log.error("The bot %s. Starting it again in %d s", why, wait)
        if self._told is None or self.clock() - self._told >= QUIET_SEC:
            self._told = self.clock()
            self.notify(f"OTC {why.upper()}\nStarting it again in {wait} seconds. Open paper trades are kept."
                        "\nIf this repeats, look at logs/stdout.log.")

    def run(self) -> None:
        failures = 0
        while not self.stopping:
            began = self.clock()
            with open(self.out, "ab") as out:
                self.child = subprocess.Popen(self.command, stdout=out, stderr=subprocess.STDOUT, cwd=ROOT)
            why = self._watch()
            if not why:
                log.info("The bot was stopped on purpose")
                return
            failures = 1 if self.clock() - began >= STEADY_SEC else failures + 1
            wait = WAITS[min(failures, len(WAITS)) - 1]
            self._tell(why, wait)
            for _ in range(wait):
                if self.stopping:
                    return
                self.sleep(1)


def running_bot() -> int:
    """Process id of a bot that is already running, or 0."""
    try:
        pid = int((ROOT / "data" / "omega.pid").read_text())
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        return 0


def main() -> None:
    import yaml
    from dotenv import load_dotenv
    from utils.imessage_alert import IMessageAlert
    logging.basicConfig(level=logging.INFO, filename=ROOT / "logs" / "keeper.log",
                        format="%(asctime)s | %(levelname)s | %(message)s")
    if pid := running_bot():
        sys.exit(f"The bot is already running (process {pid}). Stop it first.")
    load_dotenv(ROOT / ".env")
    enabled = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text()).get("imessage", {}).get("enabled", True)
    alert = IMessageAlert(os.environ.get("IMESSAGE_RECIPIENT", ""), enabled)
    keeper = Keeper([sys.executable, str(ROOT / "main.py")], alert.send,
                    ROOT / "data" / "last_alive", ROOT / "logs" / "stdout.log")
    signal.signal(signal.SIGTERM, keeper.stop)
    signal.signal(signal.SIGINT, keeper.stop)
    if sys.platform == "darwin":                     # keep the Mac awake while this runs
        subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
    log.info("Started")
    keeper.run()


if __name__ == "__main__":
    main()
