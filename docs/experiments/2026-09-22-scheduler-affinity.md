# 2026-09-22 - CPU scheduler/affinity probe and the even-CPU llama cpuset test

Question: is P/E-core scheduler churn hurting llama.cpp decode on the i5-14400,
and would `sched_ext`/`scx` help?

## Topology

- 6 P-cores with HT = logical cpus 0-11 (siblings 0-1, 2-3, 4-5, 6-7, 8-9, 10-11)
- 4 E-cores, no HT = cpus 12-15
- `podbrief-llm-1` was pinned `cpuset: "0-11"`, `-t 10 -tb 12` -> 10-12 worker
  threads sharing 6 physical cores, ~2 per core
- `podbrief-embed-1` pinned to 12-15; everything else unpinned
- intel_pstate powersave / EPP balance_performance, `no_turbo=0`; P-cores hold
  3.5 GHz under all-core load (the all-core ceiling; EPP cannot raise it)

## Measured (baseline, config: cpuset 0-11, -t 10 -tb 12)

Idle probe (20s, no request): 0 involuntary context switches - no background
scheduler pathology.

Active decode during an enrichment tick scoring 295 stories (60s probe):
- ~3,970 context switches/sec total, ~2,400 involuntary/sec, ~388 migrations/sec
  across 12 worker threads. Migrations are all P<->P (cpuset forbids E-cores).
- Foreign tasks on the P-cores: frigate (~1.7 cores), health-worker +
  health-db postgres (~1.2 cores), podbrief python during fetch/TTS.
- Dose-response within the same tick:
  - foreign load 11% of P-core busy -> decode ~10.3 tok/s
  - foreign load 28% of P-core busy -> decode ~8.8 tok/s
- Prompt prefill ~40 tok/s on a 5,979-token scoring batch.
- Mechanism: every foreign task preempts a worker; ggml's per-op barrier then
  stalls all threads behind the preempted one (convoy). Contention cost is
  ~10-15% of decode throughput at typical foreign load, more during spikes.

## scx assessment

`CONFIG_SCHED_CLASS_EXT=y` on kernel 6.17 but disabled. scx_lavd/scx_bpfland
could shave migration overhead a few %, but cannot add cores: 6 physical
P-cores, llama wants all of them, foreign load needs ~1.3. Not worth a
kernel-level component before exhausting free affinity fixes.

## Intervention being tested

Two changes, same night:

1. frigate -> `cpuset: "12-15"` (E-cores). Detection runs on the Arc A310 GPU;
   the CPU work is ffmpeg/motion/bookkeeping ~1.7 P-cores. Result after ~10 min
   steady state: 0 skipped fps on all reachable cameras, process_fps ==
   camera_fps, detector inference 24ms vs 20ms baseline (+20%, irrelevant at
   detection_fps <= 8), ~65% of the 4 E-cores. KEPT. Two cameras (upfront,
   livingroom) read 0 fps but that is `no route to host` to the camera IP - a
   camera/VLAN fault, not CPU starvation.
2. llm -> `cpuset: "0,2,4,6,8,10"` (one logical CPU per physical P-core) +
   `-t 6 -tb 12`. Decode gets 6 uncontended threads (and possible turbo
   headroom with half the silicon idle); prefill keeps 12 threads over the 6
   CPUs, same effective width as HT sharing. Applied by an idle-gated watcher
   after run 369 completes; overnight ticks provide the comparison workload.

Watcher execution: armed ~01:15Z; run 369 finished 01:48:52Z; idle confirmed
twice; `podbrief-llm-1` recreated 01:50:17Z, `/health` ok on first poll,
applied cpuset verified as `0,2,4,6,8,10` with `-t 6 -tb 12`. First bug found
in arming: the watcher polled a nonexistent `tick_running` field (defaulted
True -> would never have fired); corrected to `running` before launch.
Revert path: `/opt/stacks/podbrief/compose.yaml.bak-threads12` on the host;
repo compose.yaml already carries the test config.

Comparison metric: decode `tg_3s` and prompt tok/s during overnight scoring
ticks vs the 10.3/40 baseline above, plus foreign-share and preemption counts
from /proc sched sampling.

## Results

First datapoint (tick ~02:45Z 09-23, n=1 batch): prefill 38.9 tok/s (~40
baseline, as expected - -tb still 12 threads), decode 10.55 tok/s (~10.3
baseline at light contention). Parity on the first sample; the overnight
ticks give the distribution.

**Distribution, measured 2026-09-23 across the full day** (60s samples of
counter deltas on /metrics, only while `requests_processing > 0`; covers
overnight ticks + runs 370, 371, 372): decode **12.19 tok/s mean over 116
active samples** vs ~10.3 baseline at light contention and ~8.8 at heavy —
an ~18% improvement, and above the previous best-case rather than the mean.
Prefill 42.3 tok/s over 124 samples vs ~40 baseline. Both jobs now hold:
frigate on E-cores is stable and llama decode has uncontended P-cores.

Caveat on attribution: the day also ran less foreign P-core load (the
health-worker backfill finished ~04:00Z), so part of the gain is lower
contention rather than the cpuset itself. The clean comparison is still
bounded below by the 10.3-at-11%-load baseline, and 12.19 exceeds it.

Verdict: **keep the config.** `cpuset 0,2,4,6,8,10` + `-t 6 -tb 12` and
frigate on `12-15` are now the production configuration.

## Status

RESOLVED (2026-09-23). Health-worker identified as ~1 core of sustained
foreign P-core load during backfill (a multi-hour `analysis_pending` job
hitting the APScheduler max-instances(1) cap every 15 min; legitimate work,
not a loop). Cleaner fix remains moving the health stack to the other
server (planned).
