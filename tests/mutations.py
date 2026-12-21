#!/usr/bin/env python3
"""Breaks the code in many ways, and checks that the compiler or a proof refuses each one.

Run it from the repository's root:  tests/mutations.py [word]
With a word, it runs only the mutations whose names have it. It changes only a copy of the sources.
"""

import concurrent.futures
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

STATE, POOL, SIDE = "core/src/state.rt", "core/src/pool.rt", "core/src/direction.rt"
TIMERS, SOURCES, TABLE = "core/src/timers.rt", "core/src/sources.rt", "core/src/table.rt"
EXECUTOR, TASK, JOIN, NET = (f"runtime/src/{name}.rt" for name in ("executor", "task", "join", "net"))

# What it breaks, the file, the text to replace, and the new text.
MUTATIONS = [
    ("a wake during a poll is lost", STATE,
     "Phase::Running | Phase::Notified => (Phase::Notified, None),",
     "Phase::Running => (Phase::Running, None),\n            Phase::Notified => (Phase::Notified, None),"),
    ("a task that was woken during its poll goes idle", STATE,
     """                rewind_to_scheduled(&mut token, &mut self.mine);
                put(&mut self.phase, Phase::Scheduled);
                Some((future, token))""",
     """                rewind_to_idle(&mut token, &mut self.mine);
                put(&mut self.phase, Phase::Idle(future, token));
                None"""),
    ("a wake forgets the future", STATE,
     "(Phase::Scheduled, Some((future, token)))", "(Phase::Scheduled, None)"),
    ("a wake revives a task that is done", STATE,
     "Phase::Done => (Phase::Done, None),", "Phase::Done => (Phase::Scheduled, None),"),
    ("a poll begins, but the task still counts as queued", STATE,
     "put_over(&mut self.phase, Phase::Running);", "put_over(&mut self.phase, Phase::Scheduled);"),
    ("a cancel isn't recorded", STATE, "self.is_canceled = true;", ""),
    ("a poll doesn't see the cancel", STATE,
     "if self.is_canceled {", "if false {"),
    ("a canceled task is polled once more", TASK,
     "        } else {\n            drop(future);",
     "        } else {\n            let (_state, other) = State::<Boxed>::new();\n"
     "            let mut context = Context::from_waker(Waker::noop());\n"
     "            let _last = poll(&task, &other, &mut future, &mut context);\n"
     "            drop(future);"),
    ("a task that was canceled isn't done", STATE,
     "            put_over(&mut self.phase, Phase::Done);\n            return None;",
     "            put_over(&mut self.phase, Phase::Running);\n            return None;"),
    ("a new socket gets the number of an old one", SOURCES, "self.next_id = id + 1;", "self.next_id = id;"),
    ("a waker comes back after an event", SIDE, "        self.is_ready = true;\n        self.waiter.take()",
     "        self.is_ready = true;\n        None"),
    ("a task that is done may be polled again", STATE,
     "        token.advance(&mut self.mine);\n        put_over(&mut self.phase, Phase::Done);",
     "        token.advance(&mut self.mine);\n        put_over(&mut self.phase, Phase::Scheduled);"),
    ("the last job that was woken goes first", POOL,
     "        self.jobs.push_back(job);\n    }", "        self.jobs.push_front(job);\n    }"),
    ("the newest job is taken first", POOL, "self.jobs.pop_front()", "self.jobs.pop_back()"),
    ("the queue loses a job", POOL,
     "        self.jobs.push_back(job);\n    }", "        let _job = job;\n    }"),
    ("a thread stops while tasks are left", POOL,
     "None if self.is_closing && self.live.first_key().is_none() => Next::Stop,",
     "None if self.is_closing => Next::Stop,"),
    ("a pool that is closing takes a task", POOL,
     "if self.is_closing || self.next_id == u64::MAX {", "if self.next_id == u64::MAX {"),
    ("two tasks share a number", POOL, "self.next_id += 1;", ""),
    ("the wrong task leaves the list", POOL,
     "self.live.remove(id as u128)", "self.live.remove(0)"),
    ("a shutdown doesn't close the pool", POOL, "        self.is_closing = true;\n", ""),
    ("a shutdown forgets the tasks that are left", POOL,
     "        self.live.clone_values()", "        Vec::new()"),
    ("an event is lost between a try and a wait", SIDE, "if self.is_ready {", "if false {"),
    ("an event isn't recorded", SIDE, "self.is_ready = true;", ""),
    ("a timer that is due is left out", TIMERS, "key_of(now, u64::MAX)", "key_of(now, 0)"),
    ("a timer isn't forgotten", TIMERS,
     "self.waiting.remove(key)", "{ let _key = key; None }"),
    ("the wrong side of a socket is forgotten", SOURCES,
     "self.all.get_mut(id as u128)?.side(side).forget()",
     "{ let _side = side; self.all.get_mut(id as u128)?.side(Side::Read).forget() }"),
    ("a socket isn't forgotten", SOURCES,
     "self.all.remove(id as u128)", "{ let _id = id; None }"),
    ("a lock is taken under a lock", EXECUTOR,
     "{ pool.push(job) });",
     "{ let _ = self.pool.with(|pool| total_if { ⊤ } panics_only_if { ⊥ } { pool.has_tasks() }); pool.push(job) });"),
    ("a waker rings under a lock", JOIN,
     "let (outcome, _waker) = self.slot.with(move |slot| total_if { ⊤ } panics_only_if { ⊥ } { slot.take(waker) });",
     "let outcome = self.slot.with(move |slot| total_if { ⊤ } panics_only_if { ⊥ } { slot.take(waker).0 });"),
    ("a task that was woken isn't queued", TASK,
     """        if let Some(job) = self.task.wake() {
            self.shared.push(job);
        }""",
     "        let _job = self.task.wake();"),
    ("a job gets the token of another task", TASK,
     "Job { task: Arc::new(Task { state: Lock::new(state), id }), future, token }",
     "let (_state, other) = State::<Boxed>::new();\n"
     "        let _token = token;\n"
     "        Job { task: Arc::new(Task { state: Lock::new(state), id }), future, token: other }"),
    ("a task is polled after it finished", TASK,
     "            task.state.with(move |state| requires { IsToken running state.old.mine token }"
     " total_if { ⊤ } panics_only_if { ⊥ } { state.finish(token) });",
     "        task.state.with(move |state| requires { IsToken running state.old.mine token }"
     " total_if { ⊤ } panics_only_if { ⊥ } { state.finish(token) });\n"
     "        let _again = future.as_mut().poll(&mut Context::from_waker(Waker::noop()));"),
    ("a handle gets a result that its future didn't give", JOIN,
     "let slot = Slot { of: Seen::of(future), content: Content::Empty(None) };",
     "let slot = Slot { of: Seen::of(future), content: Content::Empty(None) };\n"
     "    let _ = future;\n    let slot = Slot { of: slot.of, content: made_up() };"),
    ("a write runs past the end", NET, "written += count;", "written += count + 1;"),
]

