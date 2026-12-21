# RF983 Cloud — stream egress capacity audit

The stream capacity audit estimates whether a target listener count fits within
a manually measured, sustained usable outbound bandwidth budget. It is
read-only, uses only the Python standard library and never contacts a
bandwidth-test service.

## Standalone planning check

~~~sh
python3 ops/stream_capacity_audit.py \
  --stream-bitrate-kbps 128 \
  --target-listeners 25 \
  --usable-uplink-kbps 5000 \
  --protocol-overhead-percent 5 \
  --reserve-percent 20 \
  --json
~~~

Replace the sample uplink value with a measured sustainable outbound capacity
in kbps. Do not use the advertised interface speed or an unverified hosting-plan
figure. Protocol overhead is added to each listener's stream bitrate; the
reserve percentage is withheld from usable uplink before calculating the
listener limit. Defaults are 5% overhead and 20% reserve.

The audit reports estimated egress per listener, reserved uplink, maximum safe
listener count, target egress and estimated target utilisation. It fails
closed when usable uplink is missing, and blocks when the target exceeds the
calculated safe listener limit.

## Unified readiness integration

The audit is opt-in and can be included in the local readiness report:

~~~sh
sudo python3 ops/readiness_report.py \
  --audit-stream-capacity \
  --stream-bitrate-kbps 128 \
  --stream-target-listeners 25 \
  --stream-usable-uplink-kbps 5000 \
  --json
~~~

The usable uplink argument is mandatory when this optional gate is selected.
Use the same measured value and bitrate assumptions validated for the actual
RF983 host.

## Important limits

This is a planning estimate, not a load test. It does not measure the uplink,
simulate simultaneous listener sessions, model hosting-provider monthly
traffic quotas or billing, or prove public listener connectivity and audio
decoding. Perform real concurrent-listener and long-duration public-stream
tests on the RF983-controlled host before launch. A passing estimate cannot
establish ₹0 hosting or bandwidth.
