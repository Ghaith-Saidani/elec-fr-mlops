# One image holds one champion: docker build -t elec-fr-demand-api:v1 .
# The folder `bundle` comes from: python -m elec_mlops export

FROM python:3.12-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS build
WORKDIR /build
RUN python -m venv --without-pip /venv
COPY serving/requirements.txt .
RUN pip --python /venv/bin/python install --no-cache-dir --no-deps -r requirements.txt
COPY pyproject.toml .
# elec_fr, at the commit of pyproject.toml. Without its dependencies: BigQuery is not needed here.
RUN python -c "import tomllib; \
names = tomllib.load(open('pyproject.toml', 'rb'))['project']['dependencies']; \
url, commit = next(n for n in names if n.startswith('elec-fr @')).split('git+')[1].split('@'); \
print(f'elec-fr @ {url}/archive/{commit}.tar.gz')" > elec-fr.txt \
    && pip --python /venv/bin/python install --no-cache-dir --no-deps -r elec-fr.txt
# The tests of the packages, about 50 MB.
RUN find /venv -type d -name tests -prune -exec rm -rf {} +

FROM python:3.12-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
RUN rm -rf /usr/local/bin/pip* /usr/local/lib/python3.12/site-packages/pip* \
    /usr/local/lib/python3.12/ensurepip
COPY --from=build /venv /venv
WORKDIR /app
COPY src/elec_mlops src/elec_mlops
# One thread for the calculations: a forecast is small, and Kubernetes will limit the processor.
ENV PATH=/venv/bin:$PATH PYTHONPATH=/app/src ELEC_MLOPS_BUNDLE=/app/bundle OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 PYTHONUNBUFFERED=1
RUN python -m compileall -q src
ENV PYTHONDONTWRITEBYTECODE=1
# Last, so that two champions share every other layer.
ARG BUNDLE=bundle
COPY ${BUNDLE} bundle
# A number, so that Kubernetes can check that it is not root.
USER 10001:10001
# A bundle that does not make its own example again never becomes an image.
RUN python -c "import pathlib, elec_mlops.service as s; s.load_checked(pathlib.Path('bundle'))"
EXPOSE 8000
CMD ["uvicorn", "--factory", "elec_mlops.service:from_environment", "--host", "0.0.0.0", \
     "--port", "8000", "--no-access-log", "--no-server-header", "--timeout-graceful-shutdown", "20"]