MADE_UP = "\nfn made_up<T>() -> Content<T> {\n    loop {}\n}\n"

CRATES = {"core": "async_core", "runtime": "rattle_async"}


def refusal(root, work, mutation):
    """The first error that the broken code gives, or none if it passes."""
    name, file, old, new = mutation
    package = file.split("/")[0]
    trial = f"{CRATES[package]}.dev"
    runfiles = root / "bazel-bin" / package / f"{trial}.runfiles"
    copy = pathlib.Path(tempfile.mkdtemp(dir=work))
    shutil.copytree(runfiles / "_main", copy / "_main")
    for entry in runfiles.iterdir():
        if entry.name not in ("_main", "MANIFEST"):
            (copy / entry.name).symlink_to(entry)
    path = copy / "_main" / file
    source = path.read_text()
    if source.count(old) != 1:
        return f"BAD MUTATION: its text is there {source.count(old)} times"
    source = source.replace(old, new)
    if "made_up" in new:
        source += MADE_UP
    path.chmod(0o644)
    path.write_text(source)
    run = subprocess.run(
        ["nice", "-n", "15", f"{package}/{trial}"], cwd=copy / "_main", text=True, capture_output=True,
        env={**os.environ, "RATTLE_DEV_STATE": str(copy / "state")}, check=False)
    output = run.stdout + run.stderr
    if run.returncode == 0:
        return None
    if len(sys.argv) > 1:
        print(output)
    errors = [line for line in output.splitlines() if line.startswith("error")]
    return errors[0] if errors else output[:300]


def main():
    root = pathlib.Path(__file__).resolve().parent.parent
    word = sys.argv[1] if len(sys.argv) > 1 else ""
    chosen = [mutation for mutation in MUTATIONS if word in mutation[0]]
    for package, crate in CRATES.items():
        subprocess.run(["bazel", "run", "--ui_event_filters=-info", "--noshow_progress", f"//{package}:{crate}.dev"],
                       cwd=root, check=True, stdout=subprocess.DEVNULL)
    missed = 0
    with tempfile.TemporaryDirectory() as work, concurrent.futures.ThreadPoolExecutor(int(os.environ.get("JOBS", "3"))) as pool:
        for mutation, error in zip(chosen, pool.map(lambda it: refusal(root, work, it), chosen)):
            if error is None or error.startswith("BAD"):
                missed += 1
                print(f"MISSED   {mutation[0]}: {error or 'the broken code passes'}")
            else:
                print(f"refused  {mutation[0]}\n           {error[:150]}")
    print(f"{len(chosen) - missed} of {len(chosen)} broken versions were refused")
    sys.exit(missed != 0)


main()
