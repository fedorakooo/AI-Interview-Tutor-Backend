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

The migrations of this version delete the tables of the hiring flow, and with them the vacancies, invitations, attempts and reports of candidates. **This cannot be undone**, so first stop the applications, keep PostgreSQL running, and make a checked copy:

```bash
bash scripts/ops/backup.sh ../before-update.dump --check
```

With the Infra repository, set `COMPOSE_PROJECT_NAME` to the name of its stack for this script. The files of the CVs are in S3 and are not in the copy. `scripts/ops/files.sh save` copies them, and `scripts/ops/restore.sh` puts a copy of the database back.

Then update the stand:

1. Add the values that your `.env` does not have yet. An empty `ASSESSMENT_INTERNAL_SERVICE_TOKEN` stops every new interview, so set a long random value. Compare the other names with `.env.example`, first of all the `*_MODELS`: `INTERVIEW_REPORT_MODELS`, `INTERVIEW_SPEC_MODELS` and `INTERVIEW_FEEDBACK_MODELS` are no longer read.
2. Remove the containers, also the one of the old service, with `docker compose down --remove-orphans`. This keeps all volumes.
3. Start the new version with `docker compose up -d --build`. The migrations run first. The migration of Platform Core stops when an organization or a member of the hiring flow has no copy in the workspaces. Nothing is changed then.
4. Administrators of the platform must log in again, because their role has a new name.

To go back, restore the copy and start the previous images. The downgrade of the migrations creates the tables again, but they are empty.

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
