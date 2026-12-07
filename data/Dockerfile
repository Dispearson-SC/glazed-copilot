# One-shot data build image (ETL -> DuckDB -> forecast).
#
# The pipeline (build.sh, build_fixture.sh, etl/, forecast/ and the versioned raw_min fixtures) is baked into the
# image, so it runs where the repository checkout is not on the host - Coolify keeps no checkout, and a bind mount
# of a repo directory arrives empty there. infra/docker-compose.yml still bind-mounts ../data over /work/data for
# local development, which simply shadows this baked copy with the live tree. data/.dockerignore keeps the generated
# data and local environments out.
FROM python:3.12-slim
WORKDIR /work/data
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
COPY . /work/data/
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
CMD ["sh", "build.sh"]
