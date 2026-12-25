# What the runtime promises

This is the specification, first in plain words and then where Rattle's logic says the same. [README.md](README.md) has the table of what is proved and what is tested.

## The parts

- A **task** is a future that the runtime polls until it is ready. It is always in one of five stages:

  | Stage | Meaning | Who has the future |
  | --- | --- | --- |
  | idle | It waits to be woken | The task |
  | scheduled | It is in the queue, or on its way there | Its one job |
  | running | A thread polls it | That thread |
  | notified | A thread polls it, and it was woken meanwhile | That thread |
  | done | Its future is gone, or is being dropped | Nobody, or the thread that drops it |

- A **job** is a task that is ready, with its future and a **token**. The token is half of a ghost number, and the other half stays with the task. There are only ever two halves, so there is only one token.
- A **worker** is a thread that polls tasks. Each has a **queue** behind a lock of its own, and takes the oldest job there. If there is none, it **steals** the older half of another worker's queue.
- A **bell** wakes one worker that sleeps. The worker leaves it in its queue before it sleeps, and whoever puts a job there gets the bell and has to ring it.
- The **reactor** knows the sockets and timers, and who waits for them. It has one **seat**. The worker that has it sleeps in `epoll_wait` until a socket is ready, a timer is due or its bell rings, and wakes the tasks that wait for that. The others sleep in `thread::park`. While nobody has the seat, it lies on the **desk**.

The decisions that the promises need are in the crate `core`, which starts no thread and takes no lock. The crate `runtime` calls it under locks. Every function of `core` is proved never to panic, and to end, except that `place.rt` reads a thread local, of which the library doesn't say that it ends.

The other decisions are which queue a new job joins, who steals from whom, and which worker is woken to steal. No promise depends on them, so they are plain code in [executor.rt](runtime/src/executor.rt).

## Job context

[`Scoped<F>`](runtime/src/context.rt) pairs a future with a snapshot. The [poll proof](runtime/proofs/Polls.antt)
keeps that snapshot unchanged. Every step advances the inner future according to its own `reaches` relation, and
a ready result comes from that future. The constructor `scope` preserves the supplied future. `scope_call` takes
the precondition of the function that makes the future and promises its postcondition for the wrapped future.

[`Shared::spawn`](runtime/src/executor.rt) captures the active value before it queues the future. With a value,
[`pin_for_task`](runtime/src/context.rt) pins the reporting future and its snapshot together in one box.
Without one, it pins the reporting future directly. The worker loop starts on a fresh thread and runs one
job at a time. Every scoped poll restores the previous view before the next job runs. This lets an unscoped
task skip context installation. An explicit `detached` scope still has to mask its caller's value.

The snapshot travels with the pinned future when a worker steals its job. It contains a strong owner and a
weak view. A poll lends the view to the worker and takes it back when the guard restores the previous view.
This avoids changing the reference count on every poll. The proof preserves the strong owner. As with any
thread-local access, taking back the correct weak view depends on the behavior of the thread's slot.

The library gives no contract connecting one access to a thread local with the next. As with the budget, the
argument that a child sees its parent's value relies on the thread keeping what it wrote. Type lookup, the
choice of value at spawn, restoration on cancellation and isolation across workers are [tested](tests/context/src/main.rt).
The poll proof alone makes no claim about these, nor about which value a destructor sees.

## The promises

**1. No memory errors or data races.** Rattle gives this to every program that it verifies.

**2. One poll at a time, and one end.** At most one thread polls a task at a time, and none does after the task is done. The task is done at most once. A handle gets a result only if the task's own future gave it, and gets it once.

- Polling takes the future itself, which has one owner. `State` has no way to copy it, and doesn't ask that it can be dropped, so the compiler refuses a path that loses it.
- `PollsAreApart` and `EndIsFinal` in [TaskHistory.antt](core/specs/TaskHistory.antt) hold of every history of a task: between two polls the first one ends, and after the end there is no other poll or end.
- `Slot` in [join.rt](runtime/src/join.rt) has the invariant `IsResultOf`: a result that is there is one that this future, as it was when `spawn` got it, can give after some polls. `Runtime::run` and an awaited `JoinHandle` promise that in their contracts.

**3. No queue loses, repeats or invents a job.** The contract of each method of [Shelf](core/src/shelf.rt) says exactly which jobs are in the queue before and after, in order, and which one it gives. A thief gets the front of the queue, and puts what it doesn't run at once in front of its own.

- The jobs that a thief holds are a `Stolen`, which has no `Drop`. So the compiler refuses code that takes jobs and doesn't put them anywhere.

