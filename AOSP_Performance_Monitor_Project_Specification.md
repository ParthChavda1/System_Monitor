# BootScope — AOSP Boot and Runtime Performance Monitor

**Implementation-ready project specification and AI coding brief | v1.0**

## 1. Objective

Build a standalone, offline-first Python desktop application for Linux that connects to an Android/AOSP mobile device over ADB, automatically records boot and runtime performance, reconstructs meaningful boot milestones, and compares performance before and after Android changes. It should be useful for AOSP engineers investigating regressions such as slow package scans, delayed framework services, excessive CPU load, memory pressure, dex2oat activity, and boot failures.

The application must capture evidence, not merely draw charts. Every metric, milestone, warning and comparison must have a traceable source, timestamp, coverage and quality indicator. Do not claim a root cause solely from correlation.

### Target environment

- Host: Ubuntu/Debian-compatible Linux, Python 3.11+.
- Target: AOSP Android 12–16 initially, with feature detection rather than hard-coded assumptions.
- Transport: a previously authorized USB ADB device; optional ADB-over-TCP if already configured by the operator.
- Default: no device modifications, no root requirement, no internet, no AI API, no proprietary dependencies.
- Primary scope: boot plus ongoing runtime monitoring; one active target device per collector, multiple stored sessions. Explicit device selection if more than one device is present.
- Optional extended mode: userdebug/eng device with approved, reversible early-boot instrumentation.
- Never disable SELinux, root the device, change performance settings, clear logs or reboot without explicit operator action. Do not require sudo for ordinary app use.

## 2. Critical feasibility and capture modes

A host-side ADB application cannot obtain live resource samples before the target's ADB transport and required services are available. It cannot infer real CPU/RAM history from a few counters read later. Distinguish these capture modes in the UI and reports:

| Mode | What it can capture | Limitations |
|---|---|---|
| Standard ADB (required MVP) | Existing log buffers after reconnect, subsequent live logs, device CPU/RAM samples, property transitions | Pre-ADB telemetry unavailable; early logs may be missing or overwritten; proc files may be restricted |
| Extended AOSP capture (optional) | Earlier retained CPU/I/O/process data via supported bootchart; target-local sampler or supported boot tracing | Requires compatible build, access and preparation before reboot; early init sampler needs reviewed init/SELinux integration |
| Offline analysis (required) | Import captured sessions and supported saved logs; replay and compare without a device | Logs alone cannot recreate unrecorded telemetry; timestamp origin may be unknown |

On standard builds, ADB availability is not Android boot completion. ADB may start late, need authorization or disappear temporarily. A fresh boot can be detected after connecting and retained logs backfilled; missing information must remain missing.

For automatic startup there are two independent requirements:
1. A Linux-host daemon starts via systemd, watches for the selected ADB device, and captures each new device boot automatically. It can run without a GUI.
2. Optional target-side early instrumentation starts through a device-approved init service or other supported boot mechanism. The Python GUI and analysis always run on Linux, not on the phone.

Neither mode can guarantee capture from power-on through bootloader without appropriate independent firmware/serial instrumentation. Use kernel boot-relative zero for documented Android timeline measurements, not power button time. Display bootloader timing only when trustworthy platform-specific evidence is explicitly supplied.

## 3. Architecture

Use a modular monolithic Python application with a headless collector process and a separate desktop frontend. Do not start with microservices, Flask servers, Kafka, or cloud databases.

```
Android phone (ADB, read-only by default)
    | USB / authorized TCP
    v
ADB transport and capabilities
    |-- device watcher / boot identity / reconnect
    |-- logcat streaming + history
    |-- CPU and memory sampling
    |-- milestone/property polling
    |-- optional boot artifact importer
    v
Session coordinator -> bounded queues -> durable storage (SQLite + raw logs)
    |                                    |
    |                                    v
    |                            Analysis / rule engine
    v                                    |
Local Unix socket (events + commands) <---+
    |
PySide6 desktop GUI / pyqtgraph
    |-- Live Monitor
    |-- Boot Analysis
    |-- Sessions / Replay
    |-- Separate Comparison window
    |-- Export / Settings
```

### Design choices
- Python 3.11+, PySide6, pyqtgraph, standard-library asyncio/subprocess/sqlite3/logging/dataclasses/pathlib; pytest for tests. TOML config via tomllib, optional platformdirs.
- Use adb executable through a typed adapter (argument arrays, never shell=True). Check minimum required features at runtime. All device actions include explicit selected serial, e.g. adb -s SERIAL; do not kill the shared ADB server on shutdown.
- Worker service uses asyncio subprocesses with cancellation, per-operation timeouts, streaming stdout, separate stderr, capped buffers, and exponential reconnect backoff. SQLite writes through a single owner (thread or queued worker); never block the GUI thread.
- Local Unix domain socket in the user's runtime directory with owner-only permissions. Versioned newline-delimited JSON for state notifications, data batches and explicit commands. Bounded message size and queues. GUI can reconnect and obtain current snapshot plus historical data. No TCP listener by default.
- The GUI cannot be the sole owner of collection: closing it must not stop monitoring. Developer foreground CLI mode uses the same collector.
- SQLite is source of truth for normalized data; raw logs in per-session files are retained as evidence. Use WAL, schema migrations, batched transactions, indexed queries, explicit flush/close, disk quotas and safe cleanup. Store application data under XDG paths, not in the source tree.

