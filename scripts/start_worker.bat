@echo off
setlocal

cd /d "%~dp0\.."
set APP_ENV=development

celery -A app.workers.celery_app worker --loglevel=info -P solo

