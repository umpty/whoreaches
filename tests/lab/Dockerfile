FROM python:3.15-slim
RUN useradd --create-home lab
WORKDIR /lab
COPY dist/ /tmp/dist/
RUN pip install --no-cache-dir /tmp/dist/*.whl && rm -rf /tmp/dist
COPY tests/shop.py tests/extra.py /lab/tests/
COPY examples/shop.toml /lab/
USER lab
