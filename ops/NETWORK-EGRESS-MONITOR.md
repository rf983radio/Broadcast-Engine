# RF983 Cloud — local network egress accounting

This monitor samples Linux interface transmit-byte counters from
`/sys/class/net/<interface>/statistics/tx_bytes`. It has no network
dependencies and does not contact third-party bandwidth-test services.

## Configure and activate the local timer

Identify the real outbound interface on the RF983 host; do not copy an example
interface without checking:

~~~sh
ip -brief link
sudoedit /etc/rf983/rf983.env
~~~

Set `RF983_NETWORK_INTERFACE` to the actual interface name (for example,
`ens3` only if that is the interface shown on this host). The host bootstrap
installs `rf983-egress.service` and `rf983-egress.timer`, but deliberately
does not enable or start them. After reviewing the setting and unit files:

~~~sh
sudo systemctl daemon-reload
sudo systemctl enable --now rf983-egress.timer
sudo systemctl start rf983-egress.service
sudo systemctl status rf983-egress.timer
sudo journalctl -u rf983-egress.service -n 20 --no-pager
~~~

The timer samples every 15 minutes. The first run records a baseline; later
runs calculate the average egress rate over the sample interval and project
that interval to 30 days. The service runs as the unprivileged `rf983`
account, reads only the selected kernel counter and writes its atomic,
mode-0600 state file under `/var/lib/rf983`. It does not need an external
network connection. The systemd unit is included in both static and effective
systemd security audits.

For a one-off manual report with an optional budget projection, run:

~~~sh
sudo -u rf983 /usr/bin/python3 ops/network_egress_monitor.py \
  --interface ens3 \
  --state-file /var/lib/rf983/network-egress-manual-state.json \
  --monthly-budget-gb 500 \
  --warning-threshold-percent 80 \
  --json
~~~

Replace `ens3` with the verified interface. The optional manual budget warning
is a projection threshold, not an automatic shutdown; it returns exit status
1 when the projected rate reaches the configured percentage.

## Interpretation and safeguards

- The TX counter includes all outbound traffic on the selected interface, not
  just RF983 audio. It may include SSH, updates, monitoring and other services.
- A 30-day projection extrapolates only the latest interval; it is not measured
  monthly usage, a provider invoice, or a quota enforcement mechanism.
- A counter decrease (such as after reboot or interface recreation) starts a
  new baseline instead of reporting a negative rate.
- A corrupt state file is an error and is not silently overwritten.
- The periodic service does not apply a bandwidth budget or shut down listeners.
- This tool cannot establish whether hosting/bandwidth is free or whether a
  provider permits the projected traffic. Verify those terms separately.

For listener-capacity arithmetic, see
[Stream egress capacity audit](STREAM-CAPACITY-AUDIT.md).
