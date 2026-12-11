# vouch-web, Vouch's relay on its server (compose.yml's web and backup), run as uid 1000, which
# owns its data on the dev box too, so a backup moves between them as it is. Built on the box by ship.sh.
FROM python:3.12-slim-bookworm@sha256:a116514e19457bcb7af7efe9c3dd0b9b71e85b317694e7882a1c52aa15a78134
RUN useradd -u 1000 -m vouch
WORKDIR /app
COPY pyproject.toml .
# its dependencies and the relay's (pyproject.toml), before its code, so a ship that changes only
# the code builds on them as they are
RUN python -c 'import tomllib; p = tomllib.load(open("pyproject.toml", "rb"))["project"]; \
print(*p["dependencies"], *p["optional-dependencies"]["server"], sep="\n")' > needs.txt \
 && pip install --no-cache-dir -r needs.txt && rm needs.txt
COPY vouch vouch
USER vouch
ENV PYTHONUNBUFFERED=1
