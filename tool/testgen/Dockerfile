# Pynguin test generation (Week 8, stage 0). Separate image: Pynguin supports
# Python 3.10; 3.11-3.14 are experimental. Built once (needs internet), then run
# without network (run_pynguin.sh).
FROM python:3.10-slim

RUN pip install --no-cache-dir pynguin==0.45.0 "pytest>=8.3.5,<9" "pytest-cov>=6,<7"

# Pynguin refuses to start unless this is set: it executes the code under test.
ENV PYNGUIN_DANGER_AWARE=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN useradd --create-home gen
USER gen
WORKDIR /home/gen
