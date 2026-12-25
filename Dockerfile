FROM python:3.13-slim
WORKDIR /srv
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY pyproject.toml ./
COPY app ./app
RUN pip install --no-cache-dir -e .
COPY alembic.ini ./
COPY migrations ./migrations
RUN useradd --system bot
USER bot
EXPOSE 8080
CMD ["sh", "-c", "alembic upgrade head && exec python -m app.main"]
