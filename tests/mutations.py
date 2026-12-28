#!/usr/bin/env python3
"""Breaks the code in many ways, and checks that the compiler or a proof refuses each one.

Run it from the repository's root:  tests/mutations.py [word]
With a word, it runs only the mutations whose names or files have it. It changes only a copy of the sources.

One kind of mistake passes, so it isn't here: code that never goes on, such as `loop { thread::park() }` in a worker. The
theorems assume that a worker that can do something does it in the end.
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
SEAT, CREW = "core/src/seat.rt", "core/src/crew.rt"
BUDGET, SENTRY = "core/src/budget.rt", "core/src/sentry.rt"
PERMITS, FLAG, TICKS, GROUP, CAST, AHEAD, REPLY = (
    f"core/src/{name}.rt" for name in ("permits", "flag", "ticks", "group", "cast", "ahead", "reply"))
SELECT, WAIT, NUDGE = "kit/src/select.rt", "kit/src/wait.rt", "core/src/nudge.rt"
TIME, CONTEXT = "runtime/src/time.rt", "runtime/src/context.rt"
LINE, STAFF = "core/src/line.rt", "core/src/staff.rt"
EXECUTOR, TASK, JOIN, NET, REACTOR = (f"runtime/src/{name}.rt" for name in ("executor", "task", "join", "net", "reactor"))
TURNS, SOURCE = "runtime/src/turns.rt", "runtime/src/source.rt"
TRANSIT, PIPE = "core/src/transit.rt", "runtime/src/pipe.rt"

# What it breaks, the file, the text to replace, and the new text.
MUTATIONS = [
    ("what comes into a pipe isn't counted", TRANSIT, "        self.waits = count;\n", ""),
    ("what goes out of a pipe isn't counted", TRANSIT, "        self.waits -= count;\n", ""),
    ("more goes out of a pipe than it has", TRANSIT, "        self.waits -= count;", "        self.waits = self.waits.saturating_sub(count + 1);"),
    ("a pipe takes more while something waits", PIPE,
     "    if pipe.waits() > 0 {\n        return Ok(pipe.waits());\n    }\n", ""),
    ("a pipe that has something says that this is the end", PIPE, "        return Ok(pipe.waits());", "        return Ok(0);"),
    ("a read into a pipe doesn't say that it came", PIPE, "            pipe.transit.come(count);\n", ""),
    ("a write from a pipe leaves the count", PIPE, "            pipe.transit.go(count);\n", ""),
    ("a write from a pipe that moves nothing passes for one that did", PIPE,
     "            if count == 0 {\n                return Err(io::Error::from(io::ErrorKind::WriteZero));\n            }\n", ""),
    ("a count of bytes that Linux didn't give", PIPE, "Ok(count) }\n}", "Ok(most) }\n}"),
    ("a count of bytes that can't be is believed", PIPE,
     "if count > most { Err(io::Error::from(io::ErrorKind::InvalidData)) } else { Ok(count) }", "Ok(count)"),
    ("bytes move the wrong way", PIPE, "linux::splice(from, None, to, None, most, NONBLOCK)", "linux::splice(to, None, from, None, most, NONBLOCK)"),
    ("a wait for a side that nobody cleared", SOURCE, "        let cleared = watched.clear(side);\n",
     "        let cleared = crate::net::Cleared(side);\n"),
    ("a deadline comes too soon", TICKS, "now + duration as u64 }", "now }"),
    ("a deadline comes late", TICKS, "if duration >= most - now as u128 { u64::MAX }", "if duration >= 1 << 60 { u64::MAX }"),
    ("a scoped poll forgets its snapshot", CONTEXT,
     "        let _restore = enter(&mut self.view);",
     "        self.value = None;\n        let _restore = enter(&mut self.view);"),
    ("a timeout loses the output", TIME, "            return Poll::Ready(Ok(output));", "            let _lost = output;"),
    ("a nudge that came early is lost", NUDGE, "        let was_here = self.is_here;\n        self.is_here = false;\n        was_here",
     "        self.is_here = false;\n        false"),
    ("a nudge stays for ever", NUDGE, "        self.is_here = false;\n        was_here", "        was_here"),
    ("a wake leaves no nudge", NUDGE, "        self.is_here = true;\n", ""),
    ("a thread stops its wait with no output", WAIT, "            return output;\n        }", "            let _lost = output;\n        }"),
    ("a permit that comes back is free while somebody waits", PERMITS,
     "                let _ = self.granted.insert(id, ());\n                return Some(Owed(waker));",
     "                self.free = self.free.saturating_add(1);\n                return Some(Owed(waker));"),
    ("a permit is lost when nobody waits", PERMITS, "        self.free = self.free.saturating_add(1);\n        None", "        None"),
    ("a permit passes those who wait", PERMITS,
     "if let Some(id) = self.waiting.first_key() {", "if let Some(id) = None::<u128> {"),
    ("a permit that was kept for somebody who left is lost", PERMITS,
     "(self.waiting.remove(id as u128), slip)", "{ let _ = slip; (self.waiting.remove(id as u128), None) }"),
    ("a permit out of nothing", PERMITS, "        self.free -= 1;\n", ""),
    ("a waiter isn't stored", PERMITS, "None => Asked::Queued(self.waiting.insert(id as u128, waker)),",
     "None => Asked::Queued(Some(waker)),"),
    ("somebody waits for what has happened", FLAG, "        if self.is_set {\n            return Err(waker);\n        }\n", ""),
    ("a flag forgets to tell", FLAG, "        self.is_set = true;\n        Givers(mem::replace(&mut self.waiting, Table::new()))",
     "        self.is_set = true;\n        Givers(Table::new())"),
    ("a tick comes twice", TICKS, "(missed as u128 + 1)", "(missed as u128)"),
    ("late ticks all come", TICKS, "if now > last { (now - last) / period } else { 0 }", "0"),
    ("a task's result comes out twice", GROUP, "self.done.pop_front()", "self.done.front().cloned()"),
    ("a task that ended still counts", GROUP, "let handle = self.live.remove(id as u128);", "let handle: Option<Option<H>> = None;"),
    ("a set doesn't tell who waits", GROUP, "            Some(waker) => Some(Owed(waker)),\n            None => None,\n        };\n        (handle, waiter)",
     "            Some(waker) => { self.waiter = Some(waker); None }\n            None => None,\n        };\n        (handle, waiter)"),
    ("the last result comes first", GROUP, "self.done.pop_front()", "self.done.pop_back()"),
    ("two tasks with one number", GROUP, "self.next_id = id + 1;", "self.next_id = id;"),
    ("a slow receiver isn't told what it missed", CAST,
     "return Heard::Missed(self.first - number, self.first, waker);", "return Heard::Missed(0, self.first, waker);"),
    ("a receiver gets the wrong item", CAST, "match self.items.get(place as usize) {", "match self.items.get(0) {"),
    ("a line for all grows for ever", CAST, "if self.items.len() < self.room {", "if true {"),
    ("an item's number is reused", CAST, "        self.first = self.first.saturating_add(1);\n", ""),
    ("a receiver misses the end", CAST, "        if self.is_closed {\n            return Heard::Silence(waker);\n        }\n", ""),
    ("receivers aren't told of an item", CAST,
     "let givers = Givers(mem::replace(&mut self.waiting, Table::new()));", "let givers = Givers(Table::new());"),
    ("the oldest item stands for the newest", CAST, "match self.items.back() {", "match self.items.front() {"),
    ("bytes come out in another order", AHEAD, "Some(mem::replace(&mut self.bytes, rest))", "Some(rest)"),
    ("a byte is lost after a line", AHEAD, "let rest = self.bytes.split_off(size + 1);\n                let mut line = mem::replace(&mut self.bytes, rest);",
     "let mut rest = self.bytes.split_off(size + 1);\n                let _ = rest.pop();\n                let mut line = mem::replace(&mut self.bytes, rest);"),
    ("a line keeps its line feed", AHEAD, "                let _ = line.pop();\n", ""),
    ("a line may be too long", AHEAD, "        if size > most { Line::TooLong } else { Line::More }", "        Line::More"),
    ("a line ends at the wrong byte", AHEAD, "== b'\\n'", "== b'\\r'"),
    ("a second answer replaces the first", REPLY, "put(self, Reply::Full(first));\n                (Some(answer), None)",
     "put(self, Reply::Full(answer));\n                (Some(first), None)"),
    ("an answer doesn't tell who waits", REPLY, "Some(waker) => (None, Some(Owed(waker))),", "Some(_waker) => (None, None),"),
    ("an answer is gone before it is taken", REPLY, "Reply::Empty(waiter) => {\n                put(self, Reply::Full(answer));",
     "Reply::Empty(waiter) => {\n                let _lost = answer;"),
    ("select loses an output", SELECT,
     "return Poll::Ready(Either::First(output));", "let _lost = output;"),
    ("join says that it is done when only one is", SELECT, "if !one || !other {", "if !one {"),
    ("join forgets that one has given its output", SELECT, "        *stage = Stage::Done(Some(output));\n", "        let _lost = output;\n"),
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
     "            Err(finished) => {\n",
     "            Err(finished) => {\n                let (_state, other) = State::<Work>::new();\n"
     "                let mut context = Context::from_waker(Waker::noop());\n"
     "                let _last = poll(&task, &other, &mut work.future, &mut context);\n"),
    ("a task that was canceled isn't done", STATE,
     "            put_over(&mut self.phase, Phase::Done);\n            return Err(Finished(()));",
     "            put_over(&mut self.phase, Phase::Running);\n            return Err(Finished(()));"),
    ("a new socket gets the number of an old one", SOURCES, "self.next_id = id + 1;", "self.next_id = id;"),
    ("a waker comes back after an event", SIDE, "        self.is_ready = true;\n        self.waiter.take()",
     "        self.is_ready = true;\n        None"),
    ("a task that is done may be polled again", STATE,
     "        token.advance(&mut self.mine);\n        put_over(&mut self.phase, Phase::Done);",
     "        token.advance(&mut self.mine);\n        put_over(&mut self.phase, Phase::Scheduled);"),
    ("the last job that was woken goes first", SHELF,
     "        self.jobs.push_back(job);\n        bell", "        self.jobs.push_front(job);\n        bell"),
    ("the newest job is taken first", SHELF,
     "match self.jobs.pop_front() {\n            Some(job) => Next::Run", "match self.jobs.pop_back() {\n            Some(job) => Next::Run"),
    ("the queue loses a job", SHELF,
     "        self.jobs.push_back(job);\n        bell", "        let _job = job;\n        bell"),
    ("a worker stops while tasks are left", SHELF, "None if self.is_over => Next::Stop,", "None if true => Next::Stop,"),
    ("a worker sleeps on a job", SHELF, "if !self.jobs.is_empty() || self.is_over {", "if self.is_over {"),
    ("a worker sleeps through the end", SHELF, "if !self.jobs.is_empty() || self.is_over {", "if !self.jobs.is_empty() {"),
    ("a push leaves the worker asleep", SHELF,
     "let bell = self.take_bell();\n        self.jobs.push_back(job);", "let bell = None;\n        self.jobs.push_back(job);"),
    ("a push forgets to ring", EXECUTOR, "        self.ring(bell);\n        if count > 1", "        if count > 1"),
    ("a thief loses what it took", SHELF,
     "let room = put_first(&mut self.jobs, rest);", "let _rest = rest;\n        let room = VecDeque::new();"),
    ("a thief leaves what it took out", SHELF,
     "Haul::Took(Stolen { first, rest: taken, polls })", "Haul::Took(Stolen { first, rest: VecDeque::new(), polls })"),
    ("a worker searches on after the end", SHELF, "            None if self.is_over => Next::Stop,\n", ""),
    ("a worker's thread ends while the runtime goes on", EXECUTOR,
     "                Done::Go(turn) => turn,", "                Done::Go(_turn) => return,"),
    ("a worker sleeps and leaves no bell", EXECUTOR,
     "                Err(still) => asleep = still,\n            }\n            thread::park();\n        }\n    }",
     "                Err(still) => asleep = still,\n            }\n            thread::park();\n        }\n    }\n\n"
     "    #[partial]\n    #[unconfined]\n    fn nod(&self, ready: Ready) -> Risen {\n        thread::park();\n"
     "        Risen { seat: ready.seat }\n    }"),
    ("a worker sleeps and doesn't ask for the seat", EXECUTOR,
     "self.sleep(me, self.reactor.ask(tired))", "self.sleep(me, tired)"),
    ("a worker keeps the seat while it works", REACTOR,
     "        let (turn, bell) = self.desk.with(move |desk| total_if { ⊤ } panics_only_if { ⊥ } { desk.leave(risen) });",
     "        let _risen = risen;\n"
     "        let (turn, bell) = self.desk.with(move |_desk| total_if { ⊤ } panics_only_if { ⊥ } { (Turn::fresh(), None) });"),
    ("a worker loses the seat", SEAT, "            self.has_seat = true;\n", ""),
    ("two workers get the seat", SEAT, "            self.has_seat = false;\n", ""),
    ("a worker that asks for the seat doesn't get it", SEAT,
     "Ready { seat: self.take() }", "let _ = self;\n        Ready { seat: None }"),
    ("a worker looks for events without the seat", EXECUTOR,
     "                Err(still) => asleep = still,\n            }\n            thread::park();\n        }",
     "                Err(still) => asleep = still,\n            }\n            let _events = self.reactor.wait_for_events(asleep.seat(), true);\n        }"),
    ("a worker gives the seat back and hasn't looked for events", EXECUTOR,
     "        let looked = self.reactor.handle(events);\n        self.reactor.leave(risen, looked)",
     "        let _events = events;\n        self.reactor.leave(risen)"),
    ("a worker forgets the events that it got", EXECUTOR,
     "                let looked = self.reactor.handle(events);\n                return self.reactor.leave(risen, looked);",
     "                return self.go_back(risen);"),
    ("the sentry rests while the seat lies there", SEAT, "if !self.has_seat && may_rest {", "if may_rest {"),
    ("the seat comes back and the sentry rests on", SEAT, "let bell = self.rouse();", "let bell = None;"),
    ("the sentry sees the seat lie there and does nothing", SEAT, "if self.has_seat && self.is_stale {", "if false {"),
    ("the sentry calls a worker although somebody was there", SEAT,
     "        self.is_stale = false;\n        if self.has_seat {", "        if self.has_seat {"),
    ("the sentry calls the same worker for ever", SENTRY,
     "if worker + 1 < of { worker + 1 } else { 0 }", "{ let _of = of; worker }"),
    ("the sentry takes a bell and doesn't ring it", EXECUTOR,
     "                Called::Hit(post, bell) => {\n                    self.ring(Some(bell));", "                Called::Hit(post, _bell) => {"),
    ("the sentry ends while the runtime goes on", EXECUTOR,
     "                Check::Doze(same) => {\n                    self.doze();\n                    same\n                }",
     "                Check::Doze(_same) => return,"),
    ("a busy worker never looks for events", SHELF, "if count < POLLS {", "if true {"),
    ("a busy worker forgets how often it polled", SHELF, "Turn { polls: Polls { count } }", "Turn { polls: Polls { count: 0 } }"),
    ("a thief forgets how often it polled", SHELF, "(Held(first, polls), bell, Spare", "(Held(first, Polls { count: 0 }), bell, Spare"),
    ("the bell of the worker that waits for events is for `park`", SHELF,
     "Some(_) => Bell::Reactor,", "Some(_) => Bell::Thread(thread),"),
    ("the bell of a worker in `park` goes to the reactor", SHELF,
     "None => Bell::Thread(thread),", "None => Bell::Reactor,"),
    ("a timer doesn't say that a worker waits for events", SEAT, "        !self.has_seat\n", "        self.has_seat\n"),
    ("a worker leaves its bell when an event wakes it", SHELF,
     "(Risen { seat }, mem::replace(&mut self.sleeper, None))", "(Risen { seat }, None)"),
    ("a worker thinks that somebody took its bell", EXECUTOR,
     "Err(still) => asleep = still,", "Err(_still) => return Risen { seat: None },"),
    ("the workers stop after the first list has reported", TASKS, "let is_last = self.left == 1;", "let is_last = true;"),
    ("the end of the last list isn't counted", EXECUTOR,
     "            if let Some(emptied) = emptied {\n                self.close_one(emptied);\n            }\n",
     "            let _emptied = emptied;\n"),
    ("the workers aren't told of the end", EXECUTOR, "            over.told();\n", ""),
    ("a task that is done stays in its list", TASK, "        let _handle = shared.remove(&task, finished);\n", ""),
    ("a second shutdown counts a list again", TASKS,
     "let is_empty = !self.is_closing && self.live", "let is_empty = self.live"),
    ("a thief takes the newest jobs", SHELF,
     "match queue.pop_front() {\n            Some(job) => taken.push_back(job),",
     "match queue.pop_back() {\n            Some(job) => taken.push_back(job),"),
    ("stolen jobs go behind the others", SHELF,
     "    let later = mem::replace(queue, VecDeque::new());\n    let room = move_all(&mut jobs, later);\n"
     "    mem::replace(queue, jobs).destroy_empty();", "    jobs = jobs;\n    let room = move_all(queue, jobs);"),
    ("a list that is closing takes a task", TASKS,
     "if self.is_closing || self.next_id == u64::MAX {", "if self.next_id == u64::MAX {"),
    ("two tasks share a number", TASKS, "self.next_id += 1;", ""),
    ("the wrong task leaves the list", TASKS, "self.live.remove(id as u128)", "self.live.remove(0)"),
    ("a shutdown doesn't close the list", TASKS, "        self.is_closing = true;\n", ""),
    ("a shutdown forgets the tasks that are left", TASKS, "(self.live.clone_values(), if", "(Vec::new(), if"),
    ("a list says that it is empty before the shutdown", TASKS,
     "let is_last = self.is_closing && self.live", "let is_last = self.live"),
    ("a list says twice that it is empty", TASKS,
     "None => (None, None),", "None => (None, if self.is_closing { Some(Emptied(())) } else { None }),"),
    ("a runtime has no worker", EXECUTOR,
     "        workers.push(worker);\n        turns.push(turn);\n        while",
     "        let _worker = worker;\n        turns.push(turn);\n        while"),
    ("a runtime has fewer workers than asked for", EXECUTOR,
     "while workers.len() < count {", "while workers.len() < count && workers.len() < 64 {"),
    ("not every worker has a bit", EXECUTOR,
     "while sleepers.len() < crew::words(workers.len()) {", "while sleepers.len() < 1 {"),
    ("a worker's bit is another's", CREW, "1 << (worker % WIDTH)", "1 << (worker / WIDTH % WIDTH)"),
    ("the worker that is picked isn't the one with the bit", CREW,
     "Some(word * WIDTH + place as usize)", "Some(place as usize)"),
    ("a worker that sleeps isn't found", CREW, "if bits == 0 {", "if bits == 0 || word > 0 {"),
    ("a poll is never refused an operation", BUDGET, "(Budget::full(), false)", "(Budget::full(), true)"),
    ("an operation takes nothing from the budget", BUDGET, "left: self.left - 1", "left: self.left"),
    ("an operation is refused too early", BUDGET, "if self.left == 0 {", "if self.left <= 1 {"),
    ("a refused operation doesn't wake its task", TURNS, "            refused.wake(context.waker());\n", ""),
    ("an event is lost between a try and a wait", SIDE, "if self.is_ready {", "if false {"),
    ("an event isn't recorded", SIDE, "self.is_ready = true;", ""),
    ("an empty source table reports work", SOURCES, "self.all.first_key().is_none()", "false"),
    ("an empty timer table reports work", TIMERS, "self.waiting.first_key().is_none()", "false"),
    ("an empty task list reports work", TASKS, "self.live.first_key().is_some()", "true"),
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
     "{ shelf.stop(&over) }", "{ self.ring(shelf.stop(&over)); None }"),
    ("a waker rings under a lock", JOIN,
     "let (outcome, _waker) = self.slot.with(move |slot| total_if { ⊤ } panics_only_if { ⊥ } { slot.take(waker) });",
     "let outcome = self.slot.with(move |slot| total_if { ⊤ } panics_only_if { ⊥ } { slot.take(waker).0 });"),
    ("a task that was woken isn't queued", TASK,
     """        if let Some(job) = self.rouse() {
            self.queue.push(job);
        }""",
     "        let _job = self.rouse();"),
    ("a job gets the token of another task", TASK,
     "        Job { task, work: Work { future, waker }, token }",
     "        let (_state, other) = State::<Work>::new();\n        let _token = token;\n"
     "        Job { task, work: Work { future, waker }, token: other }"),
    ("a task is polled after it finished", TASK,
     "                drop(work);\n                task.state",
     "                drop(work);\n                let _again = work.future.as_mut().poll(&mut Context::from_waker(Waker::noop()));\n"
     "                task.state"),
    ("a handle gets a result that its future didn't give", JOIN,
     "let slot = Slot { of: Seen::of(future), content: Content::Empty(None) };",
     "let slot = Slot { of: Seen::of(future), content: Content::Empty(None) };\n"
     "    let _ = future;\n    let slot = Slot { of: slot.of, content: made_up() };"),
    ("a write runs past the end", SOURCE, "written += count;", "written += count + 1;"),
    ("an item is taken and those who wait for room aren't called", LINE,
     "Taken::Item(item, waker, Givers(mem::replace(&mut self.givers, Table::new())))", "Taken::Item(item, waker, Givers(Table::new()))"),
    ("an item passes the others", LINE, "        let taker = mem::replace(&mut self.taker, None);\n        self.items.push_back(item);",
     "        let taker = mem::replace(&mut self.taker, None);\n        self.items.push_front(item);"),
    ("the line takes an item too many", LINE, "self.items.len() >= self.room {\n            return Given", "self.items.len() > self.room {\n            return Given"),
    ("who takes sleeps on after the end", LINE, "                if self.is_closed {\n                    return Taken::Ended(waker);\n                }\n", ""),
    ("an item comes and who takes isn't called", LINE, "Given::There(waker, taker)", "let _taker = taker;\n        Given::There(waker, None)"),
    ("blocking work waits while a thread sleeps", STAFF, "if self.idle > 0 && self.called < usize::MAX {", "if false {"),
    ("one thread too many for blocking work", STAFF, "if self.threads < self.most {", "if self.threads <= self.most {"),
    ("a free thread takes another's call", STAFF, "        let Free(()) = free;\n",
     "        let Free(()) = free;\n        self.called = self.called.saturating_sub(1);\n"),
]

MADE_UP = "\nfn made_up<T>() -> Content<T> {\n    loop {}\n}\n"

# How many threads each check has.
THREADS = os.environ.get("THREADS", "6")

CRATES = {"core": "async_core", "runtime": "rattle_async", "kit": "async_kit"}


def refusal(root, work, states, mutation):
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
    shutil.copytree(states / package, copy / "state")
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
        ["nice", "-n", "15", f"{package}/{trial}", "--threads", THREADS], cwd=copy / "_main", text=True, capture_output=True,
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
    chosen = [mutation for mutation in MUTATIONS if word in mutation[0] or word in mutation[1]]
    missed = 0
    with (tempfile.TemporaryDirectory() as work, tempfile.TemporaryDirectory() as states,
          concurrent.futures.ThreadPoolExecutor(int(os.environ.get("JOBS", "4"))) as pool):
        # Each broken version starts from the state of the right one, so just what changed is checked again.
        states = pathlib.Path(states)
        for package, crate in CRATES.items():
            subprocess.run(["bazel", "run", "--ui_event_filters=-info", "--noshow_progress", f"//{package}:{crate}.dev", "--", "--threads", THREADS],
                           cwd=root, check=True, stdout=subprocess.DEVNULL,
                           env={**os.environ, "RATTLE_DEV_STATE": str(states / package)})
        for mutation, error in zip(chosen, pool.map(lambda it: refusal(root, work, states, it), chosen)):
            if error is None or error.startswith("BAD"):
                missed += 1
                print(f"MISSED   {mutation[0]}: {error or 'the broken code passes'}")
            else:
                print(f"refused  {mutation[0]}\n           {error[:150]}")
    print(f"{len(chosen) - missed} of {len(chosen)} broken versions were refused")
    sys.exit(missed != 0)


main()