## 4. ADB and session lifecycle

### Transport detection
- Use adb devices -l for discovery and an appropriately feature-detected tracking mechanism (or bounded polling, e.g. every 2 seconds). Handle no devices, multiple devices, offline, unauthorized, recovery and disconnected states.
- Persist selected serial or explicit user selection. Never silently switch to a different serial.
- Probe read permissions, supported logcat format/buffers, uptime, events, /proc/stat, /proc/meminfo, boot ID, optional metrics, device build fingerprint and SDK.
- Authorization prompts must be performed by the user on the target. Display waiting instructions rather than pretending capture is active.

### Boot state machine
States: WAITING_DEVICE -> PROBING -> CAPTURING_BOOT or ATTACHED_RUNNING -> BOOT_COMPLETED -> POST_BOOT_CAPTURE -> RUNTIME_MONITORING; also DISCONNECTED_RETRY, BOOT_TIMEOUT, PARTIAL, STOPPED, FAILED.
- Key session by serial and reliable boot identity, preferably /proc/sys/kernel/random/boot_id if accessible. If unavailable, use conservative uptime reset + corroboration; mark uncertain identity and never silently merge possibly distinct boots.
- Save device serial (or pseudonymous ID), boot identifier, boot mode, fingerprint, SDK, kernel version if readable, configuration hash, host UTC timestamps, observed device time/clock model, initial coverage, collection settings and errors.
- Distinguish real kernel reboot from ADB reconnect and userspace restart. Resume same session on same boot; create a new session on confirmed new boot. Retain partial sessions on abrupt reset.
- After attach, start log stream immediately; collect backfill from retained buffers using a streaming invocation that includes existing lines before tailing where supported. Alternative snapshot+tail must explicitly handle overlap/gaps. Deduplicate only verified backfill/overlap, not legitimate repeated messages. Save original raw lines, buffer identity if available, and retrieval timestamps. Mark unknown buffer and loss if the format cannot expose them.
- Read sys.boot_completed via getprop periodically (default 1–2 s during boot). Treat first observation of value 1 as an upper-bound observation, not an exact transition unless a validated marker is available. If already 1 at first attach, mark historical completion time unavailable unless recovered independently.
- Continue for configurable stabilization window (default 60 seconds after completion); then continue lower-rate runtime sampling until stopped. Keep boot window and runtime window separately queryable.
- Boot timeout default 300 seconds, configurable; mark incomplete and keep collecting when practical. Never report timeout as a completed boot.
- User-requested reboot capture: show confirmation; create run intent before issuing adb reboot; record host request/transport loss/reappearance separately, verify new boot ID. Do not reboot automatically on reconnect.

### Example read-only target commands
```bash
adb devices -l
adb -s SERIAL shell cat /proc/sys/kernel/random/boot_id
adb -s SERIAL shell cat /proc/uptime
adb -s SERIAL shell cat /proc/stat
adb -s SERIAL shell cat /proc/meminfo
adb -s SERIAL shell getprop sys.boot_completed
adb -s SERIAL shell getprop ro.build.fingerprint
adb -s SERIAL logcat -b all -v threadtime -v monotonic
```
Use only supported buffers and modifiers after probing; alternative events stream may be needed. No assumption that every user build grants read access to proc files. Runtime logs are sensitive; never transmit remotely. Do not use host psutil for phone metrics.

## 5. Clock model and analysis integrity

Every record has its original source timestamp, source clock domain, normalized boot-relative time in integer milliseconds where reliable, host UTC receipt time, host monotonic receipt time or session-relative host time, and clock uncertainty/quality.
- Device boot elapsed and Android uptime are not necessarily identical during suspend. /proc/uptime, framework event payloads, monotonic logcat timestamps and epoch logs must not be treated as interchangeable.
- Prefer verified boot-relative native timestamps/payloads; determine semantics per Android-version-specific event rule. Use monotonic logcat if supported; validate alignment against device observations. Capture repeated device uptime/time anchors with host before/after monotonic timestamps and RTT; record uncertainty and clock transitions. If epoch mapping cannot be trusted, display source-local time and refuse cross-source durations. Do not use host wall-clock to measure device stages.
- Define canonical timebase as elapsed since kernel boot when reliably mapped. Store unaligned source domains separately. Never present precise intervals across incompatible domains or sleep discontinuities. Historical timestamps may be reconstructed only with known provenance.
- Telemetry samples represent observation intervals. Read uptime around the batch and record midpoint/uncertainty; CPU delta is valid between two samples, not instantaneous. Missing intervals are null, not zero. First CPU sample is a warmup.
- Distinguish actual event time, observed-at time, inferred approximation and unavailable. Label coverage start/end, missing ranges, reconnect gaps, clock confidence, buffer loss and permission limitations.

