# rattle-async

A small async runtime for [Rattle](https://github.com/anthropics/rattle), a language like Rust whose programs come with machine-checked proofs. It runs on Linux on x86-64: tasks on several threads, TCP sockets, timers, cancellation and timeouts.

It is built around its proofs, and it steals work: each worker has a queue of its own, and one that runs out takes half of another's. There is no lock-free code. What the proofs need and what is only for speed are kept apart, so a bad guess about whom to wake or where to steal can cost time, but can't lose or starve a task.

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

## What is proved

"Proved" means that the build fails without the proof. [SPEC.md](SPEC.md) says each property exactly, in words, and links to where the logic says it.

| Property | Status | Where | What it relies on |
| --- | --- | --- | --- |
| 1. No memory errors or data races | **Proved** | Everywhere, by Rattle | Rattle; one `unsafe` call (C) |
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
| 6. No worker sleeps while its queue has a task | **Proved** | `none_waits` in `core/src/shelf.rt`, and `Owed` has no `Drop` | – |
| 6. No worker sleeps without a last look, or ends early | **Proved** | `Turn`, `Tired` and `Asleep` have no `Drop` | – |
| 6. Every ready task is polled in the end, whoever steals or sleeps | **Proved** of every history of the queues' real contracts | `EveryReadyTaskRuns` | Fair threads, and other polls return (B). That calls under locks are a history (D) |
| 7. The runtime's own steps never panic | **Proved** | All of `core`; queueing, waking and canceling in `runtime` | – |
| 7. No work under a lock waits, panics or runs your code | **Proved** | `runtime/src/lock.rt` | – |
| 7. So no deadlock among the runtime's locks | Follows from the line above, in words | `SPEC.md` | Fair threads (B) |
| 7. After a shutdown begins, no task is added | **Proved** | `CloseIsFinal` | – |
| 7. The workers are stopped only after every list is closed and empty, and then they are | **Proved** | `Finished`, `Emptied` and `Over` in `core/src/tasks.rt` have no `Drop` | – |
| 7. A worker stops once its queue is closed and stays empty | **Proved** of every history of the queues' real contracts | `EveryWorkerStops` | As for `EveryReadyTaskRuns` |
| 7. A shutdown as a whole ends | Argued from the lines above, tested | `SPEC.md`, `tests/stress` | Running polls and drops return (B, D) |
| `epoll` does what the reactor assumes | Tested against the kernel | `tests/kernel` | – |

**What is missing.** There is no theorem about running threads. Rattle's logic describes each call by what it does, and not by what several threads do forever. So the theorems about histories take the steps from the code's contracts, but two things are in words: that calls under one lock happen one after the other, and that a worker that can go on does. A worker that hangs would break the second, and no proof here would notice.

There are no axioms, no starred clauses and no skipped goals.

### Do the proofs say anything?

`tests/mutations.py` breaks the code in 55 ways, one at a time, such as losing a wake, sleeping on a job, or forgetting what was stolen. The compiler or a proof refuses each one.

## Building

It needs [Rattle](https://github.com/anthropics/rattle) with its compiler built at `build/rattle`, in `../ext/rattle/rattle`. For another place, add `--override_module=rattle=/path/to/rattle/rattle`.

```sh
bazel build //core:async_core //runtime:rattle_async //examples/echo:echo   # with every proof
bazel test //tests/...                                                      # the kernel, and a stress test
tests/mutations.py                                                          # the broken versions
```

To use it from another Bazel module:

```starlark
bazel_dep(name = "rattle_async")
local_path_override(module_name = "rattle_async", path = "rattle-async")
```

and `@rattle_async//runtime:rattle_async` in a target's `deps`.

## Speed

Measured by `bench` with four threads, on a desktop with other work running. It is there to show that nothing is badly slow, and hasn't been tuned.

| | |
| --- | --- |
| One wake and poll | 0.45 µs |
| One task started, run and joined | 7.6 µs |
| One 64-byte round trip over local TCP, one client | 52 µs |
| The same, with 32 clients at once | 4.5 µs each, 220,000 a second |

## Licence

Apache-2.0, like Rattle. See [LICENSE](LICENSE). Nothing here is copied from another runtime. The states of a task follow the same idea as those of Tokio and async-task, and the halves of a ghost number are from Rattle's own examples.
