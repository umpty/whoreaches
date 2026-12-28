<img src=".github/logo.svg" width="72" height="72" alt="">

# whoreaches

Tests in your own pipeline which role of your own API sees and changes whose data, by looking at the data in the answers and not only at the status code.

Not released yet.

## Install and update

```sh
uv tool install git+https://github.com/umpty/whoreaches@release
uv tool upgrade whoreaches
```

As a library: `uv add git+https://github.com/umpty/whoreaches --branch release`, and `uv lock --upgrade-package whoreaches` to update.

## Usage

```sh
whoreaches world
```

```python
from whoreaches import greet

greet("world")
```

## Development

```sh
make check
```

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE)
