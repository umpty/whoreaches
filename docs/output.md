# Output

`whoreaches run --json` writes one JSON document on standard output. Fields are added and never renamed or removed within a major version. Text for people is not a contract.

| Field | |
|---|---|
| `schema` | 1 |
| `tool`, `version` | `whoreaches` and its version |
| `started` | When the run began, in UTC |
| `target` | The address that was tested |
| `changes` | Whether `--changes` was given |
| `requests` | How many requests were sent |
| `exit` | The exit code of the run, also when a signal ended it |
| `roles` | The roles of the plan, in the order of the table |
| `users` | `name`, `role` and `team` of every user. Never a token |
| `operations` | `request`, `skipped` (the reason, or null) and `cells`: for every role `plan`, `state`, `seen` and `reasons` |
| `findings` | The leaks that count |
| `accepted` | The findings that are accepted until a day, with `reason` and `until` |
| `public` | `operation`, `where` and `owner` of every marker that is public by plan |
| `changes_by_itself` | Watched reads whose answer differs between two reads before anything is written (path and kind, never a value). They do not count afterwards |
| `changed`, `may_have_changed_something_else` | Differences in watched reads outside the records of this run (path and kind, never a value), and writes that were answered while the record stayed as it was |
| `open_by_plan`, `unmarked`, `kept`, `writes_on_existing_data` | Operations that every role may use, operations that the plan calls unmarked (with `reason`), records that the plan keeps, and writes that the plan means for existing data |
| `not_tested` | One text for every reason that a cell could not be tested |
| `without_rule` | Operations of the OpenAPI file that the plan does not mention |
| `left_behind` | Records that could not be removed, with their markers |
| `notes` | Accepted findings that ended or were not found |
| `stopped` | Why the run could not go on, or null |

A cell has `state` `ok`, `less`, `untested`, `leak`, or `open` or `unmarked` where the plan decided the operation and it was not asked, the `reasons` that it was not tested, and `less`: what a role got that is less than the plan allows. `seen` is the widest kind of owner whose marker was found there: `own`, `team` or `all`.

A finding has:

| Field | |
|---|---|
| `check` | `WR1` for a marker of another user in an answer, `WR2` for a record that was changed |
| `fingerprint` | 12 characters, the same on every run. Use it in `[[accept]]` |
| `operation` | The request of the plan |
| `request` | The request that was sent first, with the saved values |
| `reader`, `role` | Who asked |
| `owners` | The users whose markers were found |
| `records_of` | Whose record was asked for |
| `where` | The places in the answer, each with a `path` such as `items[3].customer.phone`, `header x_owner` or `body`, and `found_as`: `text`, `base64` or `digits`, or `changed` for `WR2`. A key that is not a plain word is written as `{key}` |
| `status` | The status of the answer |
| `marker` | The marker that was planted by the run, or null |
| `level` | `own`, `team` or `all`: the widest kind of owner |

A finding is about one operation and one user, and holds every owner and place that was found. The text of an answer is never in the output.

`--sarif FILE` writes SARIF 2.1.0 with the two rules `WR1` and `WR2`. A result points at the line of the operation in the plan file, has the request as a logical location, and has the fingerprint as `partialFingerprints["whoreaches/v1"]`. An accepted finding is in the file with a suppression that has the reason.

`--audit FILE` appends one line for every request: the time in UTC, the target, what the request was for, the user, the method and path, and the status or the fault. No header and no body.
