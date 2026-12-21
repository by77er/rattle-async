//! The same work as `bench/src/main.rt`, with Tokio.

use std::env;
use std::future::Future;
use std::hint;
use std::io::{Read, Write};
use std::net::{Ipv4Addr, SocketAddr};
use std::pin::Pin;
use std::sync::atomic::{AtomicBool, Ordering};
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

/// Its argument is the number of threads.
fn main() {
    let threads = env::args().nth(1).and_then(|text| text.parse::<usize>().ok()).unwrap_or(4);
    let runtime = Builder::new_multi_thread().worker_threads(threads).enable_all().build().unwrap();
    let handle = runtime.handle().clone();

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
