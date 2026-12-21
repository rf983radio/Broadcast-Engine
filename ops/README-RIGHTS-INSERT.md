
## Media rights and broadcast eligibility

Run `python3 ops/media_rights.py --database /var/lib/rf983/automation.sqlite3 --registry /etc/rf983/media-rights.json --territory IN --json-out /var/tmp/rf983-rights-audit.json` before enabling new catalogue assets or issuing a production release. The fail-closed audit requires explicit, current broadcast permission for India for every enabled track and news item. It is read-only and checks supplied metadata; it does not validate contracts or provide legal clearance. See [Media rights governance](MEDIA-RIGHTS-GOVERNANCE.md).
