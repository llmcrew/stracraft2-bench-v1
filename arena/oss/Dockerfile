FROM --platform=linux/amd64 python@sha256:fd95fa221297a88e1cf49c55ec1828edd7c5a428187e67b5d1805692d11588db AS packages
COPY dependencies.txt /dependencies.txt
COPY wheelhouse/ /wheelhouse/
RUN python -m venv /venv \
    && grep -E '^(setuptools|wheel)==' /dependencies.txt > /build.txt \
    && /venv/bin/pip install --no-index --find-links=/wheelhouse --require-hashes -r /build.txt \
    && /venv/bin/pip install --no-index --find-links=/wheelhouse --require-hashes --no-build-isolation -r /dependencies.txt \
    && /venv/bin/pip check

FROM --platform=linux/amd64 python@sha256:fd95fa221297a88e1cf49c55ec1828edd7c5a428187e67b5d1805692d11588db
COPY --from=packages /venv /venv
COPY player.py compat.py wire.py entry.json /opt/arena/
COPY bot/ /bot/
RUN if [ -f /bot/python/bin/python3.8 ]; then chmod 755 /bot/python/bin/python3.8; fi
WORKDIR /tmp
USER 65534:65534
