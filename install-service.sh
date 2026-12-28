#!/bin/sh
set -eu
bin=$(command -v bootscope)
test -x "$bin"
case "$bin" in /*) ;; *) exit 1;; esac
case "$bin" in *[!a-zA-Z0-9/_.-]*) echo "Use a simple executable path"; exit 1;; esac
dir=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
mkdir -p "$dir"
cat > "$dir/bootscope.service" <<UNIT
[Unit]
Description=BootScope Android performance collector

[Service]
ExecStart=$bin daemon --foreground
Restart=on-failure
RestartSec=10
UMask=0077

[Install]
WantedBy=default.target
UNIT
systemctl --user daemon-reload