## 6. Boot milestone engine

Use versioned TOML/JSON rule packs with stable event IDs, source/buffer/type, exact tag or anchored regex, payload-clock semantics, occurrence policy, optional pairing, dependencies, precedence and confidence. Keep all duplicates/restarts in evidence; select canonical ones deterministically with validation. Do not assume all Android versions/OEMs emit every tag.

| Milestone or interval | Candidate evidence (must verify on actual build) |
|---|---|
| Kernel boot + init start | Kernel-relative zero by definition; retained kernel/init logs or approved external logs for init |
| First/second stage init | Version-specific init messages if available |
| ADB ready | Host detects transport as device; observation, not actual daemon startup |
| Zygote launch | init/zygote start markers if available |
| Framework start | boot_progress_start / boot_progress_preload_start if supported |
| Zygote preload | paired preload start/end markers if supported |
| SystemServer start | boot_progress_system_run or system_server_start with validated semantics |
| PackageManager startup | boot_progress_pms_start |
| System package scan | boot_progress_pms_system_scan_start |
| Data package scan | boot_progress_pms_data_scan_start |
| Package scan end | boot_progress_pms_scan_end |
| PackageManager ready | boot_progress_pms_ready |
| ActivityManager ready | boot_progress_ams_ready if available |
| Screen enabled | boot_progress_enable_screen if available |
| Animation finished | verified event or observed init.svc.bootanim state transition, not same as boot completion |
| Boot completion | validated event or observed sys.boot_completed=1 |
| User experience readiness | optional independently measured launcher/first-frame criterion; not inferred from boot property |

For each milestone show canonical ID, display label, relative timestamp, source, raw evidence reference, status (observed/exact-source, approximate, missing, ambiguous), and repeat count. For each named interval show start/end IDs, duration in ms if both are comparable and ordered, overlap flags and confidence. Use explicit same-operation pairs where possible. Elapsed gap between adjacent milestones must be labeled as a gap, not an exclusive phase duration or its cause. Parallel services and overlapping operations cannot be summed to compute total boot time.

Support framework-only and custom device rule profiles. Show missing milestones without inserting fake times. Show ordered timeline markers and interval lanes alongside CPU and memory graphs. Provide drilldown to matching log lines and nearby events.

## 7. Telemetry collector

Default sampling during boot: every 1 s, adjustable (minimum 0.5 s only after overhead testing). Runtime: every 2 s configurable. Batch reads using one bounded device-side command/script invocation where supported; avoid independent ADB calls for every scalar. Sample based on monotonic deadlines, skip missed slots rather than burst-catching-up. Set per-command timeout, backoff on failures, and surface latency/gaps. Record bytes/latency and collector overhead indicators.

### CPU
- Read /proc/stat aggregate cpu fields and optional per-core cpuN rows when allowed. Stored raw tick counters permit recomputation.
- Compute deltas between valid samples from the same boot. total = user + nice + system + idle + iowait + irq + softirq + steal (only present fields; never double-count guest/guest_nice). busy = total - idle - iowait. CPU utilization = 100 * delta_busy / delta_total. Use the same documented policy throughout; expose iowait separately and note limitations.
- Aggregate is normalized 0–100% over available cores, not 0–800%. Invalid deltas, rollback, core hotplug edge cases, insufficient fields or zero totals produce unavailable/quality warning; no fake clamp into valid range.
- Optional per-core utilization, load average, frequency from readable sysfs, thermal indicators, CPU pressure and cgroup metrics. Label scope and permissions.

### Memory
- Read /proc/meminfo on target. Display total, available, estimated used = total - available, used %, free, cached and swap used (SwapTotal - SwapFree) with explicit units.
- Convert Linux kB fields into MiB consistently. MemAvailable is an estimate, not process RSS or exact application footprint. If unavailable, show unavailable for this metric or separately named heuristic; do not mix definitions in comparison.
- Optional PSI /proc/pressure/memory or allowed cgroup pressure; parse avg and total with correct units and scope. Optional zram and swap metrics if detected.