**4. A cancel cleans up.** After a cancel no new poll begins. The next thread that gets the task drops its future, once. Dropping a future that waits for a socket or a time takes its waker out of the reactor, and dropping a socket takes the socket out.

- `NoPollAfterCancel` holds of every history of a task. The one function that polls asks for the task's token, and a canceled task gives none: `begin` ends it in the same step.
- `CanceledNeverSleeps`: a canceled task is in the queue, or the poll that ran at the time of the cancel puts it there, or it is done. So promise 6 is all that it takes until a thread drops its future. `EndIsFinal` says that this happens once.
- [ReactorHistory.antt](core/specs/ReactorHistory.antt) has every step that the timers and the sockets can take. `ForgottenTimerStaysGone`, `ForgottenWaiterStaysGone` and `ClosedSocketStaysGone`: once a future or a socket is forgotten, nothing of it comes back, whatever the others do. The number of a closed socket is never given again.
- That the `Drop`s of `Sleep`, `Ready` and the sockets call `forget` and `remove` is in their code, one line each, and no theorem says it. The logic can't: any safe code may leak a value and never drop it, so "an entry in the reactor has a living owner" isn't true of every program.
- That a `Drop` runs at the end of an owner's life is Rattle's own rule. As in Rust, `mem::forget` or a cycle of `Arc`s can prevent it.
- A cancel that comes during a poll takes effect when that poll returns. If that poll is the last, the task finishes as if there had been no cancel.

**5. No wake is lost.** After a wake, the task is owed a poll until one begins, or it is done: `NoWakeIsLost`. A task that is owed one is scheduled, or it is notified, and then the thread that polls it gets it back when that poll ends. The type `Woken` has no `Drop`, so the compiler refuses code that gets such a job and doesn't queue it.

For sockets the same is `NoEventIsLost`, and the contracts of [Direction](core/src/direction.rt): if an event came after the last `clear`, `wait` refuses to store a waker, so the future tries again. If a waker is stored, the next event gives it back to be woken.

Each wait needs a `Cleared`, which only `clear` in [net.rt](runtime/src/net.rt) gives, and uses it up. So the compiler refuses code that waits for a socket without a `clear` before it, which could take old news, or a new socket, for something that has just happened. That the code looks between the two is plain from its few loops.

*Somebody always looks for events.* A worker has to go to the desk before it sleeps, and also after it has polled 61 times. It takes the seat if it is there, and has to give it back before it polls again. The values that `Shelf` and [Desk](core/src/seat.rt) give see to this order: `Due`, `Tired`, `Ready`, `Asleep` and `Risen` have no `Drop`, and no other crate can make one.

- `SomebodyWatches` in [Watching.antt](core/specs/Watching.antt): at any time, a worker has the seat, or it lies on the desk and a worker is awake. So the workers can't all sleep in `park`.
- `OneSeat`: while the seat is on the desk, no worker has it, and no two workers ever have it at once.
- `SomeRunExists`: there is a history that meets every assumption, so the theorems aren't about nothing.
- `EventsAreCollected`: from any time on, some worker has the seat again. That needs each worker that is awake to go to the desk in the end, so it needs what promise 6 needs of threads and polls. It is about a runtime that goes on, and says nothing about one that is over.
- A worker which has the seat has to look before it gives it back: `leave` in [reactor.rt](runtime/src/reactor.rt) asks for a `Looked`. Only `handle` makes one, and it takes the `Events` that only `wait_for_events` gives, for which the worker has to have the seat. Neither has a `Drop`. That `wait_for_events` calls `epoll_wait`, and that `handle` wakes whom that names and then the timers that are due, is in the code of these two functions, and no theorem says it.
- The worker with the seat leaves a bell that writes a byte to the socket it waits for, and any other one a bell for `park`: `rest` has this in its contract.

*A long poll doesn't hold up the events.* The worker that had the seat may run a task that computes for long, while the others sleep. So there is one more thread, the **sentry**, if there are two workers or more. It runs no task, so none can hold it up. While some worker is awake it looks at the desk every 10 ms. If the seat has lain there since its last look, it wakes a worker that sleeps, which comes for the seat. While all the workers sleep, it does too, and whoever gives the seat back wakes it.

