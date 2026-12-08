# VolunteerConnect — Live Shift Planner

Django application for volunteer coordination, event proposals and approvals, shift scheduling, attendance, announcements, and audit history.

## Stack

- Django 4.2 LTS
- Custom role-based user model
- Local development: XAMPP MySQL (or PostgreSQL via `DATABASE_URL`)
- Production: Render Web Service and Render PostgreSQL
- WhiteNoise for collected static files

## Local Windows setup

Requirements: Python 3.12.10 and XAMPP MySQL on port 3306.

```powershell
cd E:\VolunteerConnect_Starter
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
```

Set `DB_USER` and `DB_PASSWORD` in `.env` if your XAMPP credentials differ. The app uses the existing `volunteer_connect` database and does not create, drop, or reset it. Apply only the checked-in migrations:

```powershell
python manage.py migrate
python manage.py runserver 127.0.0.1:8080
```

Open <http://127.0.0.1:8080>. Do not run `makemigrations` unless you have intentionally changed a model.

To use a local PostgreSQL database instead, set `DATABASE_URL` in `.env`; it takes precedence over the MySQL fallback. Never commit `.env`.

## Render deployment

The root `render.yaml` Blueprint defines a paid 0.5 CPU / 512 MB web service and a paid 0.1 CPU / 256 MB PostgreSQL database. Applying the Blueprint creates billable resources and runs the initial deployment; review Render's current pricing and approve this action before applying it. Automatic deploys after the initial setup are disabled in the Blueprint.

1. Push the approved source changes to the GitHub `main` branch.
2. In Render, open **Blueprints** and select **New Blueprint Instance**.
3. Connect `dhanu-2505/VolunteerConnect`, select `main`, and review the Blueprint's service plans and estimated cost.
4. Apply the Blueprint only when ready to create the database and web service.
5. In the web service's **Environment** page, confirm:
   - `DATABASE_URL` is the linked database's internal connection string.
   - `SECRET_KEY` has a generated value.
   - `DEBUG` is `False`.
   - `RENDER_EXTERNAL_HOSTNAME` is present (Render supplies it); Django adds it to `ALLOWED_HOSTS` and trusts its HTTPS origin for CSRF.
6. In **Settings**, use build command `bash build.sh` and start command `python -m gunicorn config.wsgi:application --bind 0.0.0.0:$PORT`.
7. Deploy from the Render Dashboard after reviewing build output. The build collects static assets and applies checked-in migrations.
8. In the web service's **Shell**, create the first administrator with `python manage.py createsuperuser`.

Do not set a local MySQL `DB_*` connection string on Render. No local database records are copied by this deployment.

### Post-deploy smoke-test checklist

- Register a volunteer; sign out and verify login/logout.
- Create or use an administrator and verify role dashboards and access restrictions for volunteer, organizer, zone lead, and administrator accounts.
- Submit an event proposal, assign a coordinator, request changes/re-submit, recommend it, then approve it as an administrator.
- Configure an event and shifts; approve a schedule and confirm assigned volunteers can see it.
- Sign up volunteers to a shift, confirm duplicate/overlapping signups are rejected, and verify capacity cannot be exceeded.
- Mark attendance and verify the volunteer, organizer, and administrator views.
- Create an event/zone announcement and confirm only authorized users can manage it.
- Check dashboard analytics, audit history, static CSS/JS, and the Render health check.

### Uploaded files

Profile images, event banners, and proposal documents currently use Django's local filesystem storage. Render web-service filesystems are ephemeral, so uploads can disappear after redeploys or restarts. Configure durable S3-compatible object storage before relying on uploaded files in production; this deployment does not silently substitute a storage provider.

### Optional data transfer from local MySQL

The deployment starts with an empty PostgreSQL database. If you later decide to transfer records:

1. Take and verify a separate MySQL backup using your normal backup procedure. Keep it outside this repository.
2. Export a Django fixture to a temporary directory outside the repository, excluding Django's generated content types and permissions:

   ```powershell
   $fixture = Join-Path $env:TEMP "volunteerconnect-fixture.json"
   python manage.py dumpdata --natural-foreign --natural-primary --exclude contenttypes --exclude auth.permission --indent 2 --output $fixture
   ```

3. Configure the Render database's external access/IP allowlist as needed. From a trusted local machine, enter the database's **external** URL using a secure prompt, then load the fixture:

   ```powershell
   $secureUrl = Read-Host "Render PostgreSQL external URL" -AsSecureString
   $urlPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureUrl)
   try {
       $env:DATABASE_URL = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($urlPointer)
       python manage.py loaddata $fixture
       if ($LASTEXITCODE -ne 0) { throw "Fixture load failed; keep the MySQL source and backup unchanged." }
   } finally {
       Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
       [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($urlPointer)
   }
   ```

4. Verify users, foreign-key relationships, counts, and role access before routing traffic. Transfer uploaded media separately to durable object storage; fixtures contain database references, not the file contents.
5. After verification, remove the temporary fixture with `Remove-Item $fixture`. Keep the original MySQL database and verified backup unchanged until the transfer is validated. Do not run `flush`, drop tables, or reset either database.

For large datasets, use a planned ETL process instead of a single JSON fixture. Never commit the fixture, database dump, connection URL, or credentials.

## Verification

```powershell
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py check --deploy
python manage.py test accounts -v 2
python manage.py collectstatic --no-input
python manage.py shell -c "from django.db import connection; connection.ensure_connection(); print(connection.vendor, connection.settings_dict['NAME'])"
```

The database connection command reports the active backend. A PostgreSQL check requires a reachable PostgreSQL `DATABASE_URL`.
`check --deploy` may report `security.W021` because HSTS preload is intentionally disabled; the service uses a Render-owned hostname, not a registrable domain that this project can submit for browser preloading.

## Main routes

- `/` landing page
- `/register/` volunteer registration
- `/login/` login
- `/events/` event listing
- `/shifts/` live shift calendar
- `/dashboard/` role redirect
- `/proposals/new/` submit an event proposal
- `/proposals/mine/` view your proposals
- `/manage/events/` event management
- `/manage/shifts/` shift management
- `/dashboard/zone/` zone lead dashboard
- `/manage/attendance/` attendance management
- `/announcements/` announcements
- `/dashboard/admin/` administrator dashboard
- `/dashboard/admin/users/` role management
- `/dashboard/admin/audit/` audit history
- `/api/live-dashboard/` authenticated AJAX polling endpoint
