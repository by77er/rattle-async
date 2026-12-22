//! The same work as `bench/src/main.rt`, with Tokio.

use std::env;
use std::future::Future;
use std::hint;
use std::io::{Read, Write};
use std::net::{Ipv4Addr, SocketAddr};
use std::pin::Pin;
use std::alloc::{GlobalAlloc, Layout, System};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::task::{Context, Poll, Waker};
use std::thread;
use std::time::Instant;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tokio::runtime::{Builder, Handle};

/// Is pending this many times, and wakes its task at once.
struct Yield(u32);

impl Future for Yield {
    type Output = ();

    fn poll(mut self: Pin<&mut Self>, context: &mut Context<'_>) -> Poll<()> {
        if self.0 == 0 {
            return Poll::Ready(());
        }
        self.0 -= 1;
        context.waker().wake_by_ref();
        Poll::Pending
    }
}

/// One message at a time, from one task to another.
struct Mail {
    is_full: AtomicBool,
    reader: Mutex<Option<Waker>>,
}

impl Mail {
    fn new() -> Arc<Mail> {
        Arc::new(Mail { is_full: AtomicBool::new(false), reader: Mutex::new(None) })
    }

    fn send(&self) {
        self.is_full.store(true, Ordering::SeqCst);
        let waker = self.reader.lock().unwrap().take();
        if let Some(waker) = waker {
            waker.wake();
        }
    }
}

struct Receive(Arc<Mail>);

impl Future for Receive {
    type Output = ();

    fn poll(mut self: Pin<&mut Self>, context: &mut Context<'_>) -> Poll<()> {
        if self.0.is_full.swap(false, Ordering::SeqCst) {
            return Poll::Ready(());
        }
        *self.0.reader.lock().unwrap() = Some(context.waker().clone());
        if self.0.is_full.swap(false, Ordering::SeqCst) { Poll::Ready(()) } else { Poll::Pending }
    }
}

/// Counts allocations while `on`, and passes each call on to the system's allocator, as the program would use alone.
struct Counting {
    on: AtomicBool,
    blocks: AtomicU64,
    bytes: AtomicU64,
}

#[global_allocator]
static COUNTING: Counting = Counting { on: AtomicBool::new(false), blocks: AtomicU64::new(0), bytes: AtomicU64::new(0) };

impl Counting {
    fn add(&self, size: usize) {
        if self.on.load(Ordering::Relaxed) {
            self.blocks.fetch_add(1, Ordering::Relaxed);
            self.bytes.fetch_add(size as u64, Ordering::Relaxed);
        }
    }
}

unsafe impl GlobalAlloc for Counting {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        self.add(layout.size());
        unsafe { System.alloc(layout) }
    }

    unsafe fn dealloc(&self, p: *mut u8, layout: Layout) {
        unsafe { System.dealloc(p, layout) }
    }

    unsafe fn alloc_zeroed(&self, layout: Layout) -> *mut u8 {
        self.add(layout.size());
        unsafe { System.alloc_zeroed(layout) }
    }

    unsafe fn realloc(&self, p: *mut u8, layout: Layout, new_size: usize) -> *mut u8 {
        self.add(new_size);
        unsafe { System.realloc(p, layout, new_size) }
    }
}

/// Time on the processor, in user and kernel mode, in ns, and switches by choice and by force, for all threads.
fn usage() -> [u64; 4] {
    let mut it: libc::rusage = unsafe { std::mem::zeroed() };
    unsafe { libc::getrusage(libc::RUSAGE_SELF, &mut it) };
    let ns = |time: libc::timeval| time.tv_sec as u64 * 1_000_000_000 + time.tv_usec as u64 * 1000;
    [ns(it.ru_utime), ns(it.ru_stime), it.ru_nvcsw as u64, it.ru_nivcsw as u64]
}