- `EventsAreCollectedAnyway` in [Sentry.antt](core/specs/Sentry.antt): from any time on, some worker has the seat again, if there is one worker that isn't held up, whatever the tasks on the others do. `SomeHeldUpRunExists` is a history in which one worker never comes back.
- That needs the sentry never to rest while the seat lies there, which is the invariant `guarded` of [Desk](core/src/seat.rt), and to try each worker in turn, which is in the contract of `Round::call` in [sentry.rt](core/src/sentry.rt).
- If every worker is held up, events wait, as nobody is left to run what they wake.
- At each look, the sentry also calls a thief if a job waits in some queue, since nobody was called for a job that was alone behind a long poll. No theorem says that this helps, and `tests/fairness` tests it.

**6. Every ready task gets its turn.** There are two parts.

*No worker sleeps on a job.* `none_waits` is an invariant of `Shelf`: if the worker's bell is there, the queue is empty and the runtime isn't over. A push takes the bell out in the same step that puts the job in. The bell is then an `Owed`, which has no `Drop`, so the compiler refuses code that doesn't ring it.

*Every job in a queue is run in the end, whatever the thieves do and whoever sleeps*: `EveryReadyTaskRuns` in [Workers.antt](core/specs/Workers.antt). It is about every endless history of all queues and workers. A step is one call of a method of `Shelf`, and what it does to the queue is that method's own contract, by the same definitions in [Shelves.antt](core/specs/Shelves.antt). What a worker may do next is a value that the method before gave it: `Turn`, `Held`, `Busy`, `Search`, `Stolen`, `Tired`, `Ready`, `Asleep` or `Risen`. None has a `Drop`, and no other file can make one, so the compiler refuses a worker that leaves the loop that the theorem is about. There is such a history, `SomeRunExists`, with a job, and a queue that is closed: so the theorems aren't about nothing.

The history has to be a fair one: a worker that can do something does it in the end. One that sleeps can as soon as its bell is gone. That is so if

- the threads of the runtime keep getting time from Linux,
- each poll of another task returns, and so does each drop of another task's future, and
- whoever holds a queue's lock gets time, and the lock then goes to each thread that waits for it.

The theorem also takes it that nobody pushes to a queue after all is over. Promise 7 says why.

It doesn't say who steals from whom, when, or how much, so no choice of those can starve a task. It needs stolen jobs to go in front of what came to the thief's queue meanwhile. If they went behind, a job could be stolen for ever and never run.

*No poll goes on for ever only because its sockets are always ready.* Each operation on a socket, a timer or a signal, and each look for the result of a task, asks for a part of the poll's budget first. After 128 of them, one is refused: the task is woken and says that it is pending, so it goes behind the others. `PollsAreBounded` and `NoneIsRefusedEarly` in [Budgets.antt](core/specs/Budgets.antt) hold of every history of [budget.rt](core/src/budget.rt)'s contract. Nothing has been read or written when an operation is refused, so a cancel there loses nothing. A future that isn't the runtime's own, or that computes, isn't counted, and can await `yield_now`. A `timeout` counts its future's operations and not its own timer, so it still ends one that is always ready.

**7. No panic, no deadlock, and an end.**

- The runtime's own steps never panic: `core` as a whole, and queueing, stealing, waking, canceling and closing in `executor.rt` and `task.rt`. Rattle's panics end the process, so a panic in *your* future ends the process too.
- Every lock is a `Lock` from [lock.rt](core/src/lock.rt). It takes only work that is proved to end and never to panic, whatever call it is part of. Taking a lock, waking a task and dropping a future have no such proof, so none of them can happen while a thread holds a lock. So a thread never holds two locks, and no holder waits for anything.
- Each worker has a list of the tasks that were started there. Once a list is closing it takes no new task, and only shrinks: `CloseIsFinal` in [TasksHistory.antt](core/specs/TasksHistory.antt). `close` cancels all that are in it. Each of them is taken once more at most, and then leaves the list.
- A task leaves its list only for a `Finished`, which only the end of a task gives. Then the token that is needed to queue it is gone. Each list gives an `Emptied` exactly once, when it is closed and empty, and as many of those as there are lists make one `Over`: [tasks.rt](core/src/tasks.rt). Only with that can a worker be told to stop. None of the three has a `Drop`, so none can be forgotten.
- So when all is over, no job is left, and none can come. That is an argument over all of these types, and not one theorem.
- `EveryWorkerStops` in [Workers.antt](core/specs/Workers.antt): once a worker's queue is closed and stays empty, the worker stops, whatever it is doing, and even if it sleeps.
- So a shutdown ends, if the polls that run then return, and the drops of the tasks' futures do.

## What each part of the kit promises

Each part has its state in one type of `core`, behind one lock, and every call on it has a contract that says what it gives and what it leaves. The words here say the same as those contracts, which are in `core/specs`. The kit and `runtime` only take the lock, call one of these, and wake whom it names. They can't forget to: `Owed`, `Givers` and `Slip` have no `Drop`, so the compiler refuses code that loses one.

