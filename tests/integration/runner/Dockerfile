# The immutable Python 3.12 slim-bookworm base and hashed lock export are
# retained with each wheel so a fresh session can rebuild the same runtime.
FROM python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df
COPY requirements.txt /tmp/requirements.txt
COPY deps/ /tmp/deps/
RUN python -m pip install --no-cache-dir --require-hashes --only-binary=:all: -r /tmp/requirements.txt
COPY *.whl /tmp/wheel/
RUN python -m pip install --no-index --no-deps /tmp/wheel/*.whl && cveta2 --help > /dev/null
WORKDIR /workspace
CMD ["sleep", "infinity"]
