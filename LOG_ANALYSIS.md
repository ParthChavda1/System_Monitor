# BootScope review of logs.txt

The clearest failure is a crash of **com.android.mmi** (PID 5805). Its StartupIntentReceiver attempted to set persist.vendor.sensors.rdbcsv to true. The property service denied the write and the uncaught RuntimeException terminated startup. See lines 17531–17555. Check whether this build should run the receiver. If the property is optional, handle a denied write in the receiver and verify on the same build. There is no evidence here that the crash delayed screen enablement.

| Event | Recorded payload (ms) | Source line |
|---|---:|---:|
| Framework start | 8,219 | 2653 |
| Preload start / end | 9,449 / 11,139 | 3177 / 3370 |
| System run | 11,509 | 3440 |
| Package manager start | 11,887 | 3462 |
| System scan start | 12,058 | 3464 |
| Data scan start | 13,459 | 3480 |
| Scan end | 13,464 | 3481 |
| Package manager ready | 13,645 | 3483 |
| Activity manager ready | 14,845 | 4816 |
| Screen enable | 15,989 | 6964 |
| Window manager animation done | 18,830 | 10330 |

Preload took 1,690 ms and package manager startup took 1,758 ms. The system-to-data scan marker gap accounts for 1,401 ms of that window. Compare that gap across repeated boots before attributing a regression to scanning.

The date changes from January 14 to December 29 in the capture. Durations above use framework event payloads. Animation completion and screen enablement are separate markers. Exact sys.boot_completed timing is unknown. The 19 denied property reads do not establish that boot failed or that the ADB shell was denied access.

The file records ADB requests, without the returned CPU counters or per-process RSS. It cannot establish which process used the most CPU or RAM. Collect fresh sessions with the updated executable. The sample charts in examples/ are synthetic.