| | What it does, exactly | Proved in |
| --- | --- | --- |
| `select` | While it is pending, both are. Its output is one that the future which it names gave, by that future's own rules. If both are ready, the one that is asked first in this poll wins, and they take turns in that | `Selects` in `kit/specs/Pairs.antt` |
| `join` | It is ready once both are, and then gives both outputs, each one that its own future gave | `Joins` in the same file |
| `Semaphore` | No permit is made or lost: one that comes back goes to who has waited longest, or is free, and then nobody waits. Nobody passes those who wait. A permit that was kept for somebody who left comes out of `forget` | `Asks`, `Returns`, `Forgets` and `NoneWaits` in `Permits.antt` |
| `cancel::Token` | Once it is set it stays set, everybody who waited comes out in that same step, and nobody waits after it | `NoneWaits` in `Flags.antt`, and `flag.rt` |
| `Interval` | It ticks at whole multiples of the period after its start. The next tick is the first of those that is still to come, so late ones are left out | `next_tick` in `ticks.rt` |
| `TaskSet` | Each task comes out once, in the order in which they ended. `None` comes only when no task is left, and nobody waits while there is a result | `Nexts`, `Finishes` and `Waits` in `Groups.antt` |
| `Handle::sleep`, `Handle::timeout` | Both are due when the duration has passed since the call, however late the first poll is, and never before. The output of a timeout is one that its future gave. The future is asked first, so an output that is there counts, even after the time is up | `deadline` in `ticks.rt`, `TimesOut` in `runtime/specs/Results.antt` |
| `wait` | Blocks a thread until the future is ready, and gives an output that the future gave. A wake that comes before the thread looks is still there when it does. `wait_next`, `wait_send` and `Answer::wait` are this | `Gives` in `kit/specs/Waits.antt`, `nudge.rt` |
| `spawn_any` | The handle gives the first thing that the task put in, once | `Fills` and `Takes` in `Replies.antt` |
| `broadcast`, `watch` | A receiver that asks for item n gets item n, or the exact number of those that it has missed, or waits because n hasn't been sent, or hears that there will be none. The line holds no more than its room | `Hears` in `Casts.antt`, and `cast.rt` |
| `Reader` | Each byte comes out once and in order. `exact` gives that many bytes. A line ends at the first line feed, and has no more bytes than was asked for | `IsLine` in `Aheads.antt`, `ahead.rt`, and the contract of `exact` |
| `Pipe`, `read_to`, `write_from` | Bytes go from one socket to another and stay in Linux. `read_to` moves some into an empty pipe and says how many are in there. If some are still there it moves nothing and says how many. `write_from` moves some on, at least one if there is one. After an error, or if the future is dropped, what waited in the pipe still does. What went out, with what is still inside, is what came in, in the same order | `WhatWentOutCameIn` and `NothingStays` in `Transits.antt`, `transit.rt`, and the contracts in `runtime/src/pipe.rt`. They take it from Linux that `splice` does what it says (F) |
| `channel`, `Threads` | As in the table of [README.md](README.md#what-is-proved) | `Lines.antt`, `Staffs.antt` |

What no theorem says of them:

- **That a task which waits is woken in the end.** Each contract names who has to be woken, and the compiler checks that somebody does it. That the task then runs is promise 6.
- **That what is dropped gives back what it had**: a permit, a place in the line, a child token. A type with a `Drop` can't hold a value without one, so `Permit` holds a `Kept` that anybody could drop. This is plain from those few `Drop`s, and tested by thousands of waits that are canceled at any moment.
- **That a thing in `Threads::wrap` is worked on by one job at a time.** There is no contract for it, and none is needed: there is one value, the job has it while it works, and the borrow checker lets nobody else touch it. The next call waits until it is back. A call that is dropped before its work began doesn't begin it.
- **That the task's output is what `TaskSet` and `spawn_any` put in.** It is plain from one line of each. Only a `JoinHandle` proves it, since its type knows the future. A `dyn` in a field can't carry such a contract today, so there is no way to turn a `JoinHandle` into a handle without the future's type.
- **That the clock is read at the call.** It is plain from `Sleep::new`, which `Handle::sleep` and `Handle::timeout` call and which isn't `async`, and tested.
- **That a future of the kit's own counts toward the runtime's limit.** The kit doesn't know the runtime. Channels, broadcasts and what is built on them have a limit of their own, of the same size. A semaphore with a permit free, or a token that is canceled already, has none.
- **What the resolver answers** to `Threads::look_up`. It is the library's.

## What this rests on

Rattle's own [trusted base](https://github.com/anthropics/rattle/blob/main/docs/THREAT_MODEL.md), and these:

**A. Linux's `epoll`.** The proofs say nothing about when Linux reports an event. This is what the reactor assumes, from epoll(7), epoll_ctl(2) and epoll_wait(2). [tests/kernel](tests/kernel/src/main.rt) asks the running kernel for each one, by number.

| | Assumption |
| --- | --- |
| E1 | Adding a socket reports at once what is ready already, with the number that it was added with |
| E2 | With `EPOLLET`, what has been reported isn't reported again without news |
| E3 | New bytes are news, whether or not older ones have been read |
| E4 | If a write found the buffer full, room in it later is news |
| E5 | The peer's end of the connection is news, and makes the socket readable |
| E6 | A socket that was deleted has no more events |
| E7 | Without `EPOLLET`, a socket with unread bytes ends every wait |
| E8 | A wait ends when its time is up, and not before |
| E9 | An event ends a wait that has already begun |
| E10 | Events that don't fit in the buffer are reported by the next waits |
| E11 | A new connection is news to its listener, whether or not older ones wait. To the socket that connects, so is success and refusal: it can write then |
| E12 | A signal is news to a descriptor for signals. [tests/signals](tests/signals/run.sh) tests this one, through the runtime |

**B. Linux's threads.** Its scheduler is fair in the sense of promise 6. `Thread::unpark` ends the thread's `park`, or its next one, and `Condvar` wakes whoever listened before the notice. Both are the library's, which proves that they are safe, and only tests that they wake.

**C. Two `unsafe` calls,** in `Reactor::new` and in `new_socket` for `Handle::connect`. They say that the descriptor that `epoll_create1` or `socket` has just returned belongs to nobody else.

**D. That the pieces are put together right.** Each theorem is about the methods of one piece, by their contracts. That the pieces make the whole promise is an argument in words, for 4, 6 and 7:

- that dropping a future forgets its timers and sockets, and that `Runtime`'s `Drop` closes the pool and then joins each thread, is plain from the code and tested, but no single theorem says it;
- that a history of calls under one lock is a sequence is what a lock means, and the logic has no statement of it here;
- that each poll of a task returns, which the fairness of every history needs: a worker that polls for ever never comes to the desk;
- that a seat goes back to the desk that gave it. Each runtime has one desk, but nothing in the types ties a seat to its desk;
- that `wait_for_events` calls `epoll_wait` and `handle` wakes whom it names, which is in their code and not in a theorem;
- that the sentry asks the queue of the worker that `Round::next` names;
- that shutdown, which rings the bell of the worker with the seat, ends: the theorems about the seat are about a runtime that goes on;
- that a thread local keeps what its thread wrote last, which the budget needs, and that each operation asks for its part;
- that the running threads are a history as `IsRun` in `Workers.antt` wants it: the steps are the real contracts, but that there is such a history, and that it is fair, is about threads and not about one call.

**E. Memory and threads.** Running out of memory, or failing to start a thread in `Runtime::new`, ends the process.

**F. Linux's `splice`,** for `Pipe` alone. The contract of the library's call says that the count is Linux's answer to that call, and `Pipe` keeps to it, but not what Linux did with the bytes. This is assumed, from splice(2), and `tests/kernel` asks for each one too.

| | Assumption |
| --- | --- |
| S1 | A socket with nothing to read gives `EAGAIN` while the pipe is empty, and new bytes are news then, as in E3 |
| S2 | It moves as many bytes as it says. A pipe keeps their order, and gives them from its front |
| S3 | A socket without room gives `EAGAIN` while the pipe has something, and room is news then, as in E4 |
| S4 | It says 0 for a socket whose peer has closed its side, and only once all has been read |
| S5 | A socket whose peer has gone is an error. The `SIGPIPE` that comes with it is ignored, as in every Rattle program |

## Limits

- After 2^64 - 1 tasks that were started by one worker, that worker refuses more, and `spawn` gives a handle that says `Canceled`.
- After 2^64 - 1 timers, two timers with the same time may share an entry, and then one of them may not wake.
- A `JoinHandle::wait`, and the kit's `wait` and what is built on it, block their thread. Called from a task, each can deadlock the runtime, like any other call that blocks.
- A `Runtime` that one of its own tasks drops cancels every task and doesn't wait for its threads, since one of them is its own.
- Two tasks can deadlock each other if each awaits the other. The runtime doesn't look for that.
