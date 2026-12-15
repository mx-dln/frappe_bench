# Frappe Bench source

Editable source snapshot of Frappe Framework 16.65.0, from the `version-16`
branch. Upstream commit and runtime versions are recorded in `frappe-source.json`.

## Contents

- `apps/frappe/`: complete upstream tracked source, including Python and JavaScript
  dependency manifests, lockfiles, tests, documentation, and the original license.
- Installed Python and Node dependencies, generated web assets, site files,
  uploaded files, databases, logs, and credentials are excluded.

This repository contains source code. A fresh clone needs Bench, dependencies,
and a newly created site before it can run.

## Local installation

The running installation on this computer is at
`/home/frappe/frappe/frappe-bench` in the `Ubuntu-24.04` WSL distribution.
This source checkout is separate, at `/home/frappe/frappe/frappe_bench_repo`.
Edits in this checkout do not automatically change the running installation.

The local installation uses Python 3.14, Node.js 24, Redis, and MariaDB 11.8
inside WSL. MariaDB listens on port 3307; EnvKit's Windows database stays on 3306.
Its Windows table-name casing setting is incompatible with this Frappe setup.
The local realtime service uses port 9001 because EnvKit occupies port 9000.

## Create a development installation from this source

On Linux or Ubuntu in WSL, install the runtime versions in `frappe-source.json`,
Yarn, Git, MariaDB client/development libraries, and Bench. Then, outside this
checkout, create a bench and copy this source snapshot into its Frappe app:

```bash
bench init --frappe-branch version-16 --python python3.14 --skip-assets my-bench
cd my-bench
cp -a /absolute/path/to/frappe_bench_repo/apps/frappe/. apps/frappe/
bench setup requirements
```

The source snapshot has no nested Git repository. Initializing Bench from the
upstream branch first supplies the app metadata that Bench expects.

Keep `bench start` running in one terminal so the bench's Redis services are
available. In another terminal in `my-bench`, build assets and create a new site:

```bash
bench build --force
bench new-site frappe.localhost --db-host 127.0.0.1 --db-port 3307 --set-default
```

Use your database administrator credentials when prompted and choose a new
Administrator password. Change the database port if your MariaDB uses another
port. If port 9000 is occupied, set `bench set-config -g socketio_port 9001`
before starting the server. Open http://frappe.localhost:8000.

Source comes from [Frappe](https://github.com/frappe/frappe) and retains its
original [MIT license](apps/frappe/LICENSE). Follow the
[official installation guide](https://docs.frappe.io/framework/user/en/installation)
for system prerequisites.

## Contact Hub

`apps/contact_hub/` adds a unified Contact conversation panel, a Vue inbox,
SIP.js browser softphone, configurable SMS adapters, native email integration,
self-hosted visitor chat, role-based access, and audit records.

See [Contact Hub setup](apps/contact_hub/README.md) for installation, connection
settings, the Asterisk bridge, recording authorization, and checks. The app is
installed on the local site. PBX/trunk, SMS gateway, and Gmail credentials still
need configuration before real calls and external messages can be tested.
