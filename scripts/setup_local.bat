@echo off
setlocal

cd /d "%~dp0\.."
set APP_ENV=development

echo Installing Python dependencies...
python -m pip install -r requirements.txt
if errorlevel 1 exit /b %errorlevel%

echo Creating upload directory...
if not exist uploads mkdir uploads
if errorlevel 1 exit /b %errorlevel%

echo Running Alembic migrations...
python -m alembic upgrade head
if errorlevel 1 exit /b %errorlevel%

echo Verifying PostgreSQL connection...
python scripts\check_db_connection.py
if errorlevel 1 exit /b %errorlevel%

echo Verifying Redis connection...
python -c "from app.core.startup import verify_redis_connection; verify_redis_connection(); print('Redis connection: ok')"
if errorlevel 1 exit /b %errorlevel%

echo Local setup complete.