### Process attribution (phase 2)
- Feature-probed lightweight proc/process snapshot or supported top/ps output at slower cadence (e.g. 5 s, configurable). If readable, derive process CPU from /proc/PID/stat deltas and identify process by PID + starttime to avoid PID reuse; handle command names with spaces/parentheses. Declare normalization. Show RSS, not summed PSS.
- Focus on system_server, zygote, dex2oat, surfaceflinger, bootanimation, lmkd and configured processes. Access may be blocked. Collect dumpsys meminfo selectively after boot or on user request (not repeatedly during early boot); distinguish PSS, RSS and system totals. Deep captures must be opt-in.
- Optional I/O from /proc/diskstats, thermal and PSI for diagnosing correlations. No attempt to alter governors, task priorities or LMKD behavior.

## 8. Logs and evidence engine

- Stream supported logcat main/system/events/crash buffers; kernel logs if permitted. Keep multiline stack traces associated with preceding entries, with raw preservation even for unparsable lines.
- Normalize time, process/thread IDs, priority, tag, text, optional event payload and buffer. Support numeric event IDs only through versioned tag mapping, not blind guesses.
- Classify structured findings: init service failure/slow operation, service wait, dex2oat activity or failure, package scan errors, repeated process restarts, AndroidRuntime fatal exception, native crash/tombstone hints, ANR, watchdog, LMKD kills, AVC denials, memory pressure. Group repeated signatures and count occurrences; retain first/last timestamp and severity.
- Match conservative configurable rule patterns, source constraints and thresholds. Include rationale, related evidence and proposed verification steps, not automatic remediation.
- Correlate time-aligned findings with resource intervals only when clocks and coverage permit. For example "CPU > 90% for 7 sampled seconds coincides with dex2oat log activity; investigate process-level CPU or a trace" rather than "dex2oat caused the 7 seconds."
- Log viewer: severity/tag/text filters, live pause (storage continues), search, jump to timeline, export selected lines, before/after signature diff. Imported log files lack telemetry unless supplied separately.
- Include privacy controls: raw logs local only, safe text rendering, configurable masks for exported serials/tokens/PII; never log credentials. Explain that automated masking is not complete.

## 9. Data model and persistence

Use schema migrations, UTC ISO metadata and integer boot-relative ms. Foreign keys and indexes on session_id + time, tag/severity, event_id. All write operations use bound parameters.

| Table | Core fields |
|---|---|
| devices | id, selected serial or hash, model, last_seen, capabilities |
| sessions | id UUID, device_id, boot_identity, build fingerprint, capture mode, state, start/end UTC, boot origin, coverage, config hash, quality, parent run intent |
| clock_anchors | session_id, clock_domain, raw device time, host monotonic before/after, normalized offset, uncertainty |
| telemetry | session_id, sample_seq, boot_ms nullable, raw timestamp/domain, interval start/end, cpu_pct, memory MiB/% available/used, swap, raw counters, quality flags |
| core_samples | session_id, sample_seq, core_id, cpu_pct, quality |
| process_samples | session_id, sample_seq, pid, starttime, name, cpu_pct, normalization, rss_mib, pss_mib nullable |
| logs | session_id, log_seq, raw timestamp, domain, boot_ms nullable, received_at, buffer, pid/tid, priority, tag, text, raw_file offset/ref, quality |
| milestones | session_id, event_id, occurrence, boot_ms nullable, status, log_seq or property observation ref, rule_pack_version |
| intervals | session_id, interval_id, from_event, to_event, duration_ms nullable, quality |
| findings | session_id, rule_id, severity, timestamp range, count, evidence refs, explanation |
| gaps | session_id, stream, start/end, reason, clock domain |
| comparisons | id, baseline/session groups, candidate/session groups, settings/thresholds, created_at |

Choose reasonable constraints and transactions. Raw logs can be rotated/chunked; avoid brittle offsets across compression. Use immutable finalized metrics or regenerate from raw evidence with recorded analyzer version. Enforce configurable storage quota and retention with warnings; never delete active sessions or pinned baselines automatically. Session bundle export: versioned manifest JSON, normalized telemetry CSV, events JSON, findings JSON, raw log files (optional), comparison settings. Import validates schema, file size, zip paths and data types; no executing imported content.

## 10. Desktop UI requirements

### Main window: Live Monitor
Header with selected device, build, connection state, current boot session ID, mode, elapsed uptime, data coverage and recording status.
- Start/stop monitoring (without reboot); Reboot & Capture with confirmation; settings and session/history buttons.
- CPU line chart with aggregate percentage, optional per-core toggles, fixed units; memory time series in MiB or %, configurable and labeled; available memory separately; show real samples and actual gaps.
- Time axis in comparable boot seconds (or explicitly runtime/host receipt relative when necessary); synchronized cursor/zoom, pause view, auto-scroll and configurable visible window (60/120/300 s).
- Compact current/average/peak summaries over a clearly labeled window; update immediately on valid sample, stale marker on disconnect.
- Milestone overlays and log markers; live boot state and evidence table; log stream and findings at bottom or tab.
- UI refresh decoupled from capture (e.g. 4 Hz or batch updates, not per log line); rolling plot buffer and downsample only for display; raw data retained. Use Qt signals/queued callbacks, not thread-unsafe widget writes.

