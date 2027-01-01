# Brief

| Field | Value |
|---|---|
| Size | tool |
| Blueprint | [security-tool.md](https://github.com/umpty/handbook/blob/main/blueprints/security-tool.md) and [cli.md](https://github.com/umpty/handbook/blob/main/blueprints/cli.md) |
| Stack | python |
| Owner | ssl |

## Problem

An API has roles, and every role may see and change some data of some users. The usual test sends every operation as every role and looks at the status code. That finds a missing check. It does not find a list that has the rows of others in it, a search that is too wide, an extra field with the phone number of somebody else, an error message with a mail address, or a cache that gives the answer of one user to the next. In all of those the status is right.

## Users

Developers of an API, on their own machine and in their pipeline, with a test environment that they can fill and empty. They know their roles and their data. They do not need to know how a leak is found.

## Prior art

Run on 2026-12-28 in containers, against the API in `tests/shop.py` with all faults on (a list that shows every order, a wide search, an extra field, an error message with the owner, an order that anybody may read, and others). Versions are those of the day.

| Tool | Used or read | Gets right | Gets wrong | We take |
|---|---|---|---|---|
| api-auth-matrix (main of 2026-12-01, MIT) | Used | The closest: OpenAPI in, a table of operations by role, a policy file, an operation without a rule is named | By status only. `GET /orders` is 200 for every role and so it is good, while the answer of ann holds the orders of bob. A delete on a record that does not exist is 404 for every role and is shown as refused, so it says "denied" about what was never tried. Records have to exist beforehand, with ids in the file. A few weeks old, no release | The table, the OpenAPI input, the operation without a rule |
| Hadrian 1.0.0 (Apache-2.0) | Used | Roles in a file, REST, GraphQL and gRPC, a request log | Run twice against the shop: it loaded no templates with the layout of its own documents and found nothing. Its reading template goes by the status and is marked as needing a language model to sort the results. It also writes and deletes to find out | The idea of making, attacking and looking |
| AuthScope 1.5.0 (MIT) | Read, its own documentation. Not run | Objects that exist and an expected policy; the id and fields of the owner compared with those in the answer; BOLA, BFLA, BOPLA, tenants; OpenAPI and Postman; reports and pytest; read-only by default; "needs review" for a 200 it cannot place | Needs ids of existing objects and a policy for each endpoint; a marker anywhere in a list, search, error, header or cache is not what it looks for | The idea of "needs review" |
| Burp extensions for roles (AuthMatrix and others) | Read, the manuals | Good for clicking through a site in Burp | By hand, needs Burp | |
| authz0 | Read | URLs and roles from a HAR file | Last release 2022, by status | |
| Schemathesis | Read | Finds errors from the description | Does not know roles | |

## What makes this one worth using

It plants a unique marker in the data of every test user and then searches every answer, to every other user, for it. So a leak shows where the status is right: in a list, a search, an extra field, an error text, a header, a cache. A finding shows the marker and the place, so it is never a guess. What is public on purpose is named in the plan with a reason. What could not be tested is named, with an exit code of its own, and is never counted as good.

## Stack

Python: the users are developers and the work is glue ([stack.md](https://github.com/umpty/handbook/blob/main/stack.md), steps 2 and 4). One dependency for HTTP, `h11`, and one to read OpenAPI files in YAML, `PyYAML` with `safe_load`. `httpx` was left out: the address that was checked has to be the address that is connected to, and `h11` leaves the connection to us.

## Scope

- `whoreaches run` with a plan in a TOML file: users, what each owns (seeds), and per operation and role none, own, team or all.
- Markers in three forms (text, mail, phone) and the search in plain text, uppercase, URL encoded, digits only and base64 at every alignment, in headers, keys and values.
- Lists, search with the marker in the question (an answer that repeats the question is not a leak), errors, caches (asked in both orders), lag of an index (waited for).
- Operations that write, with `--changes`, on fresh records of the run: another role changes, the owner looks.
- `init` from an OpenAPI file, every rule on `decide`; `--openapi` names operations without a rule.
- Text, JSON and SARIF; accepted findings with an end date; fields that are public on purpose.
- `clean` for the records of a run that was killed.

## Non goals

- GraphQL and gRPC, finding endpoints, other weaknesses, a browser, load tests.
- Making a plan from what the API does today. There is no option for it.
- Logging in. Tokens come from the environment.
- Fields that a role must not see in its own record (API3 without a second user).

## Updates

`uv tool install` and `uv tool upgrade` from the `release` branch. The journal of records (below) is the only state. The keys of the plan, the exit codes and the fields of the JSON document are public interface.

## Budgets

| Budget | Target | Measured | By |
|---|---|---|---|
| Start, median of `--version` | under 200 ms | 95 ms | `make bench` |
| Requests | at most 5 a second, always | | the server's own log, in `tests/test_cli.py` |
| Judging an answer of 1 MiB with 50 markers | under 1 s | 337 ms | `make bench` |
| The plan of the shop (9 operations, 6 users) | the number that `--dry-run` says, at the pace | 719 requests, as said | `make prove` |

Measured on 2026-12-28 on a GitHub worker with Linux, in the weekly workflow `prove`.

## Entry points

| Input | Defended against |
|---|---|
| Arguments | Parsed into types first. No prefix matching. There is no option that widens what may be reached, and no option that fills in rules |
| The plan | Up to 1 MiB. Every key is checked and an unknown key is refused. A request is a method and a path that starts with `/`; `Host`, `Content-Length` and the like cannot be set. A token has to come from the environment. A value that is `decide` in a user or a seed stops the run |
| The target | Looked up once. Every address has to be loopback, or the plan names the host, who agreed and an end date within a year, which is looked at again before every request. Connections go to the address that was checked. Proxies of the environment are not used. Redirects are not followed |
| The environment | Only the variables that the plan names. Their values are hidden in all output |
| Answers | Up to 1 MiB of body and 64 KiB of head, one deadline for the whole answer. Parsed by `h11` and `json`, without recursion. A saved value is escaped in a path and refused in a header |
| Text from answers in the output | Never. Only paths, where key names that are not plain words are written as `{key}`, and the markers that the run made itself |
| The journal | In the state directory, readable by the owner only, written before the next step. Holds names of seeds and saved ids and markers, no tokens and no answers |
| Signals | The first one is seen at the next request, the records are removed, and what was found is printed. A second one ends the removing, and what is left is named |

Out of scope: a port on this machine that is forwarded to another one, a server that knows when it is tested, and what an application does with a record after it answered.

## Choices

- **A removal is proved at its own address.** The very address that is removed is read first as the same user, and has to hold the record with the saved id, with our mark where the seed put it. Otherwise the record stays and is named.
- **Seeds are the only way to make data.** The plan names what is made and how it is removed, so nothing runs that the user did not write.
- **Own records only.** A write is tried on records that the run made for it, one for every pair of users, and removed again. The address of every request that writes names a record that the run made, a list of them is agreed to before `--changes` sends, watched reads are compared before and after, and a write that is accepted while its record stays as it was stops that operation.
- **A marker has to be seen first.** Before a cell counts, somebody who may see the marker has to see it, with a wait for an index that lags. Otherwise the cell is not tested.
- **A control marker finds echoes.** An operation that has the marker in the question is asked once with a marker that nobody owns. Where that comes back, it is the answer repeating the question.
- **An unusual refusal is a refusal.** 401, 403 and 404 all count. A 200 with an error text counts when no marker is in it.
- **Less than the plan is a note.** A role that gets less than the plan allows is not a leak, and does not change the exit code.
- **A request that writes is never sent again** after a 429 or 503, because the answer does not say that nothing happened.

## Deviations

- **No shell completions and no manual page.** `uv tool install` has no place for them.
- **SARIF points at the operation in the plan**, as a physical location in the plan file and a logical location with the request.
- **No contact address in the requests by default.** They go to the application of the user. The plan can set `contact`, which is sent in `From`.
- **A run cannot be resumed.** A run of the example takes about two minutes. A killed run leaves a journal, and `clean` removes what is in it.

## Done

- The 15 faults of the shop are found, each alone, and the repaired shop has no finding, with every cell tested.
- A wrong token, a 404 for everything, a rate limit, a redirect and a server that does not answer are never "fine".
- After a full run, when stopped halfway and after `kill -9` and `clean`, the shop holds the records that it held before, and no value of them is in any output.
- Counted at the server: never more than 5 requests a second, and nothing but GET without `--changes` and an agreement to the list of writes, and nothing at all without an agreement.
- A host that is not this machine is refused without a valid agreement, and no redirect is followed.
- Marked tokens show up in no output.
- Every option, exit code, key and JSON field is documented and tested.