/// The same as in `bench/src/main.rt`.
fn only(runtime: &tokio::runtime::Runtime, handle: &Handle, name: &str, scale: u32) {
    let place = if name.starts_with("tcp") {
        let listener = runtime.block_on(TcpListener::bind((Ipv4Addr::LOCALHOST, 0))).unwrap();
        let place = listener.local_addr().unwrap();
        let server = handle.clone();
        handle.spawn(async move {
            while let Ok((stream, _)) = listener.accept().await {
                let _task = server.spawn(echo(stream));
            }
        });
        Some(place)
    } else {
        None
    };
    let before = usage();
    COUNTING.blocks.store(0, Ordering::Relaxed);
    COUNTING.bytes.store(0, Ordering::Relaxed);
    COUNTING.on.store(true, Ordering::Relaxed);
    let start = Instant::now();
    let operations: u64 = match name {
        "spawn" => {
            let _ = runtime.block_on(handle.spawn(spawn_all(handle.clone(), 200_000 * scale, 0)));
            200_000 * scale as u64
        }
        "yield_one" => {
            let _ = runtime.block_on(handle.spawn(Yield(1_000_000 * scale)));
            1_000_000 * scale as u64
        }
        "yield_many" => {
            let _ = runtime.block_on(handle.spawn(spawn_all(handle.clone(), 1_000, 1_000 * scale)));
            1_000_000 * scale as u64
        }
        "ping_one" => {
            let _ = runtime.block_on(handle.spawn(ping_pong(handle.clone(), 1, 100_000 * scale)));
            100_000 * scale as u64
        }
        "ping_many" => {
            let _ = runtime.block_on(handle.spawn(ping_pong(handle.clone(), 64, 5_000 * scale)));
            320_000 * scale as u64
        }
        _ => {
            let clients: u32 = match name { "tcp_1" => 1, "tcp_32" => 32, _ => 100 };
            let count = if clients == 1 { 10_000 * scale } else { 64_000 * scale / clients };
            let place = place.unwrap();
            let threads: Vec<_> = (0..clients).map(|_| thread::spawn(move || round_trips(place, count))).collect();
            for thread in threads {
                thread.join().unwrap();
            }
            (count * clients) as u64
        }
    };
    let wall = start.elapsed().as_nanos() as u64;
    COUNTING.on.store(false, Ordering::Relaxed);
    let after = usage();
    println!("{name}\t{operations}\t{wall}\t{}\t{}\t{}\t{}\t{}\t{}", after[0] - before[0], after[1] - before[1],
        after[2] - before[2], after[3] - before[3], COUNTING.blocks.load(Ordering::Relaxed), COUNTING.bytes.load(Ordering::Relaxed));
}

/// Keeps the thread busy.
fn compute(nanos: u64) {
    let start = Instant::now();
    while (start.elapsed().as_nanos() as u64) < nanos {
        hint::spin_loop();
    }
}

async fn work(nanos: u64, rounds: u32) {
    for _ in 0..rounds {
        compute(nanos);
        Yield(1).await;
    }
}

async fn spawn_all(handle: Handle, count: u32, yields: u32) {
    let mut handles = Vec::new();
    for _ in 0..count {
        handles.push(handle.spawn(Yield(yields)));
    }
    while let Some(handle) = handles.pop() {
        let _ = handle.await;
    }
}

async fn ping(mine: Arc<Mail>, theirs: Arc<Mail>, rounds: u32, starts: bool) {
    for _ in 0..rounds {
        if starts {
            theirs.send();
            Receive(mine.clone()).await;
        } else {
            Receive(mine.clone()).await;
            theirs.send();
        }
    }
}

async fn ping_pong(handle: Handle, pairs: u32, rounds: u32) {
    let mut handles = Vec::new();
    for _ in 0..pairs {
        let (one, other) = (Mail::new(), Mail::new());
        handles.push(handle.spawn(ping(one.clone(), other.clone(), rounds, false)));
        handles.push(handle.spawn(ping(other, one, rounds, true)));
    }
    while let Some(handle) = handles.pop() {
        let _ = handle.await;
    }
}

/// One task starts all of the work, so only stealing spreads it. One in a hundred takes 200 times as long.
const LONG: u64 = 1_000_000;
const SHORT: u64 = 5_000;
const UNEVEN: u32 = 5_000;

async fn uneven(handle: Handle) {
    let mut handles = Vec::new();
    for index in 0..UNEVEN {
        handles.push(handle.spawn(work(if index % 100 == 7 { LONG } else { SHORT }, 1)));
    }
    while let Some(handle) = handles.pop() {
        let _ = handle.await;
    }
}