### Boot Analysis window/tab
- Total kernel-relative boot completion time only when valid, ADB observed time, first telemetry time, last milestone and status.
- Stage duration table and timeline lane chart. For each interval: duration, confidence, CPU mean/peak and memory max/min available over observed part, sample coverage percent, evidence jump.
- CPU/memory charts aligned with boot milestones; completed and incomplete sessions inspectable.
- Findings grouped by category/severity, occurrence count and evidence. Show report metadata and unknowns.

### Separate Comparison window (required)
- Choose baseline (Before) and candidate (After) from session history, or import. Independent QMainWindow/QDialog that stays usable while live monitoring continues.
- Side-by-side boot overview and aligned overlaid CPU and memory graphs (same units/scales; visible missing regions).
- Shared boot-relative axis only if origins comparable; optional relative alignment by common milestone for exploring local latency. No time stretching.
- Table: milestone/interval, baseline, candidate, absolute delta, percent delta, classification, evidence/coverage. Match stable event IDs and comparable definitions/rule pack versions. Missing values remain N/A.
- Compare process signatures, log error counts/rates (denominators and shared windows shown), slow service findings, new/resolved/repeated issues.
- Filters: show regressions/improvements/all, metric, severity, tag, search, matched window. Export comparison as HTML/CSV/JSON with evidence references, scope and settings.
- Multiple boot runs per build (phase 2): select baseline and candidate groups; median, min/max, sample count and optionally IQR when sample count supports it. Do not treat a single run as conclusive.

### Example (synthetic, not real benchmark)

| Metric | Before | After | Delta |
|---|---:|---:|---:|
| Boot completion | 42 s | 34 s | -8 s (-19.0%) |
| PMS startup-to-ready | 12 s | 8 s | -4 s (-33.3%) |
| Peak CPU in matched observed window | 95% | 88% | -7 percentage points |
| Peak estimated memory used | 3400 MiB | 3100 MiB | -300 MiB |
| First telemetry coverage | 7 s | 6 s | different coverage; flag |

These numbers are illustrative. Peak CPU alone is not automatically a regression; lower CPU may mean slower work. Memory metrics are not interchangeable. Never claim causation from this table.

## 11. Analysis and comparison algorithms

- Compute wall duration only from compatible ordered start/end timestamps. Use same definitions across runs. Adjacent milestone gap is distinct from paired service duration.
- CPU mean over interval: time-weighted average of valid covered intervals; for peak, maximum valid sample interval value. For memory use time-weighted estimate with explicitly documented hold window or sample statistic; do not hold over missing intervals. Report sample count, duration covered, coverage ratio and gaps.
- For comparison use equivalent windows: same boot-relative overlap or same semantic stage, declare which. Do not compare full boot with a partial window silently. Mark low coverage (default <80%, configurable) as insufficient or warning, not a definitive delta. Preserve source and confidence.
- abs_delta = after - before. relative_delta_pct = 100 * (after - before) / before only if baseline > 0 and metric meaningful. For percentages report percentage-point difference. Direction policy: time and selected error counts lower usually preferable; CPU/RAM descriptive unless budget configured. If baseline zero, relative change N/A.
- Default illustrative stage regression threshold: >10% and >0.5 s (both); user configurable. Highlight improvement using mirrored threshold; otherwise unchanged. For uncertain/partial data use "inconclusive". Thresholds are heuristics, not significance testing.
- Compare build fingerprint, hardware identity, boot type (warm reboot/cold power-on), first boot after flash/update, state of package/data caches, battery/thermal conditions if available, collector mode and sample settings. Warn on mismatches; never silently merge distinct scopes.
- For benchmark mode recommend at least 3–5 repeated comparable boots per build and report variability/median. Keep experiment config, changed patch label, notes, and comparable treatment. Do not automatically modify device caches or thermal settings.

## 12. Optional extended early-boot capture (after MVP)

