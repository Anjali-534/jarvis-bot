"""The file index's own process: it crawls and watches at a low priority, so it never slows Jarvis or your work.

Jarvis starts it (start()) and it stops when Jarvis does, however Jarvis ends: its stdin closes. It only knows folders
and the index file: no secrets, no network, no microphone. The two share 64 bytes of memory (Shared): Jarvis says when to
pause, the worker says how far it is.
"""
import json
import logging
import mmap
import os
import struct
import subprocess
import sys
import threading
import uuid
from pathlib import Path

log = logging.getLogger(__name__)

NO_WINDOW = 0x08000000
PHASES = ("", "crawl", "rescan")
RESTARTS = 3


class Shared:
    """Numbers both processes can read and write. hold is a time.monotonic() (the same clock in every process)."""
    FIELDS = {"hold": (0, "<d"), "progress": (8, "<d"), "changes": (16, "<q"), "phase": (24, "<i"), "watching": (28, "<i")}

    def __init__(self, name):
        self.name = name
        self.memory = mmap.mmap(-1, 64, tagname=name)

    def __getitem__(self, field):
        offset, kind = self.FIELDS[field]
        value = struct.unpack_from(kind, self.memory, offset)[0]
        return PHASES[value] if field == "phase" else value

    def __setitem__(self, field, value):
        offset, kind = self.FIELDS[field]
        struct.pack_into(kind, self.memory, offset, PHASES.index(value) if field == "phase" else value)


# ---------------------------------------------------------------- in Jarvis
class Worker:
    """Starts the process, and again if it ever dies."""

    def __init__(self, roots):
        self.shared = Shared(f"Local\\JarvisFileIndex-{os.getpid()}-{uuid.uuid4().hex[:8]}")
        self.roots = [str(r) for r in roots]
        self.process = None
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._keep_running, name="file-index", daemon=True)

    def start(self):
        self._launch()  # raises OSError if Windows won't start it
        self._thread.start()

    def _launch(self):
        import config
        from jarvis import vault

        env = {k: v for k, v in os.environ.items() if k not in vault.SECRET_KEYS}
        env.update(JARVIS_NO_VAULT="1", JARVIS_DEV="1" if config.DEV else "0", FILE_INDEX_DB=str(config.FILE_INDEX_DB),
                   LOG_DIR=str(config.LOG_DIR), INDEX_EXCLUDE=config.INDEX_EXCLUDE, PYTHONUTF8="1",
                   JARVIS_INDEX=json.dumps({"shared": self.shared.name, "roots": self.roots}))
        command = [sys.executable, "--index-worker"] if config.FROZEN else [sys.executable, "-m", "jarvis.index_worker"]
        folder = Path(config.LOCAL_DIR if config.FROZEN else config.REPO_DIR)
        folder.mkdir(parents=True, exist_ok=True)  # a first start: Windows won't start it in a folder that isn't there
        self.process = subprocess.Popen(command, cwd=str(folder), env=env,
                                        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        creationflags=NO_WINDOW)
        log.info("[files] the index runs in its own low-priority process (%d)", self.process.pid)

    def _keep_running(self):
        for again in range(RESTARTS + 1):
            code = self.process.wait()
            self.shared["phase"], self.shared["watching"] = "", 0
            if self._stopping.is_set():
                return
            log.warning("[files] the index process ended (%s)%s", code, "" if again == RESTARTS else ": starting it again")
            if again == RESTARTS or self._stopping.wait(30 * (again + 1)):
                return
            try:
                self._launch()
            except OSError:
                log.exception("[files] couldn't start the index process")
                return

    def running(self):
        return self._thread.is_alive()

    def stop(self, timeout=5):
        self._stopping.set()
        process = self.process
        if process is None or process.poll() is not None:
            return
        try:
            process.stdin.close()  # it finishes the folder it's on
        except OSError:
            pass
        try:
            process.wait(timeout)
        except subprocess.TimeoutExpired:
            process.kill()  # the index survives this: every folder is its own transaction


# ---------------------------------------------------------------- in the worker
def _be_gentle():
    """Below-normal processor, very low disk priority. Only now: starting up at this priority takes minutes when
    every core is busy."""
    try:
        import psutil

        me = psutil.Process()
        me.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
        me.ionice(psutil.IOPRIO_VERYLOW)
    except Exception:
        log.debug("couldn't lower the priority", exc_info=True)


def _wait_for_jarvis_to_end(ended):
    """Sets ended when Jarvis closes our stdin, or dies."""
    try:
        import win32api
        import win32file

        while win32file.ReadFile(win32api.GetStdHandle(-10), 1)[1]:
            pass
    except Exception as exc:  # the pipe is broken: Jarvis is gone
        log.info("[files] stopping: %s", exc)
    ended.set()


def main():
    setup = json.loads(os.environ["JARVIS_INDEX"])
    from jarvis import file_index, logs

    logs.setup_logging(console=False, name="file_index.log")
    _be_gentle()
    ended = threading.Event()
    threading.Thread(target=_wait_for_jarvis_to_end, args=(ended,), daemon=True).start()
    try:
        file_index.work(Shared(setup["shared"]), setup["roots"], ended)
    except Exception:
        log.exception("[files] the index process stopped")
        return 1
    finally:
        logging.shutdown()
    return 0


if __name__ == "__main__":
    os._exit(main())  # no waiting for a folder on a sleeping drive
