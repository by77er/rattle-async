# Measurements

21 December 2026, 12:15 to 12:21, on a PC with 20 logical processors, under WSL 2 on Windows 11. All other work had been stopped for this. Commit 042af72, Tokio 1.54, and the old runtime, single-queue, at 71ea209 (tag `single-queue`), which has one queue and a thread for the reactor.

Each cell is the median of the rounds, with the fastest and the slowest. The three programs take turns. The clients of the TCP tests are threads of the same program, so they need processors too. "Over the ideal" is against the time that the work would take if the threads shared it perfectly.

## 4 threads

11 rounds. Other programs used 0 to 4 % of the processor.

| | rattle-async | Tokio | single-queue |
| --- | --- | --- | --- |
| Start, run and join a task | 594 ns (560 ns to 621 ns) | 354 ns (345 ns to 383 ns) | 7,714 ns (7,308 ns to 8,162 ns) |
| One task wakes itself and is polled | 65 ns (63 ns to 68 ns) | 113 ns (112 ns to 116 ns) | 432 ns (411 ns to 445 ns) |
| The same, with 1,000 tasks | 23 ns (22 ns to 27 ns) | 13 ns (12 ns to 16 ns) | 203 ns (200 ns to 214 ns) |
| Message there and back, 1 pair of tasks | 257 ns (249 ns to 262 ns) | 400 ns (349 ns to 419 ns) | 8,353 ns (7,746 ns to 8,717 ns) |
| Message there and back, 64 pairs | 76 ns (73 ns to 84 ns) | 41 ns (40 ns to 50 ns) | 577 ns (555 ns to 599 ns) |
| Even work from one task, time over the ideal | +5 % (+3 % to +6 %) | +5 % (+3 % to +7 %) | +7 % (+5 % to +8 %) |
| Uneven work from one task, time over the ideal | +9 % (+7 % to +18 %) | +10 % (+8 % to +13 %) | +15 % (+14 % to +17 %) |
| TCP round trip, 1 client | 33.0 µs (31.6 µs to 36.5 µs) | 33.4 µs (31.2 µs to 36.2 µs) | 50.3 µs (48.1 µs to 63.5 µs) |
| TCP round trip, 32 clients, per trip | 4.3 µs (4.1 µs to 4.5 µs) | 4.0 µs (3.8 µs to 4.5 µs) | 4.4 µs (4.1 µs to 5.1 µs) |
| TCP round trip, 100 clients, per trip | 4.3 µs (4.2 µs to 5.6 µs) | 3.7 µs (3.6 µs to 3.9 µs) | 4.0 µs (4.0 µs to 4.4 µs) |

## 1 thread

7 rounds. Other programs used 0 to 2 % of the processor.

| | rattle-async | Tokio | single-queue |
| --- | --- | --- | --- |
| Start, run and join a task | 471 ns (462 ns to 486 ns) | 284 ns (278 ns to 299 ns) | 536 ns (496 ns to 560 ns) |
| One task wakes itself and is polled | 71 ns (67 ns to 74 ns) | 46 ns (46 ns to 48 ns) | 180 ns (175 ns to 191 ns) |
| The same, with 1,000 tasks | 69 ns (66 ns to 71 ns) | 47 ns (47 ns to 50 ns) | 177 ns (173 ns to 187 ns) |
| Message there and back, 1 pair of tasks | 260 ns (248 ns to 287 ns) | 158 ns (156 ns to 168 ns) | 484 ns (472 ns to 537 ns) |
| Message there and back, 64 pairs | 265 ns (253 ns to 282 ns) | 162 ns (156 ns to 167 ns) | 479 ns (469 ns to 517 ns) |
| Even work from one task, time over the ideal | +6 % (+4 % to +7 %) | +6 % (+2 % to +10 %) | +7 % (+5 % to +8 %) |
| Uneven work from one task, time over the ideal | +6 % (+4 % to +7 %) | +3 % (+3 % to +6 %) | +7 % (+6 % to +10 %) |
| TCP round trip, 1 client | 32.5 µs (29.8 µs to 37.3 µs) | 33.2 µs (29.4 µs to 35.9 µs) | 48.4 µs (44.2 µs to 53.4 µs) |
| TCP round trip, 32 clients, per trip | 12.1 µs (11.8 µs to 12.4 µs) | 11.5 µs (11.2 µs to 11.9 µs) | 12.1 µs (11.9 µs to 12.3 µs) |
| TCP round trip, 100 clients, per trip | 12.3 µs (12.0 µs to 13.7 µs) | 11.8 µs (11.3 µs to 12.9 µs) | 12.4 µs (12.2 µs to 13.1 µs) |