1. Add a bootchart artifact importer for supported Android builds: explicitly enable per official platform instructions only with authorized access, reboot by user request, retrieve artifact after ADB, parse real timestamps/counters, retain raw provenance, disable only the setting this tool enabled after capture. Bootchart may supply earlier process/CPU/I/O data; verify whether memory exists before claiming it. Handle unsupported command, permission denial and missing artifact.
2. Add optional target-side sampler for AOSP builds the developer controls: minimal shell prototype or native helper, not a Python requirement on device. Start at earliest feasible approved init trigger after required proc/filesystem access; write bounded data with boot ID/monotonic timestamps to a dedicated writable location available at that boot stage; defer persistent write if needed. Device-specific init service, SELinux policy and file labels must be reviewed and tested. Define buffer size, rotation, collection stop and retrieval. No blanket policy permissive or root escalation. Do not promise kernel/bootloader or pre-init samples. Ship integration template as separate optional package, clearly build-specific.
3. Optional Perfetto importer or trace workflow for supported version/build, using configured trace data sources (sched, CPU frequency, memory and process stats where allowed), trace processor and data loss metadata. Do not assume an ordinary post-connect trace can see earlier boot. Treat exact early-start setup as build-dependent; document configuration and test on supported target.
4. Merge early sample intervals with live samples only when clock domains and units are validated; store source IDs and precedence; deduplicate verified overlaps and label coverage. Keep unmatched early data in separate view.
5. Optional UART/dmesg/pstore imports for kernel/bootloader logs with their own clock domain; no cross-clock time subtraction unless known alignment. Treat previous boot logs as prior-session evidence.

## 13. Project structure

```
bootscope/
├── pyproject.toml
├── README.md
├── LICENSE
├── .gitignore
├── config/
│   ├── default.toml
│   └── rules/
│       ├── android_generic.toml
│       └── findings.toml
├── src/bootscope/
│   ├── __init__.py
│   ├── cli.py
│   ├── config.py
│   ├── models.py
│   ├── adb/
│   │   ├── client.py
│   │   ├── watcher.py
│   │   └── capabilities.py
│   ├── collector/
│   │   ├── daemon.py
│   │   ├── session.py
│   │   ├── clocks.py
│   │   ├── logcat.py
│   │   ├── telemetry.py
│   │   └── properties.py
│   ├── parsers/
│   │   ├── proc_stat.py
│   │   ├── meminfo.py
│   │   ├── logcat.py
│   │   └── events.py
│   ├── storage/
│   │   ├── database.py
│   │   ├── repository.py
│   │   ├── raw_logs.py
│   │   └── migrations/
│   ├── analysis/
│   │   ├── milestones.py
│   │   ├── intervals.py
│   │   ├── findings.py
│   │   ├── statistics.py
│   │   └── comparison.py
│   ├── ipc/
│   │   ├── protocol.py
│   │   ├── server.py
│   │   └── client.py
│   ├── ui/
│   │   ├── app.py
│   │   ├── main_window.py
│   │   ├── live_monitor.py
│   │   ├── boot_analysis.py
│   │   ├── comparison_window.py
│   │   ├── session_history.py
│   │   ├── log_viewer.py
│   │   └── widgets/
│   ├── reporting/
│   │   ├── export.py
│   │   └── templates/
│   └── importers/
│       ├── bundle.py
│       └── log_file.py
├── deployment/
│   ├── bootscope.service
│   └── install-user-service.sh
├── optional/
│   └── target_capture/
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── fixtures/
│   └── fake_adb/
└── docs/
    ├── architecture.md
    ├── data_dictionary.md
    ├── capture_modes.md
    └── troubleshooting.md
```

Package default rule profiles and migrations correctly so installed wheels work outside repository root. Use clear public interfaces: AdbClient, DeviceWatcher, CapabilityProbe, SessionCoordinator, LogCollector, TelemetryCollector, ClockMapper, SessionRepository, MilestoneEngine, FindingEngine, ComparisonEngine, IPCServer and UI controller. Dependency injection substitutes fake ADB and clocks in tests.

## 14. CLI and installation contract

Provide documented commands (implement exactly or update documentation and tests together):

```bash
# Host prerequisites (example Debian/Ubuntu)
sudo apt install adb python3-venv
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
bootscope doctor
bootscope devices
bootscope daemon --foreground --serial SERIAL
bootscope gui
bootscope sessions list
bootscope capture --serial SERIAL --reboot  # explicit confirmation or --yes
bootscope analyze SESSION_ID
bootscope compare BASELINE_ID CANDIDATE_ID --output report.html
bootscope import PATH
bootscope export SESSION_ID --output session.zip
bootscope demo
```

- GUI starts/contacts daemon, not a competing collector; ownership lock prevents duplicate collectors. CLI supports automation and appropriate return codes, --help, clear stderr and optional JSON output.
- doctor checks adb version/path, device status, permissions, capability probes, DB path, Qt runtime/IPC availability. Document distribution-specific Qt/USB dependencies and authorized debugging access.
- Provide wheel/sdist via pyproject, install instructions and exact tested dependencies/versions. No external network at runtime.
- systemd user unit runs the installed executable with explicit executable/config path, Restart=on-failure, sensible restart delay and graceful SIGTERM. Install helper validates paths, writes unit, daemon-reload and optional enable/start with user consent. No sudo by default. Explain user service starts at host login; to start before login, user lingering (with authorization) or dedicated system service must be configured, with appropriate ADB key and USB permissions. Never substitute root ADB by default. GUI remains manually opened or optional desktop autostart. Reconnect and capture automatically on device reboot after daemon is running.
- Configuration includes adb binary, selected serial, sample intervals, timeouts, boot endpoint, post-boot duration, rule profile, log buffers, thresholds, storage quotas, IPC location, process tracking and export redaction.

