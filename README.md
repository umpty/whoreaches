<img src=".github/logo.svg" width="72" height="72" alt="">

# whoreaches

Tests in your own pipeline which role of your own API sees and changes whose data, by looking at the data in the answers and not only at the status code.

Not released yet.

## Install and update

```sh
uv tool install git+https://github.com/umpty/whoreaches@release
uv tool upgrade whoreaches
```

[uv](https://docs.astral.sh/uv/) 0.14 or newer brings the right Python with it.

## Usage

A list that has the rows of others in it answers 200. So does a search that is too wide, an order with the phone number of the last customer in an extra field, and an error that names the owner. A test that looks at the status is happy with all of them.

whoreaches plants a unique marker in the data of every test user, asks every operation as every user, and searches every answer for the marker of anybody else. A finding shows the marker and the place where it was found, so it is never a guess.

Say in a file who the users are, what they own, and which role may do what with whose data:

```toml
target = "http://127.0.0.1:8000"

[user.guest]
role = "guest"
anonymous = true

[user.ann]
role = "customer"
header = "Authorization"
value = "Bearer {env:ANN_TOKEN}"

[user.bob]
role = "customer"
header = "Authorization"
value = "Bearer {env:BOB_TOKEN}"

[[seed]]
name = "order"
request = "POST /orders"
json = { items = [{ customer = { phone = "{phone}", mail = "{email}" } }], note = "{marker}" }
save = { id = "id" }
remove = "DELETE /orders/{id}"

[[op]]
request = "GET /orders/{id}"
uses = "order"
rules = { guest = "none", customer = "own" }

[[op]]
request = "GET /orders"
rules = { guest = "none", customer = "own" }
```

```sh
export ANN_TOKEN=... BOB_TOKEN=...
whoreaches run --plan access.toml
```

```
whoreaches 0.1.0, http://127.0.0.1:8000, 2 operations, 3 users, 26 requests

                  guest  customer
GET /orders/{id}  -      own
GET /orders       -      ALL!

LEAK GET /orders as ann contains the marker of bob in orders[4].items[0].customer.phone (digits), orders[4].items[0].customer.mail (text) and 1 more (status 200) [27774b7cef8b]
LEAK GET /orders as bob contains the marker of ann in orders[3].items[0].customer.phone (digits), orders[3].items[0].customer.mail (text) and 1 more (status 200) [c52ee79d57f7]
2 leaks
```

The status of both answers is 200. The marker that was planted in the data of bob is in the list of ann, in the phone number, the mail address and the note. `[27774b7cef8b]` names the finding in `[[accept]]`, and the exit code is 1.

`examples/shop.toml` is a plan for a whole small API with five users, three kinds of data and nine operations, and `tests/shop.py` is that API, with fifteen faults that can be switched on one by one:

```sh
git clone https://github.com/umpty/whoreaches
cd whoreaches
uv run python -m tests.shop --faults list-all,invoice-extra-field,patch-other &
export ANN_TOKEN=token-ann BOB_TOKEN=token-bob CLEO_TOKEN=token-cleo SAM_TOKEN=token-sam ROOT_TOKEN=token-root
uv run whoreaches run --plan examples/shop.toml --changes
```

That is 700 requests, which take about three minutes at the pace of five a second. `--dry-run` tells beforehand how many.

### The plan

Every operation says per role what is allowed:

| Rule | Means |
|---|---|
| `none` | The role gets nothing: no marker of anybody may be in the answer, its own included |
| `own` | Only the markers of the user who asks |
| `team` | The markers of users with the same `team` |
| `all` | Everything. Nothing can leak |
| `decide` | Not known yet. The operation is not tested, and the run exits 4 |

`whoreaches init api.yaml --role guest --role user --role admin > access.toml` makes a plan from an OpenAPI file, JSON or YAML, with a rule on `decide` in every cell. It writes down what the file says about signing in under `declared`, and uses that nowhere. There is no option to fill in the rules from what the API does today: a fault would become the rule. A `decide` in a user or a seed stops the run with exit 2.

`whoreaches run --openapi api.yaml` names every operation of the file that the plan does not mention.

A seed makes the data that is searched. `{marker}`, `{phone}` and `{email}` are three forms of one marker, new for every user and every run, so that a field with a format can be searched in its own form. A phone number starts with `+990`, which is no country, and a mail address ends in `@whoreaches.invalid`. `save` keeps values of the answer for the paths and the removal, from a place in the JSON like `id`, `order.id` or `rows[0].id`. `as` limits the users who make one.

An operation that has `uses` is asked once for the record of every owner, by every user. `{id}` and the other saved values are those of the owner. `{marker}` in the question is that of the owner too:

```toml
[[op]]
request = "GET /orders/search?q={marker}"
uses = "order"
rules = { guest = "none", customer = "own" }
```

An answer that repeats the question is no leak: every such operation is asked once with a marker that nobody has, and where that comes back, a marker is not counted.

An operation that writes changes a fresh record of the owner as every other user, and the owner looks afterwards. It runs only with `--changes`:

```toml
[[op]]
request = "PATCH /notes/{id}"
uses = "note"
json = { text = "{change}" }
look = "GET /notes/{id}"
rules = { guest = "none", customer = "own", support = "own", admin = "all" }
```

What is public on purpose is said per field, with a reason. A marker there is shown under `--verbose` and counts for nothing:

```toml
[[public]]
field = "[].display"
reason = "the name of the reviewer is shown under every review"
request = "GET /reviews"
```

A finding that is known can be accepted until a day. It is reported as accepted, and counts again after that day:

```toml
[[accept]]
finding = "9c9e8fdc61f7"
reason = "fixed in 2.4, see the ticket"
until = 2027-02-01
```

### What the words mean

| In the table | Means |
|---|---|
| `-`, `own`, `team`, `all` | What the plan says, and no marker beyond it was found |
| `OWN!`, `TEAM!`, `ALL!` | A marker of this kind of owner was found where the plan does not allow it |
| `less` | A role that may see or change something was refused, or answered without it. Told as a note. It does not change the exit code |
| `?` | Not tested. The reason is under the table |

| Exit code | Means |
|---|---|
| 0 | Nothing leaks, and every operation was tested for every role |
| 1 | Data reaches a role that may not see or change it |
| 2 | Wrong usage, or a plan that is refused. Nothing was sent |
| 3 | The run could not finish, or records are left behind. What is left is named |
| 4 | Something could not be tested |

With several of them, 1 goes before 3 and 3 before 4. After a signal the code is 128 plus its number, and what was found until then is printed.

Not tested is never good. It is the case when:

- a seed could not be made, or its marker was not seen by anybody who may see it. A search index that lags is waited for, up to `wait` seconds;
- nothing showed that the credentials of a user are accepted: no record was made by them and no marker of the data was seen by them. A token that is wrong looks like that;
- the answer is 404 for everything, or the server limits the rate;
- an answer is a redirect, a 5xx, a 400 or anything else that decides nothing;
- the owner could not look at a record that was changed, or no role was seen changing anything, so that a change could not be noticed;
- nobody else has data that could reach a role, so that its `own` or `team` rule could not be tried;
- the plan says `decide`, or has no rule for an operation of the OpenAPI file;
- a write is in the plan and `--changes` was not given.

A leak in the table is shown once for every user and operation, with all the owners and places that were found. `--json` has them all.

### What it may reach

- Only this machine. Every address that the name of the target stands for has to be a loopback address. The name is looked up once, and only the address that was checked is connected to.
- Another host has to be named in the plan, with who agreed and until when, at most a year ahead. The day is looked at again before every request:

  ```toml
  target = "https://staging.example.com"

  [agreement]
  host = "staging.example.com"
  by = "Kim Jansen, operations"
  until = 2027-03-31
  ```

- Redirects are never followed. A certificate is always checked; `ca` names a file with the certificate of your own authority.
- A local port that is forwarded to another machine looks like this machine. Do not point it at one that is not yours.
- At most 5 requests a second, in all, and a 429 or 503 slows it further. Ten failures in a row stop the run.
- Every request names `whoreaches` and its version, and `contact` in the plan is sent as `From`.

### What it does to your data

Use a test environment. A run makes records with the seeds, one for every user that the seed names, and removes them again with `remove`. Nothing else is written without `--changes`. With it, an operation that writes is tried on fresh records that the run made for it, one for every pair of users, and each is removed afterwards. A real record is never named in a request. No answer is printed or kept: of an answer only the values that `save` names go in the journal, and a report has paths, names of users, and the markers that the run made. In a path a key is shown when it is a plain word, letters and underscores with at most two digits at the end. Any other key is written as `{key}`, so that ids, addresses and tokens used as keys stay out.

Every record is written down in a journal before the next step, in `$XDG_STATE_HOME/whoreaches`, readable by the owner only. A run that is stopped by a signal removes what it made and still reports. After `kill -9` or a power cut, the next `run` is refused until the records are removed:

```sh
whoreaches clean --plan access.toml
```

A record whose answer never arrived has no id. `clean` names its marker, so that it can be found in the data.

Tokens come from the environment and are never in the plan, in the options, in a report, in the journal or in the audit file. `--audit FILE` adds a line for every request, with the time, user, method and path, and never a body.

### What it does not find

GraphQL and gRPC, endpoints that are not in the plan, other weaknesses, and a field that a role may not see in its own record. A marker that the application changes on the way in, such as a phone number that is stored with other digits, is not found: look at the marker kinds in the finding. A leak that depends on data that the seeds do not make is not found either, and the table shows what was tested.

## Configuration

| Key | Default | |
|---|---|---|
| `target` | | `http://` or `https://`, a host, and if needed a port and a path before every request. `--target` goes before it |
| `rate` | 5 | Requests a second, 0.1 to 5 |
| `timeout` | 10 | Seconds for a complete answer, 1 to 60 |
| `wait` | 5 | Seconds to wait until a marker is seen, also per operation. 0 to 60 |
| `contact` | | Sent as `From` in every request |
| `ca` | | A file with the certificate of your own authority. A Windows path goes between single quotes |
| `agreement` | | See above |
| `user.<name>` | | `role`, `team`, and `header` with `value`, or `anonymous` set to `true`. `value` has to take the secret from `{env:NAME}` and be at least 8 characters |
| `seed` | | `name`, `request`, `json` or `body`, `headers`, `save`, `remove`, `as`, `remove_as` |
| `op` | | `request`, `rules` (one for every role), `uses`, `json`, `body`, `headers`, `look`, `wait`, `declared` |
| `public` | | `field`, `reason`, `request` |
| `accept` | | `finding`, `reason`, `until` |

`{env:NAME}` goes in a header and in a value. The other placeholders are `{marker}`, `{phone}`, `{email}`, `{user}`, `{change}` in a write, and the names of `save`. In a path and a form a value is escaped, and a value of an answer that has a line break is not used.

| Option of `run` | |
|---|---|
| `--plan FILE` | The plan |
| `--target URL` | Another address than the one in the plan |
| `--openapi FILE` | Name the operations of the file that have no rule |
| `--changes` | Also run the operations that write |
| `--json` | One JSON document on standard output |
| `--sarif FILE` | SARIF 2.1.0 in a file, readable by the owner only |
| `--audit FILE` | Every request, in a file, readable by the owner only |
| `--dry-run` | Show what would be sent. Nothing is sent and no name is looked up |
| `--quiet` | Leaks and what is not tested, on standard error, and nothing else |
| `--verbose` | Also the fields that are public by plan |

| Option of `init` | |
|---|---|
| `--role NAME` | A role of the API, as often as needed. `guest` is anonymous and every other role gets two users. Without it: guest, user and admin |
| `--target URL` | The address to write in the plan. `http://127.0.0.1:8000` without it |

`whoreaches clean` takes `--plan` and `--target`, like `run`.

`--json` and the fields of the SARIF file are described in [docs/output.md](docs/output.md).

## Development

```sh
make check
```

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE)