## 2 threads

7 rounds. Other programs used 0 to 2 % of the processor.

| | rattle-async | Tokio | single-queue |
| --- | --- | --- | --- |
| Start, run and join a task | 419 ns (403 ns to 441 ns) | 453 ns (443 ns to 461 ns) | 506 ns (497 ns to 531 ns) |
| One task wakes itself and is polled | 63 ns (61 ns to 63 ns) | 96 ns (90 ns to 103 ns) | 250 ns (242 ns to 279 ns) |
| The same, with 1,000 tasks | 36 ns (36 ns to 38 ns) | 24 ns (23 ns to 26 ns) | 190 ns (187 ns to 192 ns) |
| Message there and back, 1 pair of tasks | 245 ns (239 ns to 258 ns) | 428 ns (401 ns to 441 ns) | 1,127 ns (1,025 ns to 1,175 ns) |
| Message there and back, 64 pairs | 132 ns (129 ns to 142 ns) | 78 ns (77 ns to 81 ns) | 529 ns (521 ns to 558 ns) |
| Even work from one task, time over the ideal | +4 % (+2 % to +5 %) | +3 % (+2 % to +5 %) | +5 % (+4 % to +19 %) |
| Uneven work from one task, time over the ideal | +6 % (+5 % to +8 %) | +5 % (+4 % to +7 %) | +7 % (+7 % to +12 %) |
| TCP round trip, 1 client | 29.8 µs (28.2 µs to 33.1 µs) | 31.9 µs (27.9 µs to 34.1 µs) | 44.8 µs (42.4 µs to 53.0 µs) |
| TCP round trip, 32 clients, per trip | 6.4 µs (6.2 µs to 6.8 µs) | 6.2 µs (6.0 µs to 6.6 µs) | 6.6 µs (6.4 µs to 6.8 µs) |
| TCP round trip, 100 clients, per trip | 6.5 µs (6.3 µs to 7.0 µs) | 6.1 µs (5.8 µs to 7.0 µs) | 6.7 µs (6.5 µs to 6.9 µs) |

## 20 threads

7 rounds. Other programs used 0 to 2 % of the processor.

| | rattle-async | Tokio | single-queue |
| --- | --- | --- | --- |
| Start, run and join a task | 645 ns (600 ns to 732 ns) | 328 ns (318 ns to 340 ns) | 8,291 ns (8,256 ns to 8,629 ns) |
| One task wakes itself and is polled | 65 ns (62 ns to 68 ns) | 125 ns (117 ns to 129 ns) | 1,021 ns (950 ns to 1,063 ns) |
| The same, with 1,000 tasks | 13 ns (10 ns to 18 ns) | 8 ns (5 ns to 15 ns) | 285 ns (276 ns to 293 ns) |
| Message there and back, 1 pair of tasks | 251 ns (247 ns to 258 ns) | 352 ns (330 ns to 363 ns) | 8,355 ns (8,289 ns to 8,898 ns) |
| Message there and back, 64 pairs | 37 ns (34 ns to 41 ns) | 24 ns (18 ns to 40 ns) | 678 ns (645 ns to 682 ns) |
| Even work from one task, time over the ideal | +37 % (+21 % to +48 %) | +42 % (+26 % to +74 %) | +79 % (+56 % to +138 %) |
| Uneven work from one task, time over the ideal | +70 % (+56 % to +124 %) | +74 % (+53 % to +139 %) | +1133 % (+1111 % to +1196 %) |
| TCP round trip, 1 client | 31.9 µs (29.6 µs to 35.3 µs) | 31.1 µs (29.3 µs to 33.0 µs) | 47.8 µs (46.5 µs to 50.4 µs) |
| TCP round trip, 32 clients, per trip | 3.8 µs (3.6 µs to 4.1 µs) | 3.4 µs (3.4 µs to 3.7 µs) | 9.1 µs (9.0 µs to 9.7 µs) |
| TCP round trip, 100 clients, per trip | 3.3 µs (3.1 µs to 3.6 µs) | 2.8 µs (2.5 µs to 2.8 µs) | 9.0 µs (8.4 µs to 9.3 µs) |

