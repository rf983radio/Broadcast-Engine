# RF983 RADIO — Part 3 Cloud Readiness

Status: Planning baseline; not a deployment or production-readiness claim.

## Objective

Prepare a zero-budget cloud operating model for RF983 RADIO: one station, one continuous broadcast stream, and one public player. The website and Broadcast Engine remain separate repositories and deployable components.

## Current verified baseline

As of this document's creation, the official repositories have only an initial commit and a `main` branch:

- Website: https://github.com/rf983radio/RF983-Radio
- Broadcast Engine: https://github.com/rf983radio/Broadcast-Engine

The application source, runtime, build commands, media storage model, and stream protocol have not yet been established from repository contents. Therefore no provider-specific deployment manifests are added at this stage.

## Candidate zero-cost architecture

1. **Website:** static hosting, with Cloudflare Pages as a candidate if the recovered website can be built as static assets.
2. **Broadcast Engine:** a continuously running Linux VM, with Oracle Cloud Infrastructure Always Free as a candidate subject to account eligibility, regional capacity, current terms, and idle-resource policies.
3. **Audio delivery:** one stream endpoint served by the Broadcast Engine or its verified streaming component. Do not introduce a second public stream.
4. **Metadata:** a small health/now-playing interface exposed by the engine, using the interface established in Parts 1 and 2.
5. **Monitoring:** external HTTP/stream checks plus host-level service and resource monitoring, using free options only after verifying their limits.

This is a candidate design, not a provider commitment. Re-evaluate it against actual application requirements and current provider terms before deployment.

## Zero-cost acceptance rules

- No paid plan, trial-dependent service, paid add-on, or mandatory payment method that can incur charges.
- Confirm free-tier eligibility and regional availability before provisioning.
- Set billing alerts or spending limits where available; these do not replace the requirement to avoid paid resources.
- Do not rely on trial credits as the long-term operating budget.
- Document free-tier CPU, RAM, disk, bandwidth, egress, and inactivity limits.
- If a provider cannot guarantee an adequate free allocation, mark it as a blocker rather than silently selecting a paid alternative.

## Deployment prerequisites

Do not create final deployment files until Parts 1 and 2 establish:

- Runtime and supported operating-system version.
- Build and start commands.
- Required ports and protocols.
- Audio stream format, bitrate, and endpoint.
- Persistent media and configuration paths.
- Database or state requirements, if any.
- Health-check endpoint and expected response.
- Secret and environment-variable names.
- Graceful shutdown and restart behaviour.
- Resource requirements under realistic listener load.

## Security baseline

- Keep credentials out of Git.
- Use environment variables or provider secret storage for secrets.
- Use least-privilege operator and deployment credentials.
- Restrict administrative interfaces; do not expose them publicly without authentication and transport security.
- Expose only required public ports.
- Use HTTPS for website and metadata endpoints.
- Keep system packages and application dependencies maintained.
- Avoid logging tokens, passwords, or private listener information.

## Reliability and operations plan

Before launch, implement and test:

- Automatic service startup after VM reboot.
- Process restart on unexpected failure, with bounded restart behaviour.
- Health checks for both the application and the actual audio stream.
- Logs with rotation and useful timestamps.
- Disk-space and memory monitoring.
- Backup and restore procedures for configuration and media indexes.
- A documented manual recovery procedure.
- A way to verify that only one broadcast pipeline is active.

A process being marked "running" is not proof that listeners can hear valid audio. Stream checks must verify the actual stream response and, where feasible, decode/playback continuity.

## Validation plan

1. Build and deploy the website using the verified Part 1 build.
2. Deploy the engine using the verified Part 2 runtime.
3. Confirm one public stream URL and one player source.
4. Verify TLS, metadata, and health endpoints.
5. Test reboot and process-crash recovery.
6. Run a sustained broadcast test and record duration, interruptions, and recovery times.
7. Test representative concurrent listeners and record bitrate, egress, CPU, RAM, and network use.
8. Verify backups by restoring to a clean environment.
9. Review provider usage policies and free-tier limits.
10. Publish a readiness report with evidence and unresolved risks.

## Status tracking

| Work item | Status |
|---|---|
| Repository baseline checked | Complete — both repos currently contain only initial README commits |
| Candidate architecture documented | Complete — provisional |
| Provider eligibility and region confirmed | Not started |
| Application runtime and resource profile known | Blocked on Parts 1 and 2 |
| Deployment manifests | Not started — intentionally deferred |
| Secrets and TLS configuration | Not started |
| Monitoring and recovery implementation | Not started |
| Sustained stream and load tests | Not started |
| Production-readiness decision | Not started |

## Decision gate

Do not call RF983 RADIO cloud-deployed or production-ready until the actual website and Broadcast Engine have been deployed, the single-stream path has been verified, recovery and sustained-playback tests have passed, and the zero-cost constraints have been checked against the live provider account and current terms.
