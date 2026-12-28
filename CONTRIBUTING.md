# Contributing

This project follows the [umpty handbook](https://github.com/umpty/handbook). Read `process.md` there before the first change.

```sh
make check
```

runs the lint, tests and audit of CI. `make fmt` formats. A change is ready when `make check` passes.

## Requirements

- [uv](https://docs.astral.sh/uv/) 0.14 or newer
- make and jq
- `make setup` installs the rest
- Docker, only for `make prove`

## Layout

- `src/whoreaches/` has one module for each step: `plan` (the file), `scope` and `wire` (what may be reached, and how), `marks` (the markers and the search for them), `engine` and `writes` (the judgement), `records` (the journal), `report`, `openapi` and `cli`.
- `tests/shop.py` is the small API that the tests run against. Its fifteen faults are switched on by name, and every one has a repair. `tests/expected.py` says where each of them has to be found.
- `tests/servers.py` answers with exactly what a test wants, byte for byte. `tests/harness.py` runs the whole program in this process at any pace, and `tests/program.py` runs the installed script.

## Tests

`make test` runs them at 90 percent of the lines and branches. A run against the whole plan of the shop takes about 140 seconds at the pace that the program keeps to, so the tests of the faults run in this process at a pace of their own, and only the tests of the command line use the real one.

`make prove` installs the built wheel in a container, runs it at the real pace against the faulty and the repaired shop, and checks that every fault is found, nothing else is, and the shop holds what it held before. It takes about six minutes and runs weekly at GitHub. `make bench` measures the budgets of `docs/brief.md`.

A new check comes with a fault in the shop that it finds and a repair that it leaves alone. A safety check is never loosened without a test that shows what it still catches.
