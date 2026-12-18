FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 GAM_DATA=/data GAM_PORT=8850
WORKDIR /app
COPY requirements.txt ./
RUN pip install -r requirements.txt gunicorn
COPY gam ./gam
COPY tools ./tools
RUN mkdir -p /data
# runs as root on purpose: inside a container a non-root user cannot write gunicorn's control socket in /app, and bind mounts need no chown
VOLUME /data
EXPOSE 8850
HEALTHCHECK --interval=30s --timeout=4s --start-period=20s --retries=3 \
  CMD python -c "import os,sys,urllib.request as u; sys.exit(0 if u.urlopen('http://127.0.0.1:'+os.environ['GAM_PORT']+'/api/health', timeout=3).status==200 else 1)"
STOPSIGNAL SIGTERM
# 2 processes x 4 threads: SQLite in WAL mode handles concurrent readers and queues writers
CMD ["sh", "-c", "exec gunicorn -w ${GAM_WORKERS:-2} --threads ${GAM_THREADS:-4} -b 0.0.0.0:${GAM_PORT} --timeout 300 --access-logfile - 'gam.app:create_app()'"]
