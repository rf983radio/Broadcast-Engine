# RF983 playout decision provenance

The local playout status file now includes a bounded `decision_reason` field
for the current item. This records the scheduler's human-readable reason for
selecting the item, for example:

- scheduled playlist rotation
- failover playlist rotation
- scheduled Malayalam news
- fallback audio

The field is diagnostic metadata only. It does not change scheduling, media
selection, queue order, programme priority, news pre-emption, or publisher
behaviour.

Operator Studio displays the reason alongside the current item so an operator
can distinguish normal rotation from continuity playlist failover. The field
is deliberately limited to 160 characters and rejects control characters.
It contains no media path, source URL, credential, or filesystem location.

The public listener API does not expose this operator diagnostic. Existing
status readers remain compatible because the field is additive and optional.

## Validation

Runtime status tests cover persistence, read-back, the failover reason, and
rejection of overlong or control-character input. The backup policy audit test
also captures its reference clock after archive creation to avoid a
sub-second test-order race being misclassified as a future-dated archive.

This is software-level evidence only; it does not certify a deployed host or
live stream.
