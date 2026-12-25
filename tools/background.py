"""Single local evolution loop. Run under the dedicated NixOS service."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import threading

if __package__:
    from . import evolve, isolation, synthesis
else:
    import evolve
    import isolation
    import synthesis


def initialize():
    # The systemd working directory is private and independent of the vault.
    if not Path(".git").exists():
        evolve.git("init", "-q", ".")
    if Path(evolve.git("rev-parse", "--show-toplevel")).resolve() != Path.cwd():
        raise RuntimeError("Expected a dedicated repository")
    baseline = hashlib.sha256(Path(synthesis.reasoning.__file__).read_bytes()).hexdigest()
    if Path("progress.json").exists():
        state = json.loads(Path("progress.json").read_text())
        if state["baseline"] == baseline:
            return state
    return dict(baseline=baseline, rounds=0, best=None, seen=[], misses=0, status="first attempt")


def save(state):
    with open("progress.tmp", "w") as handle:
        json.dump(state, handle, sort_keys=True)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace("progress.tmp", "progress.json")


def load_best(state):
    if state["best"] is None:
        return None
    data = json.loads(evolve.git("cat-file", "blob", state["best"]))
    if data["report"]["baseline_sha256"] != state["baseline"]:
        raise ValueError("Different baseline")
    return data["source"]


HINTS = ("reduce temporary objects", "minimize regex overhead",
         "specialize exact decimal parsing", "avoid redundant Fraction construction",
         "optimize whitespace handling", "reject unsupported inputs quickly")


def cycle(state, model, port):
    best = load_best(state)
    # The previous source stays in the restricted worker. Only the supervisor's
    # outcome label and a rotating strategy are given to the local model.
    hint = HINTS[(state["rounds"] // len(synthesis.STRATEGIES)) % len(HINTS)]
    feedback = f'{state["status"]}. Trial {state["rounds"] + 1}, {hint}.'
    result = synthesis.run(evolve, model, port, 1, incumbent=best,
                           strategy_offset=state["rounds"], previous=feedback,
                           seen_hashes=state["seen"])
    row = result["attempts"][0]
    status = row["status"]
    next_state = dict(state, status=status, rounds=state["rounds"] + 1)
    if status == "qualified":
        next_state.update(best=row["ref"], misses=0)
    else:
        next_state["misses"] = min(9, state["misses"] + 1)
    if row.get("digest") and status != "duplicate":
        next_state["seen"] = (state["seen"] + [row["digest"]])[-128:]
    save(next_state)
    return next_state


def busy():
    return os.getloadavg()[0] >= max(1, len(os.sched_getaffinity(0)) * .75)


def serve(stop, model, port):
    state = initialize()
    while not stop.is_set():
        if busy():
            stop.wait(1)
            continue
        try:
            state = cycle(state, model, port)
        except (isolation.Rejected, OSError, ValueError, subprocess.SubprocessError):
            print("Evolution check failed. Retrying in 60 seconds.", flush=True)
            stop.wait(60)
            continue
        delay = min(300, 2 ** state["misses"])
        if state["status"] == "local model unavailable":
            delay = max(30, delay)
        print(f"Round {state['rounds']} {state['status']}. Next check in {delay}s.", flush=True)
        stop.wait(delay)


def main():
    root = Path(os.environ["STATE_DIRECTORY"])
    os.chdir(root)
    os.umask(0o077)
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    with open("supervisor.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        serve(stop, os.environ["SOLUS_MODEL"], int(os.environ["SOLUS_PORT"]))


if __name__ == "__main__":
    main()
