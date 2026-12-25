# Private launch-evidence bundle sealing

The launch acceptance reports are operational evidence. This tool adds a separate
integrity seal so an operator can detect later edits, substitutions, missing
files or use of a different signing key.

It uses Python's standard-library HMAC-SHA256. No network service, package,
hosted key vault or external account is required.

## 1. Create and protect a key

Create a random 32-byte key on an RF983-controlled operator machine. Keep it
outside the evidence directory and outside Git. Prefer keeping the verification
copy offline or on separate owner-controlled removable storage.

```sh
umask 077
mkdir -p /etc/rf983/keys
dd if=/dev/urandom of=/etc/rf983/keys/launch-evidence.key bs=32 count=1 status=none
chmod 600 /etc/rf983/keys/launch-evidence.key
```

The tool requires a regular key file owned by the current operator, with no
group/other permissions, and 32–4096 bytes. Never paste, print, commit, upload
or include the key in an evidence archive. If the key is lost, the old seal
cannot be verified. If it is exposed, generate a new key and reseal a fresh
evidence bundle after investigating the exposure.

## 2. Seal the final private evidence bundle

Run only after all evidence producers have finished and the report files are
stable. Use the exact files intended for the release decision; the tool does
not guess which reports are required.

```sh
umask 077
python3 ops/evidence_bundle_seal.py seal \
  --root /var/lib/rf983/acceptance/launch-2026-12-26 \
  --key /etc/rf983/keys/launch-evidence.key \
  --artifact website-deployment.json \
  --artifact public-website.json \
  --artifact public-api.json \
  --artifact public-content.json \
  --artifact operational-acceptance.json \
  --artifact extended-stream/stream-soak.json \
  --artifact extended-stream/listener-smoke.json \
  --artifact extended-stream/audio-decode.json
```

The example names are illustrative. Use the actual artifact names emitted by
the checked-out release tools. The manifest is written as
`evidence-seal.json` in the evidence root, atomically and with owner-only
permissions. It contains relative artifact names, byte counts, SHA-256 digests,
a UTC timestamp and an HMAC signature; it contains no report contents or
secrets.

## 3. Verify before the release decision

Verify using the same trusted key (or a separately protected verification
copy), then run the ordinary semantic/freshness launch gates:

```sh
python3 ops/evidence_bundle_seal.py verify \
  --root /var/lib/rf983/acceptance/launch-2026-12-26 \
  --key /etc/rf983/keys/launch-evidence.key
python3 ops/launch_day_gate.py --help
```

A `VERIFIED` result means the listed files match the signed manifest and the
manifest signature matches the supplied key. Any missing, changed, symlinked,
non-regular, oversized or malformed artifact fails closed.

## Security boundary

- HMAC proves integrity relative to possession of the secret key; it does not
  identify a human signer or prove that the underlying report is truthful.
- Keep the key separate from the evidence directory. If an attacker can change
  both the bundle and access the signing key, they can create a new valid seal.
- The tool does not replace freshness, schema, required-artifact, endpoint,
  deployed-revision, rights, editorial or human-authorization checks.
- It does not itself trigger or authorize launch. Run the existing semantic
  gates and obtain the required human release approvals after verification.
- The file reader rejects symlinks and checks file identity/size/timestamps
  before and after hashing. As with ordinary local filesystem tools, this is
  not protection against a privileged attacker able to alter the host kernel
  or storage underneath the process.
- No live endpoint is contacted, no service is changed and no broadcast starts.

## Automated tests

```sh
python -m unittest ops.tests.test_evidence_bundle_seal -v
```

Tests use temporary directories and synthetic reports; they do not read
production evidence or require a real signing key.