## 15. Incremental implementation roadmap (8 weeks as planning estimate)

Do not build the GUI first. Correctness of capture, data model and timing must be proven before visual polish.

| Phase | Work / module order | Definition of done |
|---|---|---|
| 1 (week 1) | Package, config, typed models, adb client, device discovery, doctor, fake adb | Device states and timeouts tested; real target probes documented; no GUI needed |
| 2 (week 2) | Session state machine, clock mapper, SQLite schema/repository, raw log storage | Same-boot reconnect resumes; new boot creates session; partial sessions persisted; clean shutdown |
| 3 (week 3) | CPU/memory parsers, batching/cadence, capability fallbacks, logcat ingest and backfill | CLI records real device stats/logs; no fake missing values; golden parser tests |
| 4 (week 4) | Milestone rules, interval pairing, findings, coverage and CLI reports | Fixture boot output matches expected times; missing/out-of-order/incompatible clocks handled |
| 5 (week 5) | Headless daemon, IPC, live PySide6 plots, state/log viewer | UI remains responsive; close/reopen GUI without losing collection; gaps visible |
| 6 (week 6) | Session history, boot analysis timeline, separate comparison window, metrics and log diff | Compare two real or fixture sessions; deltas and confidence verified; logs drill down |
| 7 (week 7) | Import/export, HTML reports, process attribution, benchmark grouping | Offline replay; portable bundle; permission-aware process data; fair comparisons |
| 8 (week 8) | systemd packaging, resilience, overhead and real device acceptance testing/docs | Auto-start, real reboot/reconnect, installation walkthrough, repeatability checks, known limitations |
| Extended | Early bootchart/target sampler/Perfetto and optional metrics | Demonstrated earlier coverage on a specific compatible device; no unverified broad claims |

Practical first milestone: collect /proc/stat and /proc/meminfo every second through ADB, store samples with device uptime and quality flags, and plot them offline from CSV. Then add logs and boot milestones. Avoid spending time on animations or themes until correctness gates pass.

## 16. Testing and acceptance criteria

### Automated tests
- Pure parser fixtures: CPU deltas, guest fields, no iowait field, all-idle, zero elapsed, counter resets, missing meminfo fields, unit conversion, malformed log formats, multiline messages and event payloads.
- Clock tests: epoch changes, monotonic vs elapsed mismatch/suspend, high RTT, missing origin, reconnect and out-of-order logs. Reject unsafe cross-clock duration.
- Fake ADB executable fixtures: unauthorized/offline/multiple devices, permission denied, delayed transport, unavailable buffers, stream EOF, repeated log lines, reconnect, same/new boot ID, missing boot ID, timeout, boot loop and interrupted capture.
- SQLite migrations, batched writes, abrupt shutdown recovery, disk full response, retention/pinned baseline, valid and invalid import (including path traversal/oversize).
- Boot milestones: known fixture timings, missing tags, duplicate/restarted SystemServer, parallel phases and ambiguous pairing. Comparison arithmetic including zero baseline, percent points, low coverage, different build types, unmatched events and clock uncertainty.
- GUI test using Qt offscreen where practical: no blocking ADB calls in UI thread, stream update/pause, chart gap, history/replay, independent comparison, daemon reconnection, selection validation.
- Integration tests use deterministic fake clock where possible; separate marked real-device tests. No test reboots actual phone unless explicitly opted in.

### Real-device acceptance
1. Install in clean Linux virtual environment and launch GUI/demo without device.
2. Connect authorized phone; correct device serial, capability flags, live CPU and memory charts; cross-check raw counters with independent ADB output over matched intervals.
3. Begin monitored reboot; ADB disconnect/reconnect handled automatically; retained early logs recovered when available; first telemetry and boot completion labeled correctly. No fabricated pre-ADB resource graph.
4. On a boot that fails or times out, retain partial evidence and indicate completion unknown. Unplug/replug after boot; same session resumes, gap shown.
5. Record baseline and candidate, verify timeline/pairing, compare over matched windows and inspect raw evidence within separate window while monitor stays live.
6. Close GUI; daemon continues capture. Restart GUI; state/history restored. Enable host service only after consent; verify startup and automatic detection.
7. Export/import session; replay works without device; comparison reproduces metrics for the stored analysis version.
8. Run at least three comparable control boots with and without collector to assess overhead using an independent endpoint if possible; report variability and median difference, sampling latency, skipped intervals, CPU/memory usage of collector on host, and target perturbation where measurable. Proposed initial goal <2% median boot-time overhead, not a guaranteed capability. If exceeded, reduce sampling/log verbosity, isolate deep probes and document.
9. Test both an accessible development build and restricted production-style device if available. Restricted metrics must show unsupported, not crash or fabricated numbers.

