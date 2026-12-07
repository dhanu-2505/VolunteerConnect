# VolunteerConnect - Live Shift Planner

Complete Django application for the Cybernaut SRS 10 project.

## Requirements

- Python 3.10+
- XAMPP MariaDB/MySQL on port 3306
- Django 4.2 LTS
- Database: `volunteer_connect`

## Windows setup

Start Apache/MySQL in XAMPP. This project does not create or drop the database.

```powershell
cd E:\VolunteerConnect_Starter
py -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
python manage.py makemigrations
python manage.py migrate
python manage.py createsuperuser
python manage.py seed_demo_data
python manage.py runserver 127.0.0.1:8080
```

Open http://127.0.0.1:8080. The existing database is configured in `.env` with `DB_NAME=volunteer_connect`.

## Database credentials

Copy `.env.example` to `.env`, then set `DB_USER` and `DB_PASSWORD`. The repository sample uses XAMPP's default root account and an empty password. Never commit a real `.env` file.

## Verification

```powershell
python manage.py check
python manage.py showmigrations
python manage.py test accounts -v 2
python manage.py shell -c "from django.db import connection; print(connection.vendor, connection.settings_dict['NAME'])"
```

## Main routes

- `/` landing page
- `/register/` volunteer registration
- `/login/` login
- `/events/` event listing
- `/shifts/` live shift calendar
- `/dashboard/` role redirect
- `/manage/events/` organizer event management
- `/manage/shifts/` organizer shift management
- `/dashboard/zone/` zone lead dashboard
- `/manage/attendance/` attendance management
- `/dashboard/admin/` administrator dashboard
- `/dashboard/admin/users/` role management
- `/dashboard/admin/audit/` audit history
- `/api/live-dashboard/` authenticated AJAX polling endpoint

## Security and concurrency

Registrations use `transaction.atomic()`, row locks, duplicate constraints, capacity checks and overlap checks. Attendance is unique per signup. Authorization is enforced in views and API endpoints.
