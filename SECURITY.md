# Security and trust boundaries

Quantum Leap Core 0.2 is experimental, not independently audited, and does
not claim production or Internet-facing security.

Core runs as the installing user. Treat that UID and its filesystem as trusted.
Its private state must be owner-only and its parent directories user-controlled.
The local QCS site is read-only, serves only its generated site root, and
accepts one pinned client on explicitly configured IPv4 or IPv6 loopback, explicitly using suite 2.
QCS and the transport retain their own security assumptions.

Core never changes global sysctls, routes, firewalls, NIC configuration,
cryptographic algorithms, peer pins, or protocol limits during calibration.
It does not collect external telemetry. Installation downloads executable
source from pinned upstream commits and PyPI dependencies; review these and
your package source configuration. No signed update or full transitive hash
lock is implemented.

The local probe is bounded and not a substitute for WAN qualification.
The generated HTML is a local diagnostic snapshot, not a privileged web API.
There are no remotely callable tuning or administration endpoints.
Private keys are not encrypted at rest by Core; protect backups and the host.

Report non-sensitive issues through the repository. Contact the maintainer
privately for vulnerabilities; do not post private keys, captures, or secrets
in public issues. A formal private advisory channel has not been configured.
