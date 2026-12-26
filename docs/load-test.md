---
type: Document
description: Results of the load test of the interviews, the faults it found and what it does not cover.
status: done
---

# Load test (migration step 4.4)

| Item | Value |
|---|---|
| Date | 2026-12-24 |
| Commit | `ac46c1d` |
| Machine | Intel i7-7700, 8 logical CPUs, 7.7 GiB of memory for Docker 29.8.2 on Windows 11 (WSL2) |
| Model | A fake LLM with assumed delays: evaluation 2 s (p95 4.5 s), first text 0.7 s (p95 1.8 s) |

**Result: all thresholds of step 4.4 are met.** PostgreSQL stays the only storage of the interview journal.

## Results

| Check | Threshold | 20 sessions of 30 min | 50 sessions of 5 min |
|---|---|---|---|
| Completed sessions | all | 20 of 20 | 50 of 50 |
| Lost or repeated events | 0 | 0 | 0 |
| Application errors | 0 | 0 | 0 |
| Event write, p95 | 50 ms | 13.1 ms | 19.0 ms |
| Service overhead before the first reply chunk, p95 | 300 ms | 118.6 ms | 185.5 ms |
| Service overhead, p50 / max | none | 70 ms / 3.8 s | 71 ms / 3.9 s |
| Memory of `interview-service` | no steady growth | 220 → 222 MiB | not evaluated, the run is too short |
| Connections of `interview_app` | no steady growth | 4 → 14, the limit is 15 | not evaluated, the run is too short |

One session in ten lost its connection twice, and every one of them continued.

## Earlier runs that failed

| Commit | Run | Overhead p95 | Cause |
|---|---|---|---|
| `0f7d891` | 20 sessions | 313 ms | The model SDK held back every text for 0.1 s, also the first words. Fixed in `242e22c` |
| `e4b5eb6` | 50 sessions | 618 ms | The pool closed its overflow connections after every use. Each new login stopped the event loop for about 20 ms. Fixed in `ac46c1d` |

No threshold, durability setting or safety check was changed.

## Single replies of 1–4 seconds

A few replies in every run wait up to 4 s. The SSD of the test machine stops for this time: a probe outside Docker, which writes 8 kB and flushes it every 100 ms, stalled at the same moments. The delays disappear when the database is in memory. PostgreSQL checkpoints and the statement log are not the cause, the runs without them had the same stalls. The slowest replies on a server will therefore depend on its disk.

## Not covered

- A real AI provider: its delays, limits and TLS connections.
- Interviews with a CV.
- Reports and the creation of sessions through Platform Core. The test measures both since 2026-12-26, but no full run was made after that. The results above are from the older version of the test.
- Platform Core under load. Its connection pool got the same correction later and was not measured.
- Separate machines. The clients, the services and the fake LLM shared one.

## Repeat

```bash
bash scripts/run_load.sh --preset full
bash scripts/run_load.sh --preset headroom
bash scripts/run_load.sh --preset acceptance   # 20 sessions of 5 minutes, too short to judge growth
```

The report explains how every value is measured. It is saved in `tests/load/results/`, which Git ignores.
