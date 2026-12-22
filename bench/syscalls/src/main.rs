//! Counts the system calls of a program and all of its threads, by name, the way `strace -c -f` does.
//!
//! Usage: `syscalls PROGRAM ARGUMENTS...`. The program's own output goes through; the counts go to standard error,
//! most first. It runs the program under ptrace, which makes each call several times slower. So the counts of calls
//! that wait or wake, such as `futex` and `epoll_wait`, depend on timing and are rough. The others are what they are.

use std::collections::HashMap;
use std::env;
use std::ffi::CString;
use std::process;

/// The names of the calls that the runtimes and the benchmark make, on x86-64.
fn name(number: u64) -> String {
    let known = match number {
        0 => "read", 1 => "write", 3 => "close", 7 => "poll", 9 => "mmap", 10 => "mprotect", 11 => "munmap",
        12 => "brk", 13 => "rt_sigaction", 14 => "rt_sigprocmask", 16 => "ioctl", 17 => "pread64", 20 => "writev",
        24 => "sched_yield", 25 => "mremap", 28 => "madvise", 39 => "getpid", 41 => "socket", 42 => "connect",
        43 => "accept", 44 => "sendto", 45 => "recvfrom", 46 => "sendmsg", 47 => "recvmsg", 49 => "bind",
        50 => "listen", 51 => "getsockname", 53 => "socketpair", 54 => "setsockopt", 55 => "getsockopt", 56 => "clone",
        60 => "exit", 72 => "fcntl", 98 => "getrusage", 186 => "gettid", 200 => "tkill", 202 => "futex",
        204 => "sched_getaffinity", 218 => "set_tid_address", 228 => "clock_gettime", 230 => "clock_nanosleep",
        231 => "exit_group", 232 => "epoll_wait", 233 => "epoll_ctl", 234 => "tgkill", 257 => "openat",
        273 => "set_robust_list", 281 => "epoll_pwait", 284 => "eventfd", 288 => "accept4", 290 => "eventfd2",
        291 => "epoll_create1", 302 => "prlimit64", 318 => "getrandom", 334 => "rseq", 435 => "clone3",
        441 => "epoll_pwait2",
        _ => "",
    };
    if known.is_empty() { format!("#{number}") } else { known.to_string() }
}

fn main() {
    let arguments: Vec<CString> = env::args().skip(1).map(|it| CString::new(it).unwrap()).collect();
    if arguments.is_empty() {
        eprintln!("usage: syscalls PROGRAM ARGUMENTS...");
        process::exit(2);
    }
    let child = unsafe { libc::fork() };
    if child == 0 {
        let mut pointers: Vec<*const libc::c_char> = arguments.iter().map(|it| it.as_ptr()).collect();
        pointers.push(std::ptr::null());
        unsafe {
            libc::ptrace(libc::PTRACE_TRACEME, 0, 0, 0);
            libc::raise(libc::SIGSTOP);
            libc::execvp(pointers[0], pointers.as_ptr());
            libc::_exit(127);
        }
    }
    let mut status = 0;
    unsafe { libc::waitpid(child, &mut status, 0) };
    let options = libc::PTRACE_O_TRACESYSGOOD | libc::PTRACE_O_TRACECLONE | libc::PTRACE_O_TRACEFORK
        | libc::PTRACE_O_TRACEVFORK | libc::PTRACE_O_EXITKILL;
    unsafe {
        libc::ptrace(libc::PTRACE_SETOPTIONS, child, 0, options);
        libc::ptrace(libc::PTRACE_SYSCALL, child, 0, 0);
    }
    // A thread is in a call between the stop at its entry and the one at its exit.
    let mut inside: HashMap<i32, bool> = HashMap::new();
    let mut counts: HashMap<u64, u64> = HashMap::new();
    let mut code = 0;
    loop {
        let thread = unsafe { libc::waitpid(-1, &mut status, libc::__WALL) };
        if thread < 0 {
            break;
        }
        if libc::WIFEXITED(status) || libc::WIFSIGNALED(status) {
            if thread == child {
                code = if libc::WIFEXITED(status) { libc::WEXITSTATUS(status) } else { 128 + libc::WTERMSIG(status) };
            }
            inside.remove(&thread);
            continue;
        }
        let mut signal = 0;
        if libc::WIFSTOPPED(status) {
            let stop = libc::WSTOPSIG(status);
            if stop == libc::SIGTRAP | 0x80 {
                let entering = !inside.get(&thread).copied().unwrap_or(false);
                inside.insert(thread, entering);
                if entering {
                    let mut registers: libc::user_regs_struct = unsafe { std::mem::zeroed() };
                    unsafe { libc::ptrace(libc::PTRACE_GETREGS, thread, 0, &mut registers) };
                    *counts.entry(registers.orig_rax).or_insert(0) += 1;
                }
            } else if stop == libc::SIGTRAP || (status >> 16) != 0 || stop == libc::SIGSTOP {
                // An event, such as a new thread, or a new thread's first stop.
            } else {
                signal = stop;
            }
        }
        unsafe { libc::ptrace(libc::PTRACE_SYSCALL, thread, 0, signal) };
    }
    let mut sorted: Vec<(u64, u64)> = counts.into_iter().collect();
    sorted.sort_by(|a, b| b.1.cmp(&a.1));
    for (number, count) in sorted {
        eprintln!("{count}\t{}", name(number));
    }
    process::exit(code);
}
