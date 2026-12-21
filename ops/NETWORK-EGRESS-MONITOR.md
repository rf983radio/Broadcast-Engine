# RF983 Cloud — local network egress accounting

This monitor samples Linux interface transmit-byte counters from
`/sys/class/net/<interface>/statistics/tx_bytes`. It has no network
dependencies and does not contact third-party bandwidth-test services.

## Run

Choose the real outbound interface on the RF983 host (for example, `eth0`
or `ens3`); do not copy an example interface without checking:

~~~sh
ip -brief link
sudo python3 ops/network_egress_monitor.py \
  --interface eth0 \
  --state-file /var/lib/rf983/network-egress-state.json \
  --monthly-budget-gb 500 \
  --warning-threshold-percent 80 \
  --json
~~~

The first run records a baseline. Run it again later to calculate the average
egress rate over the sample interval and extrapolate that interval to 30 days.
Schedule it periodically with a locally managed systemd timer or cron job if
continuous accounting is required. The state file is written atomically with
owner-only permissions; run subsequent samples as the same service identity.

## Interpretation and safeguards

- The TX counter includes all outbound traffic on the selected interface, not
  just RF983 audio. It may include SSH, updates, monitoring and other services.
- A 30-day projection extrapolates only the latest interval; it is not measured
  monthly usage, a provider invoice, or a quota enforcement mechanism.
- A counter decrease (such as after reboot or interface recreation) starts a
  new baseline instead of reporting a negative rate.
- A corrupt state file is an error and is not silently overwritten.
- The optional budget warning is a projection threshold, not an automatic
  shutdown. It returns exit status 1 when the projected rate reaches the
  configured percentage.
- This tool cannot establish whether hosting/bandwidth is free or whether a
  provider permits the projected traffic. Verify those terms separately.

For listener-capacity arithmetic, see
[Stream egress capacity audit](STREAM-CAPACITY-AUDIT.md).