## 4 threads once more

11 rounds. Other programs used 0 to 3 % of the processor.

| | rattle-async | Tokio | single-queue |
| --- | --- | --- | --- |
| Start, run and join a task | 556 ns (523 ns to 596 ns) | 345 ns (340 ns to 394 ns) | 7,236 ns (6,679 ns to 7,737 ns) |
| One task wakes itself and is polled | 63 ns (61 ns to 65 ns) | 110 ns (105 ns to 116 ns) | 422 ns (405 ns to 444 ns) |
| The same, with 1,000 tasks | 22 ns (21 ns to 26 ns) | 13 ns (12 ns to 15 ns) | 198 ns (196 ns to 209 ns) |
| Message there and back, 1 pair of tasks | 245 ns (238 ns to 256 ns) | 394 ns (351 ns to 407 ns) | 7,812 ns (7,080 ns to 8,164 ns) |
| Message there and back, 64 pairs | 73 ns (70 ns to 74 ns) | 41 ns (39 ns to 51 ns) | 559 ns (543 ns to 596 ns) |
| Even work from one task, time over the ideal | +4 % (+4 % to +4 %) | +4 % (+3 % to +6 %) | +5 % (+4 % to +7 %) |
| Uneven work from one task, time over the ideal | +8 % (+7 % to +22 %) | +9 % (+8 % to +11 %) | +14 % (+13 % to +15 %) |
| TCP round trip, 1 client | 29.3 µs (27.6 µs to 31.6 µs) | 29.5 µs (27.8 µs to 31.9 µs) | 45.2 µs (43.0 µs to 48.9 µs) |
| TCP round trip, 32 clients, per trip | 4.0 µs (3.9 µs to 4.4 µs) | 3.7 µs (3.6 µs to 4.0 µs) | 4.6 µs (4.1 µs to 4.8 µs) |
| TCP round trip, 100 clients, per trip | 4.0 µs (3.9 µs to 4.2 µs) | 3.5 µs (3.4 µs to 3.5 µs) | 3.9 µs (3.8 µs to 4.0 µs) |

## Passing bytes on

[relay/relay.py](relay/relay.py) sends as much as it can through a relay that has one processor, on another machine than the tables above: 4 processors, Linux 6.18. Each number is a median of 5 rounds of 2 s, with the least and the most.

| | Connections | MB per second | Processor time in ms for each GB |
| --- | --- | --- | --- |
| a buffer of 16 KB | 1 | 2,049 (1,830 to 2,131) | 429 (401 to 481) |
| a buffer of 64 KB | 1 | 1,705 (1,550 to 1,889) | 540 (490 to 594) |
| a pipe | 1 | 2,246 (1,999 to 2,333) | 291 (277 to 305) |
| a buffer of 16 KB | 16 | 2,078 (1,930 to 2,208) | 498 (473 to 552) |
| a buffer of 64 KB | 16 | 2,474 (2,295 to 2,645) | 474 (465 to 497) |
| a pipe | 16 | 3,684 (3,371 to 3,955) | 285 (253 to 304) |

A pipe of 256 KB in place of Linux's 64 KB made no difference beyond the noise, and Linux lets a user have fewer of those.

*Not done: skipping the read that finds a socket empty.* Under steady small messages, half of all reads only learn that there is nothing more. A read that gave less than was asked for could count as proof of that, as in Tokio. In a trial that saved the calls, but neither time nor processor time beyond the noise. And it isn't proof for every descriptor: a read can stop short at urgent data in TCP, at a descriptor that came through a Unix socket, or because a type's own `Read` does. Then an event would be lost, and promise 5 of SPEC.md with it.
