#!/bin/sh
# TW220 NVMe APST tuning: let the SSD reach its deep non-operational state.
#
# The WDC SN520 (root disk) supports APST (APSTA=1) and has ps4=0.25W
# (enlat 5ms + exlat 44ms = 49ms total). With the kernel default
# apst_primary_latency_tol_us=15000, ps4 (49ms) is too slow to be the PRIMARY
# state, so it is only a SECONDARY target needing 2000ms of continuous idle.
# Desktop background I/O rarely leaves the disk idle that long, so it stalls
# at ps3=2.5W and never sleeps deeply. Raising the primary tolerance to 55000
# (>49ms) makes ps4 the primary state, reached after just 100ms idle.
#
# Cost: I/O wake latency 9ms -> 44ms (imperceptible on a desktop; far below
# the 30s io_timeout). Reversible: restore 15000 to undo.
P=/sys/module/nvme_core/parameters
[ -w "$P/apst_primary_latency_tol_us" ] || exit 0
echo 55000 > "$P/apst_primary_latency_tol_us"
# Writing default_ps_max_latency_us runs the kernel setter that re-runs APST
# configuration; write its current value back to trigger without changing it.
cur=$(cat "$P/default_ps_max_latency_us")
echo "$cur" > "$P/default_ps_max_latency_us"
echo "tw220-nvme-apst: primary_latency_tol_us=55000 (ps4 deep state enabled)"