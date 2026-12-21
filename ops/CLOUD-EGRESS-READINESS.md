# RF983 Cloud — combined egress readiness gate

This read-only gate brings two existing local evidence sources into one
operator report: the Linux interface TX-counter sampler and the listener
capacity estimator. It does not install services, alter state, or contact
external systems.

## Collect two egress samples first

The monitor stores its sample atomically. Run it twice on the same interface,
as the same service identity, with a reasonable interval between samples:

~~~sh
sudo python3 ops/network_egress_monitor.py --interface eth0 \
  --state-file /var/lib/rf983/network-egress-state.json --json
# Wait for a representative interval, then run the same command again.
~~~

Use the actual outbound interface from `ip -brief link`; do not assume it is
`eth0`. A first sample is only a baseline. A reboot/interface counter reset
also requires a fresh second sample.

## Run the combined gate

~~~sh
sudo python3 ops/cloud_egress_readiness.py \
  --interface eth0 \
  --state-file /var/lib/rf983/network-egress-state.json \
  --usable-uplink-kbps 5000 \
  --stream-bitrate-kbps 128 \
  --target-listeners 25 \
  --protocol-overhead-percent 5 \
  --reserve-percent 20 \
  --json
~~~

Replace the example uplink value with an operator-measured sustained usable
outbound capacity. Nominal NIC speed, a provider's advertised maximum, or an
unverified estimate is not sufficient. The report blocks if the counter
measurement is only a baseline, has reset, exceeds the configured sample
window (15 minutes by default), or if the capacity estimate cannot support the
target listener count.

## Interpretation and limitations

- The interface counter includes all outbound traffic, not only RF983 audio.
- The capacity estimate uses the supplied usable-uplink value and configured
  stream bitrate, protocol overhead and reserve. It does not infer uplink
  capacity from the interface counter.
- The combined result is local operational evidence, not a concurrent-listener
  load test, provider quota/billing verification, public audio decode, uptime
  certification or proof that hosting is free.
- This command is read-only. It does not update the egress state file; continue
  sampling with `network_egress_monitor.py`.
