# BootScope

Linux host recorder and desktop viewer for authorized Android devices. Target range Android 12–16, pending hardware validation. [Open the synthetic comparison](examples/comparison.html) locally in a browser.

## Launch the executable

Run `./BootScope` on Linux with Python 3.11+ and python3-venv. This single-file Python archive opens the desktop GUI by default. If Qt and pyqtgraph are missing, the first launch uses pip and requires package index access. Dependencies are kept under the user data directory for offline reuse. Install adb separately for device capture. Run `./BootScope demo` to populate offline samples. Rebuild after editing the source with `python3 build_executable.py`.

## Run from source

Python 3.11+ runs the headless commands with no third-party Python packages. Substitute `python3 -m bootscope` for `bootscope` from this directory. For the desktop application install Qt and pyqtgraph through the desktop extra.

```sh
sudo apt install adb python3-venv
python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[desktop]'
bootscope demo
bootscope gui
```

Demo prints baseline then candidate UUIDs. Select a session to review its stored charts. Compare opens a separate window. Select Before and After using the timestamps and ID prefixes. The synthetic package manager interval increases from 6 to 10 seconds. Missing data in the orange curve is intentional.

## Capture two builds

Enable USB debugging and authorize this computer on the phone. Check USB permissions and the authorization dialog if discovery reports offline or unauthorized. Use the same Linux account for all commands.

```sh
bootscope doctor
bootscope devices
bootscope daemon --foreground --serial SERIAL
```

Leave this running through both boots. In another terminal use the GUI or the following commands. Replace uppercase arguments with the actual device serial or session UUIDs.

```sh
bootscope status
bootscope sessions list
bootscope analyze BEFORE
bootscope compare BEFORE AFTER --until 90 --output comparison.html
bootscope compare BEFORE AFTER --output metrics.csv
bootscope compare BEFORE AFTER --output evidence.json
bootscope export BEFORE --raw --output baseline.zip
bootscope import baseline.zip
bootscope import saved-logcat.txt
bootscope stop
```

The viewer also starts a detached recorder with Start. Closing the viewer leaves recording active. Only one recorder may run per data directory. For an explicitly requested warm reboot, first stop the existing recorder, then run `bootscope capture --serial SERIAL --reboot` and type YES. This will interrupt phone use. The CLI waits for a different readable boot ID and continues until stopped. Never use this unattended unless you intend to reboot the selected device. Ordinary recording is read-only.

## Storage and measurements

* Copy examples/config.toml to ~/.config/bootscope/config.toml and set serial for unattended operation. Sampling and timeouts use seconds. Without a serial, the first sole device is selected for the life of the process. Missing boot ID creates a separate uncertain session per attachment.
* collector.py batches target reads and tails logcat. store.py owns SQLite WAL in ~/.local/share/bootscope/history.db. See 001.sql. Sessions identify the device, build, boot, settings and latest state. Records contain a sequence reference, host UTC, monotonic receipt time and JSON payload. Logs include original text in SQLite. Status and stop use a private Unix socket with a file fallback where binding is forbidden. GUI workers read snapshots from SQLite.
* Sample ms is the midpoint of /proc/uptime bounds in milliseconds, since starts the CPU interval, rtt is host round-trip milliseconds. CPU uses the first eight aggregate tick fields excluding idle and iowait from busy time. First readings, resets, missing counters and long gaps yield unavailable values. RAM used is MemTotal minus MemAvailable in MiB. Swap, cached and free are also MiB. Locked-down builds may restrict either proc file. No pre-ADB resource history is available.
* Completion upper bound requires adjacent observed 0 and 1 values of sys.boot_completed. Late attach can leave it unknown. rules.toml assumes numeric boot_progress payloads are framework uptime milliseconds. Verify against the target build before interpreting them. Conflicting values suppress timing. Framework times are separate from kernel elapsed time. Findings are text matches, potentially duplicated on reconnect. They cannot establish cause.
* Resource statistics cover the intersection of the two recordings up to kernel second 300 by default. Use --until to match your experiment. CPU mean is duration weighted. Peak memory uses observed samples. Coverage measures CPU intervals only. Delta is after minus before. Percentage metrics use percentage points. Timing changes must exceed both 500 ms and 10% by default. Compare 3–5 boots per build under similar thermal, cache and update conditions.
* Logs and reports can contain personal data. Keep them private. ZIP export omits raw lines unless --raw is given. Include them to reconstruct log milestones on import. Bundles are limited to 32 MiB uncompressed and 100,000 records per stream. Imported sessions receive new identities. HTML and JSON include metadata such as device serial. No automatic PII masking. The recorder stops at its soft database quota. Stop the service and archive the whole data directory before rotating it manually.

## Optional login service

With the virtual environment active and serial configured, run `./install-service.sh` to write the user unit, then `systemctl --user enable --now bootscope.service`. Inspect with `journalctl --user -u bootscope.service`. Disable with `systemctl --user disable --now bootscope.service`. Starts at login. Pre-login use needs separately authorized lingering and USB/key access. No phone-side installation or early init integration is supplied.

## Verification and limitations

Run `python3 -m unittest discover -s tests -v` and `python3 -m compileall -q bootscope`. Tested with Python 3.14.4 and fake ADB including disconnect, same boot resume and new boot. Qt, pytest, physical devices, service installation, Unix socket binding and collection overhead were unavailable or untested in the build sandbox. On hardware cross-check counters using `adb -s SERIAL shell cat /proc/stat /proc/meminfo` over matched intervals. Check disconnect gaps, restricted access, timeout and repeated boots against section 16 of the original specification.

This is an initial implementation. GUI plots show the latest 10,000 samples. Analysis reads the latest 100,000 samples and lines per session and suppresses framework timing if logs exceed that limit. The collector can miss logs on stream interruption. Comparison graphs show recorded history while resource summaries use the matched window. Advanced clock alignment, per-process tracking, stage overlays, grouped benchmarks, automatic retention, full log parsing and guided GUI reboot/export remain outstanding.
