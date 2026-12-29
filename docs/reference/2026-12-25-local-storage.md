---
type: Reference
description: Configure schema owners and plan safe upgrades of existing PostgreSQL and MongoDB volumes
status: active
---

# Local storage upgrades

Back up any data you need before recreating a volume. Confirm the project and volume names with Docker first.
These manual recovery steps are outside the normal development commands.

## PostgreSQL roles and the local volume

The stack runs PostgreSQL 18.7. [The init script](../../infra/postgres/init/01-roles-and-schemas.sh) creates one schema and one role per application:

| Role | Access | Password variable |
| --- | --- | --- |
| `migrator` | Owns all schemas and tables, runs the migrations | `POSTGRES_MIGRATOR_PASSWORD` |
| `core_app` | Reads and writes data in `public`. Row-level security shows it one workspace at a time | `POSTGRES_CORE_APP_PASSWORD` |
| `core_service` | The background work of Platform Core over all workspaces | `POSTGRES_CORE_SERVICE_PASSWORD` |
| `interview_app` | Reads and writes data in `interview` | `POSTGRES_INTERVIEW_APP_PASSWORD` |
| `notification_app` | Reads and writes data in `notification` | `POSTGRES_NOTIFICATION_APP_PASSWORD` |

Compose does not start without these passwords. The values in `.env.example` are for development only.

The init script runs only on an empty volume. A database from before `core_service` gets this role without losing data,
see [the role core_service](#the-role-core_service). In the other cases recreate the volume, when you:

- update from PostgreSQL 12, whose volume PostgreSQL 18 refuses to start with;
- change the init script or one of these passwords.

**This deletes all data in the local database.** If you have an older `.env`, add the new variables from `.env.example` first.

```bash
docker compose down
docker volume rm ai-interview-tutor_postgres_data
```

Then start the stack again. With the Infra repository, the volume is `interview-tutor-infra_postgres_data`; stop that stack first with its own `down` command.

## The role core_service

A database that was created before Platform Core used the role `core_service` does not have it. The migration `c8e0a2b4d6f7`
of Platform Core then stops with `Create the role core_service first`, and no application starts. Create the role once,
**before** you start the new version:

1. Add `POSTGRES_CORE_SERVICE_PASSWORD` to your `.env` with a new password of letters, digits, `-` and `_`. Compose does not
   start without it.
2. Recreate the container of PostgreSQL, so that it gets the variable, and run the script. The volume and the data stay:

   ```bash
   docker compose up -d --wait postgres
   docker compose exec -T postgres bash -s < infra/postgres/add-core-service-role.sh
   ```

If the migration has already stopped, do the same and start the stack again. A repeated run sets the password again.

## Update from a version with the hiring flow

The migrations of this version delete the tables of the hiring flow, and with them the vacancies, invitations, attempts and reports of candidates. **This cannot be undone**, so first try the whole procedure on a copy of your data.

The commands use the default project name. With the Infra repository, set `COMPOSE_PROJECT_NAME` to the name of its stack for the scripts, and use its commands to stop and start.

1. Get the new version, but do not start it. The old version keeps running and has no `files.sh` and `restore.sh`.
2. Save the files of the CVs while Platform Core still runs, because the script takes the settings of the storage from it. The copy of the database does not have them:

   ```bash
   bash scripts/ops/files.sh save ../before-update.tar
   ```

3. Stop the applications. PostgreSQL and RabbitMQ keep running:

   ```bash
   docker compose stop platform-core interview-service analyze-service ai-processing-service notification-service
   docker stop ai-interview-tutor-user-management-1
   ```

4. Make a checked copy of the database:

   ```bash
   bash scripts/ops/backup.sh ../before-update.dump --check
   ```

5. Delete the queues that only the old version reads. New CV results would stay in one of them for up to 7 days, and the deletion of an account does not reach them. `monitor.sh` reports a queue without a consumer:

   ```bash
   docker compose exec -T rabbitmq sh -c 'rabbitmqctl -q list_queues name |
     grep -E "^(user-management[.]cv-results|assessment-completed|platform-core[.]notifications)($|[.])" |
     while read -r queue; do rabbitmqctl delete_queue "$queue" < /dev/null; done'
   ```

6. Add the values that your `.env` does not have yet. An empty `ASSESSMENT_INTERNAL_SERVICE_TOKEN` stops every new interview, so set a long random value. Compare the other names with `.env.example`, first of all the `*_MODELS`: `INTERVIEW_REPORT_MODELS`, `INTERVIEW_SPEC_MODELS` and `INTERVIEW_FEEDBACK_MODELS` are no longer read.
7. Remove the containers, also the one of the old service, with `docker compose down --remove-orphans`. This keeps all volumes.
8. Start the new version with `docker compose up -d --build`. The migrations run first. The migration of Platform Core stops when an organization or a member of the hiring flow has no copy in the workspaces. The migration of the Interview Runtime waits for it, so nothing is changed then.
9. Only with LocalStack: it loses its files with the container, even with a volume. Put them back:

   ```bash
   bash scripts/ops/files.sh restore ../before-update.tar
   ```

10. Delete the CVs of the candidates, which are under `assessment-cvs/` in the bucket. For LocalStack:

    ```bash
    docker compose exec -T localstack awslocal s3 rm s3://cv-uploads/assessment-cvs/ --recursive
    ```

11. Administrators of the platform must log in again, because their role has a new name.

Both copies hold personal data, so delete them when you no longer need the way back.

To go back, stop the applications, put the copy of the database back with `scripts/ops/restore.sh`, and start the previous images. With LocalStack, repeat step 9. The downgrade of the migrations creates the tables again, but they are empty.

What was tried on synthetic data and what was not is in the [acceptance report](2026-12-26-mvp-acceptance.md#upgrade-that-removes-the-hiring-data).

## Update from a version with MongoDB

The stack no longer uses MongoDB. Interviews that were stored there are not copied to PostgreSQL, and the services no longer show them. The old container and volume stay until you remove them.

1. Delete `JOURNAL_BACKEND`, `COMPOSE_PROFILES=mongo` and the `MONGODB_*` lines from your `.env`. The services ignore `JOURNAL_BACKEND` and `MONGODB_*`.
2. Remove the containers of this project that are no longer in the Compose file. This keeps all volumes:

   ```bash
   docker compose down --remove-orphans
   ```

3. When you no longer need the old interviews, remove the volume. **This deletes them permanently:**

   ```bash
   docker volume rm ai-interview-tutor_mongodb_data
   ```

With the Infra repository, add `--remove-orphans` to its `down` command. The volume is `interview-tutor-infra_mongodb_data`.

## Code anchors

- `docker-compose.yaml`
- `infra/postgres/init/01-roles-and-schemas.sh`
- `scripts/ops/files.sh`
- `scripts/ops/backup.sh`
- `scripts/ops/restore.sh`
