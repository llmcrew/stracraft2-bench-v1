# The installer verifies the existing non-native install recipe and binds its image ID.
ARG DEPENDENCIES_IMAGE
FROM --platform=linux/amd64 ${DEPENDENCIES_IMAGE} AS dependencies
FROM --platform=linux/amd64 python@sha256:fd95fa221297a88e1cf49c55ec1828edd7c5a428187e67b5d1805692d11588db
COPY --from=dependencies /venv /venv
COPY proxy.py /opt/arena/native_proxy.py
COPY wire.py entry.json /opt/arena/
COPY bot/ /bot/
COPY runtime/ /opt/dotnet/
RUN find /bot -type f ! -name '*.json' ! -name '*.txt' -exec chmod a+rx {} + \
    && if [ -f /opt/dotnet/dotnet ]; then chmod a+rx /opt/dotnet/dotnet; fi
WORKDIR /tmp
USER 65534:65534
