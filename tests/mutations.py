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

STATE, SHELF, TASKS = "core/src/state.rt", "core/src/shelf.rt", "core/src/tasks.rt"
SIDE, TIMERS, SOURCES = "core/src/direction.rt", "core/src/timers.rt", "core/src/sources.rt"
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
     "put_over(&mut self.phase, Phase::Running);\n        self.is_canceled",
     "put_over(&mut self.phase, Phase::Running);\n        false"),
    ("a task that is done may be polled again", STATE,
     "put_over(&mut self.phase, Phase::Done);", "put_over(&mut self.phase, Phase::Scheduled);"),
    ("the last job that was woken goes first", SHELF,
     "        self.jobs.push_back(job);\n        bell", "        self.jobs.push_front(job);\n        bell"),
    ("the newest job is taken first", SHELF,
     "match self.jobs.pop_front() {\n            Some(job) => Next::Run", "match self.jobs.pop_back() {\n            Some(job) => Next::Run"),
    ("the queue loses a job", SHELF,
     "        self.jobs.push_back(job);\n        bell", "        let _job = job;\n        bell"),
    ("a worker stops while tasks are left", SHELF, "None if self.is_over => Next::Stop,", "None if true => Next::Stop,"),
    ("a worker sleeps on a job", SHELF, "if self.jobs.is_empty() && !self.is_over {", "if !self.is_over {"),
    ("a worker sleeps through the end", SHELF, "if self.jobs.is_empty() && !self.is_over {", "if self.jobs.is_empty() {"),
    ("a push leaves the worker asleep", SHELF,
     "let bell = self.take_bell();\n        self.jobs.push_back(job);", "let bell = None;\n        self.jobs.push_back(job);"),
    ("a push forgets to ring", EXECUTOR, "        ring(bell);\n        count > 1", "        count > 1"),
    ("a thief loses what it took", EXECUTOR,
     "(shelf.land(stolen), shelf.len())", "{ let _stolen = stolen; (None, shelf.len()) }"),
    ("a thief leaves what it took out", SHELF,
     "Some(job) => Some((job, Stolen(taken))),", "Some(job) => Some((job, Stolen(VecDeque::new()))),"),
    ("a thief takes the newest jobs", SHELF,
     "match queue.pop_front() {\n            Some(job) => taken.push_back(job),",
     "match queue.pop_back() {\n            Some(job) => taken.push_back(job),"),
    ("stolen jobs go behind the others", SHELF,
     "    let later = mem::replace(queue, VecDeque::new());\n    move_all(&mut jobs, later);\n"
     "    mem::replace(queue, jobs).destroy_empty();", "    jobs = jobs;\n    move_all(queue, jobs);"),
    ("a list that is closing takes a task", TASKS,
     "if self.is_closing || self.next_id == u64::MAX {", "if self.next_id == u64::MAX {"),
    ("two tasks share a number", TASKS, "self.next_id += 1;", ""),
    ("the wrong task leaves the list", TASKS, "self.live.remove(id as u128)", "self.live.remove(0)"),
    ("a shutdown doesn't close the list", TASKS, "        self.is_closing = true;\n", ""),
    ("a shutdown forgets the tasks that are left", TASKS, "(self.live.clone_values(), ", "(Vec::new(), "),
    ("a list says that it is empty before the shutdown", TASKS,
     "(Some(handle), self.is_closing && self.live.first_key().is_none())",
     "(Some(handle), self.live.first_key().is_none())"),
    ("a list says twice that it is empty", TASKS,
     "None => (None, false),", "None => (None, self.is_closing && self.live.first_key().is_none()),"),
    ("a runtime has no worker", EXECUTOR,
     "        workers.push(Worker::new());\n        while", "        while"),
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
     "{ (shelf.push(job), shelf.len()) });",
     "{ let _ = self.tasks.with(|tasks| total_if { ⊤ } panics_only_if { ⊥ } { tasks.has_tasks() });"
     " (shelf.push(job), shelf.len()) });"),
    ("a worker is woken under a lock", EXECUTOR,
     "{ (shelf.push(job), shelf.len()) });", "{ ring(shelf.push(job)); (None, shelf.len()) });"),
    ("a waker rings under a lock", JOIN,
     "let (outcome, _waker) = self.slot.with(move |slot| total_if { ⊤ } panics_only_if { ⊥ } { slot.take(waker) });",
     "let outcome = self.slot.with(move |slot| total_if { ⊤ } panics_only_if { ⊥ } { slot.take(waker).0 });"),
    ("a task that was woken isn't queued", TASK,
     """        if let Some(job) = self.task.wake() {
            self.shared.push(job);
        }""",
     "        let _job = self.task.wake();"),
    ("a job gets the token of another task", TASK,
     "        Job { task, work: Work { future, waker }, token }",
     "        let (_state, other) = State::<Work>::new();\n        let _token = token;\n"
     "        Job { task, work: Work { future, waker }, token: other }"),
    ("a task is polled after it finished", TASK,
     "        drop(work);\n", "        let _again = work.future.as_mut().poll(&mut Context::from_waker(Waker::noop()));\n"
     "        drop(work);\n        let _again = work.future.as_mut().poll(&mut Context::from_waker(Waker::noop()));\n"),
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
    with tempfile.TemporaryDirectory() as work, concurrent.futures.ThreadPoolExecutor(3) as pool:
        for mutation, error in zip(chosen, pool.map(lambda it: refusal(root, work, it), chosen)):
            if error is None or error.startswith("BAD"):
                missed += 1
                print(f"MISSED   {mutation[0]}: {error or 'the broken code passes'}")
            else:
                print(f"refused  {mutation[0]}\n           {error[:150]}")
    print(f"{len(chosen) - missed} of {len(chosen)} broken versions were refused")
    sys.exit(missed != 0)


main()
