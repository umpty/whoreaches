<img src=".github/logo.svg" width="72" height="72" alt="">

# whoreaches

Tests in your own pipeline which role of your own API sees and changes whose data, by looking at the data in the answers and not only at the status code.

## Install and update

```sh
uv tool install git+https://github.com/umpty/whoreaches@release
uv tool upgrade whoreaches
```

[uv](https://docs.astral.sh/uv/) 0.14 or newer brings the right Python with it.

## Usage

A list that has the rows of others in it answers 200. So does a search that is too wide, an order with the phone number of the last customer in an extra field, and an error that names the owner. A test that looks at the status is happy with all of them.

whoreaches plants a unique marker in the data of every test user, asks every operation as every user, and searches every answer for the marker of anybody else. A finding shows the marker and the place where it was found, so it is never a guess.

Use test users and a test system. An API can change something other than what is asked, and a tool that only looks at the address cannot see that.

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
watch = true
rules = { guest = "none", customer = "own" }
```

```sh
export ANN_TOKEN=... BOB_TOKEN=...
whoreaches agree --plan access.toml
whoreaches run --plan access.toml
```

`agree` shows every request that writes, here the records that the seed makes and removes for ann and bob, and agrees to exactly that list. Without it a run sends no request that writes and makes nothing, and names the operations that stay not tested because of it. `run --dry-run` shows the list first, without agreeing to it.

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
uv run whoreaches agree --plan examples/shop.toml
uv run whoreaches run --plan examples/shop.toml --changes
```

That is about 720 requests, which take about three minutes at the pace of five a second. `--dry-run` tells beforehand how many.

### The plan

Every operation says per role what is allowed:

| Rule | Means |
|---|---|
| `none` | The role gets nothing: no marker of anybody may be in the answer, its own included |
| `own` | Only the markers of the user who asks |
| `team` | The markers of users with the same `team` |
| `all` | Everything. Nothing can leak |
| `decide` | Not known yet. The operation is not tested, and the run exits 4 |

`whoreaches init api.yaml --role guest --role user --role admin > access.toml` makes a plan from an OpenAPI file, JSON or YAML, with a rule on `decide` in every cell. It writes down what the file says about signing in under `declared`, and uses that nowhere. There is no option to fill in the rules from what the API does today: a fault would become the rule. `init` asks beforehand, with `status = "decide"` in a seed, when the description does not say 201 for a new record. It says on standard error, line by line, what is still to decide, and which paths of the file it could not read (a `$ref` to another file). The paths of `servers` go in the default `--target`. A `decide` in a user or a seed stops the run with exit 2, and in an operation it gives exit 4.

`whoreaches run --openapi api.yaml` names every operation of the file that the plan does not mention. What a seed makes or removes is covered by the seed.

A seed makes the data that is searched. `{marker}`, `{phone}` and `{email}` are three forms of one marker, new for every user and every run, so that a field with a format can be searched in its own form. A phone number starts with `+990`, which is no country, and a mail address ends in `@whoreaches.invalid`. `save` keeps values of the answer for the paths and the removal, from a place in the JSON like `id`, `order.id` or `rows[0].id`. `as` limits the users who make one. `remove` is needed, and its path (before a `?`), like that of every request that changes or removes something, has to hold a value that the seed saved, such as `{id}`: a plan cannot name a record that the run did not make. Where the API has no way to remove, say `remove = "none"` and `kept = "the reason"`: what it makes is named under the table as kept, by the plan, and does not change the exit code. A seed has to be answered with 201. When your API answers a new record with another status, say `status = 200` in the seed; any other 2xx is not taken for a new record, and it is named, not removed, because it may be one that was there.

An operation that has `uses` is asked once for the record of every owner, by every user. `{id}` and the other saved values are those of the owner. `{marker}` in the question is that of the owner too:

```toml
[[op]]
request = "GET /orders/search?q={marker}"
uses = "order"
rules = { guest = "none", customer = "own" }
```

An answer that repeats the question is no leak: every such operation is asked once with a marker that nobody has, and where that comes back, a marker is not counted.

Writing is held in three layers.

Before: a run without agreement only reads, and makes nothing. The records that the seeds make and remove are first in the list, with the users they are made for, and every other request that writes is listed by the program, with the method, the address, the users who send it, and what it is expected to touch: `touches only a record of this run` only when its address holds the id of a record that this run made, otherwise `can change something that exists`. `whoreaches agree --plan access.toml` shows that list and agrees to exactly it. `run --changes` sends nothing else, and refuses to start, with exit 2, while the list is not agreed to. A changed plan has a changed list and needs a new agreement. `--dry-run` shows the same list. Every request that changes or removes something is also checked just before it is sent: its address has to name a value that this run made under the address of its seed, such as `/orders/{id}`, `/orders/{id}.json` or `/orders/{id}:cancel`, and every other one is refused, however the plan was written. An operation that means to change what exists says why with `existing = "the reason"`, and the list and the report show it.

Around: with `--changes`, every read that says `watch = true` is read as every user before the first record is made, and again after the last one is removed. What already differs between two reads before anything is written is named once as changing by itself and does not count afterwards. Every other difference outside the records of this run is named, by path and never with a value, and the exit code is 5. A write cannot be called fine while no read is watched: it is not tested.

After each write: an answer 2xx to a user who may not write, while the record that was asked for stays as it was, means that something else may have been changed. No more of that operation is sent, it is named, it is not tested, and the exit code is 5.

In a pipeline, keep the agreed list in the repository: a person makes it with `whoreaches agree --plan access.toml --file agreed.txt` and commits it, and the pipeline runs `whoreaches run --plan access.toml --agreed agreed.txt`, which only compares and refuses, with the lines that differ, when the writes are other ones. The file holds everything the agreement covers: the target, every request with its content and users, which field of an answer each id comes from, and how a write is looked at, so a change of any of them is refused. Watched reads are matched by the id of a record, never by its place in a list, every difference is counted, and what is not shown is told as a number.

That is all that is promised. A write that ignores its address and changes something that no watched read shows is not seen.

A `POST` operation that makes records of its own is named under left behind after it ran, because only seeds are removed. Say `makes_nothing = true` in it when it makes none.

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

Rules that need no marker are decided without one. An operation that every role may use (`all` for all) is not asked, and is told as open to everybody, by the plan. A role with rule `none` that is refused with 401 or 403 where a role that may was answered is decided. An operation whose answers hold none of the data of the seeds says `unmarked = "the reason"`, is not asked, and shows as `unmarked`. None of these makes the run not tested, and each stands in every form of output, also `--quiet` and `--json` (the states `open` and `unmarked`), as decided by the plan and never as tested. `examples/ordinary.toml` is a plan for an ordinary API that comes out at exit 0, and `whoreaches run --plan examples/ordinary.toml --openapi examples/ordinary.json` does too: the requests that a seed makes and removes need no operation.

An answer of 200 with content and without a marker, to a role that may get nothing there, decides nothing by itself: it may be the data of somebody else that the seeds did not make. The cell is not tested, unless the answer is empty or the plan says that it is known:

```toml
[[known]]
request = "GET /orders/{id}"
reason = "an order of somebody else answers 200 with an error text"
```

A finding that is known can be accepted until the end of a day. The fingerprint holds the user, the operation, the places and the owners that were reached, so a finding that grows is a new one, and counts again. An accepted finding is reported as accepted, and counts again after that day:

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
| `less` | A role that may see or change something was refused, or answered without it. Told under the table as `less:`. It does not change the exit code |
| `?` | Not tested. The reason is under the table |

| Exit code | Means |
|---|---|
| 0 | Nothing leaks, and every operation was tested, or decided by the plan, for every role |
| 1 | Data reaches a role that may not see or change it |
| 2 | Wrong usage, or a plan that is refused. Nothing was sent |
| 3 | The run could not finish, or records are left behind. What is left is named |
| 4 | Something could not be tested |
| 5 | Existing data differs after the run, or a write may have changed something else |

With several of them, 1 goes before 5, 5 before 3 and 3 before 4. After a signal the code is 128 plus its number, and what was found until then is printed.

Not tested is never good. It is the case when:

- a seed could not be made, or its marker was not seen by anybody who may see it. A search index that lags is waited for, up to `wait` seconds. A marker that is only the question coming back does not count as seen;
- a list was not read further than its first page, because pages are not followed: a role of which no user saw anything that it may see in a list is not tested, and an answer of more than 1 MiB is not read at all;
- a role that may get nothing was answered 200 with content and without a marker, and the plan does not call that known;
- nothing showed that the credentials of a user are accepted: data that a request without credentials does not get was never seen by them. A record that they made does not count, because many APIs let anybody make one. A token that is wrong looks like that;
- the answer is 404 for everything, or the server limits the rate;
- an answer is a redirect, a 5xx, a 400 or anything else that decides nothing;
- the owner could not look at a record that was changed, or no role was seen changing anything, so that a change could not be noticed;
- nobody else has data that could reach a role, so that its `own` or `team` rule could not be tried;
- the plan says `decide`, or has no rule for an operation of the OpenAPI file;
- a write is in the plan and `--changes` was not given;
- the writes are not agreed to, so no record was made;
- nothing watches existing data (no `watch = true` read was answered), which a write needs before it can be called fine.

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

Use test users and a test system. With an agreement to the list, a run makes records with the seeds, one for every user that the seed names, and removes them again with `remove`. Without it nothing is written at all. Operations that write run only with `--changes` too, and then an operation that writes is tried on fresh records that the run made for it, one for every pair of users, and each is removed afterwards. The address of every request that writes names a record that this run made. No answer is printed or kept: of an answer only the values that `save` names go in the journal, and a report has paths, names of users, and the markers that the run made. In a path a key is shown when it is a plain word, letters and underscores with at most two digits at the end. Any other key is written as `{key}`, so that ids, addresses and tokens used as keys stay out.

What is left over is named at the end of every run, also after an error or a signal, and a removal that is answered with 404 counts only when the read afterwards finds nothing.

Every record is written down in a journal before the next step, in `$XDG_STATE_HOME/whoreaches`, readable by the owner only. A run that is stopped by a signal removes what it made and still reports. After `kill -9` or a power cut, the next `run` is refused until the records are removed:

```sh
whoreaches clean --plan access.toml
```

A removal is sent only for a record in the journal of this run, on the same address and with the same removal request, and only when this holds: the very address that is about to be removed, read a moment before as the same user, gives back an object that carries the saved id, in the field it was saved from, with our mark in a field where the seed put it (with `json = { note = "{marker}" }` that is the field `note`). A seed whose answer gives the marker back under other names leaves its records there. So does a seed whose mark comes back only inside a nested object with an id of its own: those records stay and are named. So the API has to answer `GET` on the address of a removal. Where it does not, or answers with something else, nothing is removed, the record is named with its marker and stays in the journal, and you remove it yourself or accept it with `clean --forget`. A removal address has no query. Cleaning up needs the same agreement. A removal is called done when the same read afterwards gets the answer for a missing record, or one without our mark. A record that the run saw deleted by an operation gets no second removal.

A record whose answer never arrived has no id. `clean` names its marker, so that it can be found in the data.

Tokens come from the environment and are never in the plan, in the options, in a report, in the journal or in the audit file. `--audit FILE` adds a line for every request, with the time, user, method and path, and never a body.

### What it does not find

GraphQL and gRPC, endpoints that are not in the plan, other weaknesses, and a field that a role may not see in its own record. Base64 is searched for the text marker only, not for the phone number or a marker in capitals, and not inside a JWT. Data that the seeds did not make is not found by its marker, so an answer with such data is called not tested, not fine. A marker that the application changes on the way in, such as a phone number that is stored with other digits, is not found: look at the marker kinds in the finding. A leak that depends on data that the seeds do not make is not found either, and the table shows what was tested.

### Other tools

[AuthScope](https://github.com/TroubieD3v/AuthScope) (MIT, Python, a web interface) tests the same kind of fault, and does more than whoreaches in places: it imports OpenAPI and Postman, checks the fields that a role may not see in an object, checks tenants, and writes HTML, Markdown and pytest reports. It works on objects that exist already: you say that order 101 belongs to alice, and it compares what bob gets with what alice gets, by id and fields. When it cannot place a 200, it says "needs review".

whoreaches makes its own records with a marker in them, so it needs no ids and no existing data, and it removes what it made. A marker that turns up anywhere in an answer is the proof: in a list, a search, an extra field, an error text, a header, a base64 cursor, a cache. What it does not find is data that its own records do not hold. Take AuthScope when the objects are there already and you want a policy per endpoint with a screen to read it. Take whoreaches when you can fill a test environment with your own data in a pipeline, and want leaks found wherever they show.

| | whoreaches | AuthScope |
|---|---|---|
| Data | Made by the run, with markers, and removed again | Objects that exist, named in the configuration |
| Proof | A marker of another user in the answer | The id and fields of the owner's object in the answer |
| Lists, search, errors, headers | Searched everywhere | Lists and objects |
| Fields a role may not see | No | Yes |
| Tenants, Postman, a screen | No | Yes |
| Writes | On records that it made | Only with `--allow-mutating`, on named objects |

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
| `seed` | | `name`, `request`, `json` or `body`, `headers`, `save`, `remove`, `kept`, `as`, `remove_as`, `status` |
| `op` | | `request`, `rules` (one for every role), `uses`, `json`, `body`, `headers`, `look`, `wait`, `declared`, `makes_nothing`, `existing`, `unmarked`, `watch` |
| `public` | | `field`, `reason`, `request` |
| `known` | | `request`, `reason` |
| `accept` | | `finding`, `reason`, `until` |

`{env:NAME}` goes in a header and in a value. The other placeholders are `{marker}`, `{phone}`, `{email}`, `{user}`, `{change}` in a write, and the names of `save`. In a path and a form a value is escaped, and a value of an answer that has a line break is not used.

| Option of `run` | |
|---|---|
| `--plan FILE` | The plan |
| `--target URL` | Another address than the one in the plan |
| `--openapi FILE` | Name the operations of the file that have no rule |
| `--changes` | Also run the operations that write |
| `--agreed FILE` | Compare the list of writes with the list in this file and send nothing else |
| `--json` | One JSON document on standard output |
| `--sarif FILE` | SARIF 2.1.0 in a file, readable by the owner only |
| `--audit FILE` | Every request, in a file, readable by the owner only |
| `--dry-run` | Show what would be sent. Nothing is sent and no name is looked up |
| `--quiet` | Leaks, what is not tested, what the plan decided, and what changed, on standard error, and nothing else |
| `--verbose` | Also the fields that are public by plan |

| Option of `init` | |
|---|---|
| `--role NAME` | A role of the API, as often as needed. `guest` is anonymous and every other role gets two users. Without it: guest, user and admin |
| `--target URL` | The address to write in the plan. `http://127.0.0.1:8000` without it |

`whoreaches clean` takes `--plan` and `--target`, like `run`, and `--forget`. `whoreaches agree` takes `--plan`, `--target` and `--file`.

`--json` and the fields of the SARIF file are described in [docs/output.md](docs/output.md).

## Development

```sh
make check
```

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE)
