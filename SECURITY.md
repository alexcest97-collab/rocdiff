# Security Policy

## Supported versions

| Version | Supported |
| --- | --- |
| 0.1.x | Yes |

## Reporting a vulnerability

Please report suspected vulnerabilities privately to the maintainers through
the repository's private security reporting channel, if available. Do not open
a public issue containing exploit details, credentials, personal data, or a
real private crate.

Include:

- the affected rocdiff version;
- a synthetic reproduction case;
- the impact you believe the issue has;
- any suggested mitigation.

rocdiff is designed to process crates locally, avoid network access, reject
unsafe archive paths, and read zip archives without extracting them. Reports
that demonstrate a bypass of those properties are especially welcome.
