FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libgomp1 && rm -rf /var/lib/apt/lists/*
RUN useradd -m clipper && mkdir /data && chown clipper /data
WORKDIR /app
COPY pyproject.toml ./
# dependențele separat de cod: o modificare în aplicație nu le reinstalează
RUN python -c "import tomllib; print('\n'.join(tomllib.load(open('pyproject.toml','rb'))['project']['dependencies']))" > req.txt \
 && pip install --no-cache-dir -r req.txt
COPY clipper ./clipper
ENV CLIPPER_DATA=/data PYTHONUNBUFFERED=1
USER clipper
VOLUME /data
EXPOSE 8027
HEALTHCHECK --start-period=20s CMD python -c "import socket; socket.create_connection(('127.0.0.1', 8027), 3)"
CMD ["python", "-m", "clipper", "--host", "0.0.0.0", "--no-browser"]
