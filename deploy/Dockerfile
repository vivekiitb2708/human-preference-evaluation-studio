FROM python:3.13-slim
RUN useradd --create-home studio && mkdir /data && chown studio /data
WORKDIR /app
COPY prefstudio ./prefstudio
USER studio
VOLUME /data
EXPOSE 8010
HEALTHCHECK CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8010/healthz', timeout=3)"]
CMD ["python", "-m", "prefstudio", "serve", "--host", "0.0.0.0", "--db", "/data/prefstudio.sqlite3"]
