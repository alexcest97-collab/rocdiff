# Contributing to rocdiff

Thank you for helping improve rocdiff.

## Before you start

- Search existing issues before opening a new one.
- For bugs, include the rocdiff version, Python version, operating system,
  command line, expected result, and actual result.
- **Never attach a real private crate, snapshot, or report.** Create a small
  synthetic crate with invented names and data that reproduces the issue.
- Do not include credentials, personal data, unpublished research data, or
  copyrighted payload files in issues, tests, or examples.

## Development setup

rocdiff supports Python 3.11 and newer and has no runtime dependencies.

```console
git clone <repository-url>
cd rocdiff
PYTHONPATH=src python -m unittest discover -s tests -v
```

## Making changes

- Keep the runtime standard-library only unless there is a strong reason to
  add a dependency and it has been discussed in an issue first.
- Preserve the local-only privacy model: no telemetry, no network fetching,
  and no extraction of archives to disk.
- Add or update tests for behavior changes, including error cases.
- Update the README and changelog when user-visible behavior changes.
- Keep examples and fixtures synthetic and original.

## Pull requests

Explain the problem, the change, and how you tested it. Small, focused pull
requests are easier to review than broad refactors mixed with behavior changes.