MVP must pass items 1–7 for available devices or explicitly document untested physical hardware and pass deterministic fake-device tests. The extended early-boot feature is not an MVP acceptance condition unless an authorized target is provided.

## 17. Performance, security and operational constraints
- No busy loops, unbounded in-memory logs or graph points. Bound queues, database batches, plot buffers and retention. If a stream drops data, record a gap/drop counter. Avoid dropping silently.
- Separate host and device resource metrics; host overhead optional diagnostics only. Use timeouts and robust cancellation to avoid orphan ADB processes.
- Use safe subprocess arg lists, validate selected device and input paths, no eval, no arbitrary user-supplied shell command execution, restrict IPC to local user, protect exported sensitive logs. No telemetry upload.
- Keep error messages actionable (permission denied vs missing vs timeout vs unsupported). Do not globally restart ADB, change Android settings or install binaries without consent. No boot optimization actions in MVP.
- Provide structured host logging with rotation. Reports include app version, rule pack version, schema version, capture mode, device/clock/coverage context and analysis parameters.

## 18. Required deliverables from the implementing AI
1. Complete runnable source tree, pyproject and pinned/recorded dependency setup.
2. Cross-platform-safe Linux desktop app, headless daemon, CLI, systemd user service and example config.
3. Rule packs, database migration scripts and demo dataset with explicitly synthetic baseline/candidate sessions, including partial ADB coverage.
4. Unit/integration tests plus fake ADB fixture, documented real-device test commands and results.
5. Offline import/replay/compare, report exports and documentation including architecture, data dictionary, limitations, troubleshooting and supported build matrix.
6. Optional early capture scaffolding clearly labeled as unsupported until verified on a real compatible build.

## 19. AI implementation instructions (copy with this entire specification)

You are a senior Python/Linux/Android performance engineer. Build the entire standalone BootScope project described above in a new repository. Treat this document as the acceptance contract.

- Start by checking environment and repository. Keep the scope Linux host + ADB target. Make reasonable feature-detected defaults; do not ask for a device merely to implement and test offline.
- Build in phase order. First produce a runnable headless recorder and deterministic test fixtures; then analysis, daemon/IPC, GUI, comparison, exports and deployment. Implement real behavior, not placeholder buttons or mock-only logic. Keep optional features isolated.
- Use strong typing with documented data contracts, dataclasses or equivalent, context-managed subprocesses and storage, safe imports and graceful failure. Keep modules cohesive and independently testable. Write tests as each module is implemented.
- Run compile/import checks, lint/type checks if configured, pytest, fake-ADB integration, demo and offscreen GUI smoke tests. Fix failures. Never claim a real-device or performance test passed if no device was attached.
- Do not invent log tags, timestamps, measurements, early-boot coverage or supported commands. Verify source-specific semantics and use runtime probes. Synthetic fixtures must be labeled. Report unsupported features and the exact next manual verification.
- Do not reboot, root, alter firmware, enable privileged capture, clear device logs or modify SELinux without explicit authorization. Generate optional integration docs/templates separately.
- At completion provide setup/run commands, implemented module summary, test results, known limitations, example workflow and the exact paths of generated deliverables. All required MVP capabilities must run offline once dependencies are installed.

## 20. Technical references for implementation

- Android AOSP Optimize boot times: https://source.android.com/docs/core/perf/boot-times — bootchart, init and boot analysis guidance.
- Android logcat command-line: https://developer.android.com/tools/logcat — buffers, formats and clock modifiers.
- Android ADB: https://developer.android.com/tools/adb — connection, serial selection and commands.
- AOSP framework event tag definitions: https://android.googlesource.com/platform/frameworks/base/+/master/services/core/java/com/android/server/EventLogTags.logtags — consult the branch matching the target and relevant emitters to verify payload clocks.
- Linux kernel proc documentation: https://docs.kernel.org/filesystems/proc.html — CPU and memory field semantics, including iowait caveats.
- Perfetto Android tracing: https://perfetto.dev/docs/learning-more/android — optional tracing; verify target build support before integrating.

## 21. Explicit non-goals for v1

No automatic boot tuning, no kernel driver development, no replacement for Perfetto scheduling traces, no on-device Python dependency, no cloud analytics, no universal early-boot capture without target instrumentation, no power-button-to-launcher benchmark without independent verified endpoints, no claim that every AOSP/OEM build exposes identical markers, and no causality claims from CPU or log correlations alone.
