@echo off
echo ============================================
echo  IT Support App - First Time Setup
echo ============================================
echo.

cd /d "%~dp0"
call venv\Scripts\activate

if not exist .env (
    echo .env not found. Copy .env.example to .env and fill it in first.
    pause
    exit /b 1
)

echo [1/3] Running Django migrations...
python manage.py migrate

echo.
echo [2/3] Creating Super Admin user...
echo You will be asked for the admin email, name and a strong password.
python manage.py createsuperuser

echo.
echo [3/3] Collecting static files...
python manage.py collectstatic --noinput

echo.
echo ============================================
echo  Setup complete!
echo  Log in with the Super Admin account you just created.
echo ============================================
pause