async fn even(handle: Handle) {
    let mut handles = Vec::new();
    for _ in 0..64 {
        handles.push(handle.spawn(work(10_000, 100)));
    }
    while let Some(handle) = handles.pop() {
        let _ = handle.await;
    }
}

async fn echo(mut stream: TcpStream) {
    let mut buffer = vec![0; 4096];
    loop {
        let Ok(count) = stream.read(&mut buffer).await else {
            return;
        };
        if count == 0 || stream.write_all(&buffer[..count]).await.is_err() {
            return;
        }
    }
}

fn round_trips(address: SocketAddr, count: u32) {
    let Ok(mut stream) = std::net::TcpStream::connect(address) else {
        println!("FAILED to connect");
        return;
    };
    let _ = stream.set_nodelay(true);
    let mut buffer = [0u8; 64];
    for _ in 0..count {
        if stream.write_all(&[5; 64]).is_err() || stream.read_exact(&mut buffer).is_err() {
            println!("FAILED a round trip");
            return;
        }
    }
}

fn report(what: &str, count: u64, start: Instant) {
    println!("{what}\t{}", start.elapsed().as_nanos() as u64 / count);
}

/// Its arguments are the number of threads, and for one benchmark alone, its name and a scale.
fn main() {
    let threads = env::args().nth(1).and_then(|text| text.parse::<usize>().ok()).unwrap_or(4);
    let runtime = Builder::new_multi_thread().worker_threads(threads).enable_all().build().unwrap();
    let handle = runtime.handle().clone();
    // With a benchmark's name and a scale, it runs only that one.
    if let Some(name) = env::args().nth(2) {
        let scale = env::args().nth(3).and_then(|text| text.parse::<u32>().ok()).unwrap_or(1);
        only(&runtime, &handle, &name, scale);
        return;
    }

    let start = Instant::now();
    let _ = runtime.block_on(handle.spawn(spawn_all(handle.clone(), 200_000, 0)));
    report("spawn", 200_000, start);

    let start = Instant::now();
    let _ = runtime.block_on(handle.spawn(Yield(1_000_000)));
    report("yield_one", 1_000_000, start);

    let start = Instant::now();
    let _ = runtime.block_on(handle.spawn(spawn_all(handle.clone(), 1_000, 1_000)));
    report("yield_many", 1_000_000, start);

    let start = Instant::now();
    let _ = runtime.block_on(handle.spawn(ping_pong(handle.clone(), 1, 100_000)));
    report("ping_one", 100_000, start);

    let start = Instant::now();
    let _ = runtime.block_on(handle.spawn(ping_pong(handle.clone(), 64, 5_000)));
    report("ping_many", 320_000, start);

    // Against the time that this many threads would need if they shared the work evenly: 100 is the best.
    let start = Instant::now();
    let _ = runtime.block_on(handle.spawn(uneven(handle.clone())));
    let ideal = (LONG * (UNEVEN as u64 / 100) + SHORT * (UNEVEN as u64 * 99 / 100)) / threads as u64;
    report("uneven", ideal / 100, start);

    let start = Instant::now();
    let _ = runtime.block_on(handle.spawn(even(handle.clone())));
    report("even", 64 * 10_000 * 100 / threads as u64 / 100, start);

    let listener = runtime.block_on(TcpListener::bind((Ipv4Addr::LOCALHOST, 0))).unwrap();
    let place = listener.local_addr().unwrap();
    let server = handle.clone();
    let _server = handle.spawn(async move {
        while let Ok((stream, _)) = listener.accept().await {
            let _task = server.spawn(echo(stream));
        }
    });

    for clients in [1u32, 32, 100] {
        let count = if clients == 1 { 10_000 } else { 64_000 / clients };
        let start = Instant::now();
        let mut threads = Vec::new();
        for _ in 0..clients {
            threads.push(thread::spawn(move || round_trips(place, count)));
        }
        for thread in threads {
            thread.join().unwrap();
        }
        report(&format!("tcp_{clients}"), (count * clients) as u64, start);
    }
}
