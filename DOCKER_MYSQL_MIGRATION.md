# Move the database to Docker MySQL

This guide imports the existing `database-backup.sql` into a local MySQL
container and configures Django to use it. The dump was created from MySQL
8.4.11, so this uses the matching official `mysql:8.4.11` image.

The database files live in a Docker volume, not in the container image. This
keeps your data when the container is stopped or replaced.

These steps connect Django running on this same computer to the container.
They do not make a local Docker database reachable by a Railway or other
cloud-hosted app. If Django itself runs in another Docker container, both
containers must share a Docker network and `DB_HOST` must be the MySQL
container's network name instead of `127.0.0.1`.

## 1. Configure local credentials

From the project root, create or edit the ignored `.env` file. Keep any
unrelated settings already in it, and add or update these values:

```dotenv
MYSQL_ROOT_PASSWORD=replace-with-a-long-local-root-password
MYSQL_DATABASE=defaultdb
MYSQL_USER=tripplephase_app
MYSQL_PASSWORD=replace-with-a-long-local-app-password

MYSQL_URL=
DB_NAME=defaultdb
DB_USER=tripplephase_app
DB_PASSWORD=replace-with-the-same-local-app-password
DB_HOST=127.0.0.1
DB_PORT=3306
```

Replace the example passwords with new, unique local passwords; use the same
app password for `MYSQL_PASSWORD` and `DB_PASSWORD`. Do not reuse the remote
database password or commit `.env`.

Django uses `MYSQL_URL` ahead of the `DB_*` settings. Remove any old,
non-empty `MYSQL_URL` from `.env.local` and unset it in the shell where you
will start Django:

```bash
unset MYSQL_URL
```

## 2. Start MySQL with persistent storage

Run these commands from the project root:

```bash
docker pull mysql:8.4.11
docker volume create tripplephase_mysql_data
docker run -d \
  --name tripplephase-mysql \
  --restart unless-stopped \
  --publish 127.0.0.1:3306:3306 \
  --env-file .env \
  --volume tripplephase_mysql_data:/var/lib/mysql \
  mysql:8.4.11
```

The port is bound to this computer only. If port `3306` is already in use,
change the publish mapping to `127.0.0.1:3307:3306` and set `DB_PORT=3307` in
`.env`.

Wait for MySQL to finish its first-time initialization:

```bash
docker logs -f tripplephase-mysql
```

When the logs say the server is ready, press Ctrl-C to leave the log display;
this does not stop the container.

## 3. Import the SQL backup

The import reads the backup on the host and streams it into MySQL:

```bash
docker exec -i tripplephase-mysql sh -c \
  'MYSQL_PWD="$MYSQL_PASSWORD" exec mysql --user="$MYSQL_USER" "$MYSQL_DATABASE"' \
  < database-backup.sql
```

This backup contains the schema and data as SQL statements. Import it into the
new, empty database before running Django migrations. Re-importing the dump
later replaces tables and data from the dump, so first save a fresh backup if
you have made changes since the previous import.

## 4. Point Django to the container

The `.env` values above configure Django to connect to the host-published MySQL
port. From the project root, run:

```bash
unset MYSQL_URL
venv/bin/python manage.py check
venv/bin/python manage.py migrate --check
venv/bin/python manage.py runserver
```

The existing dump had 44 documents, 166 document items, 1 customer, and 2
users. You can check the imported counts without displaying document contents:

```bash
docker exec -it tripplephase-mysql sh -c \
  'MYSQL_PWD="$MYSQL_PASSWORD" exec mysql --user="$MYSQL_USER" "$MYSQL_DATABASE"'
```

At the MySQL prompt, run:

```sql
SELECT COUNT(*) FROM documents_document;
SELECT COUNT(*) FROM documents_documentitem;
SELECT COUNT(*) FROM documents_customer;
SELECT COUNT(*) FROM auth_user;
```

## 5. Keep the database data

- Stop and start the existing container with `docker stop tripplephase-mysql`
  and `docker start tripplephase-mysql`.
- The named volume `tripplephase_mysql_data` holds the database across
  container restarts and replacements. Do not remove that volume unless you
  intend to delete the database.
- Keep `.env` and SQL backups private; neither should be committed to Git.

To make a fresh SQL backup of the Docker database later, run:

```bash
umask 077
docker exec -i tripplephase-mysql sh -c \
  'MYSQL_PWD="$MYSQL_PASSWORD" exec mysqldump --user="$MYSQL_USER" --single-transaction --quick --routines --triggers --events --hex-blob "$MYSQL_DATABASE"' \
  > database-backup.sql
```
