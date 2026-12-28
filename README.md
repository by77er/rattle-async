# rattle-async

A small async runtime for [Rattle](https://github.com/anthropics/rattle), a language like Rust whose programs come with machine-checked proofs. It runs on Linux on x86-64: tasks on several threads, TCP sockets, timers, cancellation, timeouts, and signals such as a request to stop.

It is built around its proofs, and it steals work: each worker has a queue of its own, and one that runs out takes half of another's. There is no lock-free code. What the proofs need and what is only for speed are kept apart, so a bad guess about whom to wake or where to steal can cost time, but can't lose or starve a task.

**Published 0.1.0 documentation** [`rattle_async`](https://by77er.github.io/rattle-doc/rattle_async/0.1.0/rattle_async/) · [`async_core`](https://by77er.github.io/rattle-doc/rattle_async/0.1.0/async_core/), made by [rattle-doc](https://github.com/by77er/rattle-doc): each item's contract and whether it is proved.

```rust
#[partial]
#[unconfined]
async fn serve(handle: Handle) -> io::Result<()> {
    let mut listener = handle.listen(SocketAddr::from((Ipv4Addr::LOCALHOST, 7007)))?;
    loop {
        let (stream, _address) = listener.accept().await?;
        let _task = handle.spawn(echo(stream));
    }
}
```

[examples/echo](examples/echo/src/main.rt) is the whole program.

This is a research project. It is not official, not affiliated with Anthropic, and not meant for production.

## A value for a job

A service can give a request a value that its tasks can read. `scope_call` makes the future under that value, then
installs it for each poll. Use `scope(value, future)` if the future is already made.

```rust
use rattle_async::context::{current, scope_call};

let reply = scope_call(41u64, move || {
    let worker = handle.spawn(async { current::<u64>() });
    async move { worker.await }
});
let answer = reply.await; // Ok(Some(41)) if the task ran to completion
```

`spawn`, `spawn_any` and a task set's `spawn` inherit what is active when called, even if the task runs on a different
worker or outlives its parent. There is one value at a time. A nested scope hides the previous value and restores it
after each poll. `current::<T>()` gives `None` outside a scope or for the wrong type. Use a small struct for several
fields. The value has to be `Any + Copy + Send + Sync`. Each scope with a value allocates one `Arc`. A task
inherits a reference to it in the same box as its future. A scoped poll lends the worker a weak reference.
A task spawned outside a scope checks for a value once at spawn. Its polls do no context work.

Use `context::detached(future)` to poll with no value. To start independent work without retaining the parent's
snapshot, call `spawn` **inside** that scope. A future's destructor can run outside its scope. Keep any value needed
for cleanup in the future itself.

The [example](examples/context/src/main.rt) starts a child while the service builds its response. Run it with
`bazel run //examples/context`. The [tests](tests/context/src/main.rt) move a suspended future across threads, interleave tasks on the same worker and
cancel work before and after its first poll. [SPEC.md](SPEC.md#job-context) distinguishes the poll proof from the
runtime checks.

## What is proved

"Proved" means that the build fails without the proof. [SPEC.md](SPEC.md) says each property exactly, in words, and links to where the logic says it.

| Property | Status | Where | What it relies on |
| --- | --- | --- | --- |
| 1. No memory errors or data races | **Proved** | Everywhere, by Rattle | Rattle; two `unsafe` calls (C) |
| 2. At most one thread polls a task, and none after its end | **Proved** | `PollsAreApart`, `EndIsFinal`, and ownership of the future | – |
| 2. A joiner gets exactly its task's result, once | **Proved** | `IsResultOf` in `runtime/src/join.rt` | – |
| 3. No queue or thief loses, repeats or invents a task | **Proved** of each step | `core/src/shelf.rt`, and `Stolen` and `Held` have no `Drop` | – |
| 4. No poll begins after a cancel | **Proved** | `NoPollAfterCancel` | – |
| 4. A canceled task never waits: it is in the queue, about to be, or done | **Proved** | `CanceledNeverSleeps` | – |
| 4. A task ends once, by its last poll or its cancel | **Proved** | `EndIsFinal` | – |
| 4. What was forgotten stays gone from the reactor, whatever happens later | **Proved** | `ForgottenTimerStaysGone`, `ForgottenWaiterStaysGone`, `ClosedSocketStaysGone` | – |
| 4. Dropping a future forgets what it waited for | Tested, and plain from the code | The `Drop`s in `time.rt` and `net.rt`, `tests/stress` | Rattle's rule for `Drop` (D) |
| 5. A wake during or after a poll leads to another poll | **Proved** of the task | `NoWakeIsLost`, and `Woken` has no `Drop` | Promise 6 for the poll to happen |
| 5. An event between a try and a wait isn't lost | **Proved** | `NoEventIsLost`, `core/src/direction.rt` | That `epoll` reports it (A) |
| 5. A worker waits for events, or one is awake and will: again and again, for as long as the runtime goes on | **Proved** of every history of the real contracts of the seat, and such a history exists | `SomebodyWatches`, `EventsAreCollected`, `SomeRunExists`, and `Seat` has no `Drop` | Fair threads, and every poll returns (B). That calls under a lock are a history (D). One desk per runtime (D) |
| 5. The same even if a task never lets its worker go, as long as one worker isn't held up | **Proved** of every history of the real contracts of the desk and the sentry, and such a history exists | `EventsAreCollectedAnyway`, `SomeHeldUpRunExists` in `core/specs/Sentry.antt` | Fair threads, but of the polls only those of one worker return. That calls under a lock are a history (D) |
| 5. The sentry never rests while the seat lies on the desk, and calls a worker each time that it finds it there twice | **Proved** | `guarded` in `core/src/seat.rt`, and `Post`, `Resting` and `Round` have no `Drop` | – |
| 5. A job behind a long poll goes to a worker that sleeps within about 10 ms | Tested | `doze` in `runtime/src/executor.rt`, `tests/fairness` | – |
| 5. There is one seat: nobody has it while it is on the desk, and no two workers have it | **Proved** of every history of the real contracts | `OneSeat` | As above |
| 5. A worker that polls task after task asks for the seat after 61 polls | **Proved** of the count | `Busy::done` in `core/src/shelf.rt`, and `Due` has no `Drop` | – |
| 5. A worker with the seat looks at `epoll` and the timers before it gives the seat back, and forgets no events that it got | **Proved** | `Events` and `Looked` in `runtime/src/reactor.rt` have no `Drop` | That `wait_for_events` and `handle` do what they say, which is plain from their code, and tested |
| 5. The bell of a worker fits the place where it waits | **Proved** | `bell_for` in `core/specs/Shelves.antt` | That a byte ends `epoll_wait` (A) |
| 6. A poll that never has to wait is refused after 128 operations on sockets, timers and the results of tasks, and not before | **Proved** of every history of the real contract of the budget | `PollsAreBounded`, `NoneIsRefusedEarly` in `core/specs/Budgets.antt` | That a thread local keeps what its thread wrote (D) |
| 6. The refused task is woken, so it gets another turn | **Proved** | `Refused` has no `Drop` | – |
| 6. Every operation asks first | Plain from the code, tested | `net.rt`, `source.rt`, `time.rt`, `join.rt`, `any.rt`, `set.rt`, `tests/fairness` | – |
| 6. No worker sleeps while its queue has a task | **Proved** | `none_waits` in `core/src/shelf.rt`, and `Owed` has no `Drop` | – |
| 6. No worker sleeps without a last look, or ends early | **Proved** | `Turn`, `Tired`, `Ready` and `Asleep` have no `Drop` | – |
| 6. Every ready task is polled in the end, whoever steals or sleeps | **Proved** of every history of the queues' real contracts, and such a history exists | `EveryReadyTaskRuns`, `SomeRunExists` in `core/specs/Workers.antt` | Fair threads, and other polls return (B). That calls under locks are a history (D) |
| 7. The runtime's own steps never panic | **Proved** | All of `core`; queueing, waking and canceling in `runtime` | – |
| 7. No work under a lock waits, panics or runs your code | **Proved** | `core/src/lock.rt` | – |
| 7. So no deadlock among the runtime's locks | Follows from the line above, in words | `SPEC.md` | Fair threads (B) |
| 7. After a shutdown begins, no task is added | **Proved** | `CloseIsFinal` | – |
| 7. The workers are told to stop only after every list is closed and empty, and then each is | **Proved** of each step | `Finished`, `Emptied` and `Over` in `core/src/tasks.rt` have no `Drop` | – |
| 7. A worker stops once its queue is closed and stays empty | **Proved** of every history of the queues' real contracts, and such a history exists | `EveryWorkerStops`, `SomeRunExists` | As for `EveryReadyTaskRuns` |
| 7. A shutdown as a whole ends | Argued from the lines above, tested | `SPEC.md`, `tests/stress` | Running polls and drops return (B, D) |
| A channel's items come once and in order, and nobody waits while there is an item or room for one | **Proved** of each step | `core/src/line.rt`; `Owed` and `Givers` have no `Drop` | – |
| No blocking work waits while a thread of the pool has nothing to do, and there are never more threads than asked for | **Proved** of each step | `nobody_idles` and `few` in `core/src/staff.rt` | That who has a `Call` rings the bell, which is plain from the code |
| The result of `select`, `join`, a timeout, and `wait` in a thread comes from the futures' own rules | **Proved** | `kit/specs/Pairs.antt`, `kit/specs/Waits.antt`, `TimesOut` in `runtime/specs/Results.antt` | – |
| A sleep or a timeout is due at the time of the call and its duration, or at the end of time | **Proved** | `deadline` in `core/src/ticks.rt` | That Linux's clock goes on, and that the timer is set to it, which is plain from `time.rt` and tested |
| Bytes that pass through a `Pipe` come out once and in order, however often a step is dropped, and its count of them is right | **Proved** of every history of the real contracts of its count | `WhatWentOutCameIn` in `core/specs/Transits.antt`, `runtime/src/pipe.rt` | That Linux moves as many bytes as it says, and in order (F) |
| Nobody waits for a socket without having cleared its old news first | **Proved** | `Cleared` in `runtime/src/net.rt`, which only `clear` makes | That the code looks in between, which is plain from it |
| Permits, tokens, intervals, sets of tasks, broadcasts, `spawn_any` and the reader of lines each do what [SPEC.md](SPEC.md#what-each-part-of-the-kit-promises) says | **Proved** of each step | `core/src/{permits,flag,ticks,group,cast,reply,ahead}.rt` | That who has an `Owed` or a `Givers` calls the wakers in it, and that a few `Drop`s give back what they had, which is plain from the code, and tested |
| `epoll` and `splice` do what the runtime assumes | Tested against the kernel | `tests/kernel` | – |
| No memory leak: after each round of the stress test, as many blocks are live as after the first | Tested, by a counting allocator in the test | `tests/stress` | – |

**What is missing.** There is no theorem about running threads. Rattle's logic describes each call by what it does, and not by what several threads do forever. So the theorems about histories take the steps from the code's contracts, but two things are in words: that calls under one lock happen one after the other, and that a worker that can go on does. A worker that hangs would break the second, and no proof here would notice.

There are no axioms, no starred clauses and no skipped goals. The tests and the benchmark are built without proofs.

### Do the proofs say anything?

`tests/mutations.py` breaks the code in 150 ways, one at a time, such as losing a wake, sleeping on a job, or forgetting what was stolen. It checks that the compiler or a proof refuses each one.

## Building

It needs [Rattle](https://github.com/anthropics/rattle) at commit [3237c1496](https://github.com/anthropics/rattle/commit/3237c1496), with its compiler built at `build/rattle`, in `../ext/rattle/rattle`. For another place, add `--override_module=rattle=/path/to/rattle/rattle`.

```sh
bazel build //core:async_core //kit:async_kit //runtime:rattle_async //examples/echo //examples/context   # with every proof
bazel test //tests/...                                                      # the kernel, stress, job contexts, fairness, edges, signals, the kit, and small whole programs
tests/mutations.py                                                          # the broken versions
```

To use it from another Bazel module:

```starlark
bazel_dep(name = "rattle_async", version = "0.2.0")
git_override(module_name = "rattle_async", remote = "https://github.com/by77er/rattle-async.git", tag = "v0.2.0")  # or a newer release
```

and `@rattle_async//runtime:rattle_async` in a target's `deps`.

## The parts

The library is in three parts, and none of them copies the types of `std`:

| | What it has | What it needs |
| --- | --- | --- |
| `//core:async_core` | What the other two decide, and nearly all proofs | No system calls |
| `//kit:async_kit` | `select`, `join`, `channel`, `broadcast`, `watch`, `Semaphore`, `cancel::Token`, a `Reader` of lines, `Threads` for work that blocks, such as files and host names, and `wait`, for a thread that isn't a runtime's | Wakers and threads. It works with any executor |
| `//runtime:rattle_async` | Tasks and sets of them, timers, intervals, signals, TCP, `Handle::watch` for anything with a descriptor, and `Pipe`, for bytes that only pass through | Linux |

`Handle::watch` takes the library's own type, so a UDP or Unix socket needs nothing new here:

```rust
let mut socket = handle.watch(UdpSocket::bind(address)?)?;
let (count, from) = socket.read_with(|socket| socket.recv_from(&mut buffer)).await?;
```

It is one type, `Source<S>`. `TcpStream`, `TcpListener` and the stream of signals are names for it too, so a Unix socket reads and writes as TCP does. A `Source` can be split in two halves for two tasks. A file has no such type, since Linux can't say when it is ready. `Threads::wrap` does the same for it, with `with` in place of `read_with`:

```rust
let mut file = threads.wrap(File::open(path)?);
let size = file.with(|file| file.metadata()).await?;
```

One job at a time has it there. To share a file between tasks, no wrapper is needed: put it in an `Arc`, and use the library's calls that name a place, as in `threads.run(move || file.read_exact_at(&mut buffer, offset))`.

A proxy that only passes bytes on can leave them in Linux, with a [`Pipe`](runtime/src/pipe.rt):

```rust
let mut pipe = Pipe::new()?;
while from.read_to(&mut pipe).await? > 0 {
    while pipe.waits() > 0 {
        to.write_from(&mut pipe).await?;
    }
}
```

When much goes through, that takes a third to two fifths less processor time than a buffer of 16 KB. For small messages it gains nothing. [bench/RESULTS.md](bench/RESULTS.md#passing-bytes-on) has the numbers.

[tests/programs](tests/programs/src/whole.rt) has small versions of a chat server, a pool of connections, a pipeline, requests with time limits, jobs that repeat, a file sent through a proxy, and a wait for a process.

`handle.sleep(..)` and `handle.timeout(.., future)` both count from the call. `connect` and `accept` leave a socket as Linux makes it. So a program that sends small messages and waits for the answers turns off Linux's delay itself, with `stream.get().set_nodelay(true)`.

There is no hidden runtime and no hidden pool of threads: a program makes each one, and hands it on.

## Speed against Tokio

[bench](bench) does the same work on this runtime and, in [bench/tokio](bench/tokio/src/main.rs), on Tokio 1.54. [bench/compare.py](bench/compare.py) runs both in turn. [bench/explain.py](bench/explain.py) says where the time of each benchmark goes, in both: processor time in the program and in Linux, waits, allocations, system calls (counted by [bench/syscalls](bench/syscalls/src/main.rs)), and samples sorted into steps by [bench/steps.txt](bench/steps.txt). *single-queue* is the runtime before this one, with one queue for all workers, at the tag [`single-queue`](../../tree/single-queue).

These are medians from a PC with 20 logical processors, while other programs used at most 4 % of it. [bench/RESULTS.md](bench/RESULTS.md) has the spread, 1 and 2 threads, and a second run.

Four threads:

| | rattle-async | Tokio | single-queue |
| --- | --- | --- | --- |
| Start, run and join a task | 594 ns | 354 ns | 7,714 ns |
| One task wakes itself and is polled | 65 ns | 113 ns | 432 ns |
| The same, with 1,000 tasks | 23 ns | 13 ns | 203 ns |
| Message there and back, 1 pair of tasks | 257 ns | 400 ns | 8,353 ns |
| Message there and back, 64 pairs | 76 ns | 41 ns | 577 ns |
| Even work from one task, time over the ideal | +5 % | +5 % | +7 % |
| Uneven work from one task, time over the ideal | +9 % | +10 % | +15 % |
| TCP round trip, 1 client | 33.0 µs | 33.4 µs | 50.3 µs |
| TCP round trip, 32 clients, per trip | 4.3 µs | 4.0 µs | 4.4 µs |
| TCP round trip, 100 clients, per trip | 4.3 µs | 3.7 µs | 4.0 µs |

Twenty threads:

| | rattle-async | Tokio | single-queue |
| --- | --- | --- | --- |
| Start, run and join a task | 645 ns | 328 ns | 8,291 ns |
| One task wakes itself and is polled | 65 ns | 125 ns | 1,021 ns |
| The same, with 1,000 tasks | 13 ns | 8 ns | 285 ns |
| Message there and back, 1 pair of tasks | 251 ns | 352 ns | 8,355 ns |
| Message there and back, 64 pairs | 37 ns | 24 ns | 678 ns |
| Even work from one task, time over the ideal | +37 % | +42 % | +79 % |
| Uneven work from one task, time over the ideal | +70 % | +74 % | +1133 % |
| TCP round trip, 1 client | 31.9 µs | 31.1 µs | 47.8 µs |
| TCP round trip, 32 clients, per trip | 3.8 µs | 3.4 µs | 9.1 µs |
| TCP round trip, 100 clients, per trip | 3.3 µs | 2.8 µs | 9.0 µs |

- **Level with Tokio**: a single connection, and sharing out work.
- **Faster**: a task that wakes itself, and messages between two tasks, except on one thread.
- **Slower**: starting a task, by 1.7 to 2 times on four and twenty threads, and many tasks that wake each other at once, by 1.5 to 1.9 times. With many connections it is 7 to 18 % slower, and on four threads also a little slower than single-queue with 100 of them.

## What Tokio has and this doesn't

- **A slot for the task that was woken last**, which runs next. Messages between two tasks are faster with it.
- **`spawn_local`**, a runtime on the current thread, a paused clock for tests, and a list of what each task is doing.
- **Processes.** Rattle's library can't start one. The end of one that is there can be waited for.
- **`select!` with any number of branches.** Here it is a function of two, which can be nested.
- **Signals that a program subscribes to late.** Here it has to do that before it starts the runtime.
- **Other systems than Linux on x86-64.**

## Versioning

Releases follow [semantic versioning](https://semver.org): the version is in `MODULE.bazel`, and each release has a tag
`vX.Y.Z` and a GitHub release. While the version is 0.x, a minor release (0.1 → 0.2) may break what uses it, and a patch
release (0.1.0 → 0.1.1) only fixes. The public API is the public items of `@rattle_async//runtime:rattle_async`,
`@rattle_async//kit:async_kit` and `@rattle_async//core:async_core`, the contracts on those items, and the labels of those targets. A contract that asks
more of its caller, or promises less, is a breaking change. Examples, tests and tools may change in any release. So may
the benchmarks, and `SPEC.md`, which describes the runtime inside.

## Licence

Apache-2.0, like Rattle. See [LICENSE](LICENSE). Nothing here is copied from another runtime. The states of a task follow the same idea as those of Tokio and async-task, and the halves of a ghost number are from Rattle's own examples.
