# rollout-guard

Roll a feature flag out to your users in steps on a **self-hosted Flagsmith**, with a snapshot taken before every change, a confirmation at each step, and an automatic rollback if anything fails.

Built for the Flagsmith hackathon, Track 03: *Build on Open Source Flagsmith*.

## The problem

Flagsmith lets you turn a flag on for one segment with a single click. For a risky change you usually want the opposite: staff first, then beta users, then everyone, pausing between steps. Doing that by hand in the dashboard is error-prone. If a step fails halfway, nothing remembers what the flag looked like before, so getting back to the starting point is guesswork.

rollout-guard turns that rollout into a reviewed plan that runs one step at a time and can always be undone.

## What it does

- **Plan file.** Describe the rollout in YAML: which flag, which environment, and which segment overrides to enable at each step.
- **Dry run by default.** `run` shows what would change and writes nothing until you pass `--apply`.
- **Snapshot first.** Before the first write, the current state of every touched flag state is saved to `snapshots/`.
- **Step confirmation.** Each step asks before it writes. Pass `--yes` for unattended runs.
- **Automatic rollback.** If a write fails, or you decline a step, every state is restored to the snapshot before the tool exits.
- **Manual rollback.** `rollback <snapshot>` restores the flag later. It is also a dry run unless you pass `--apply`.

## How Flagsmith is used

rollout-guard talks to the open-source Flagsmith REST API with an API key. It uses these endpoints:

| Purpose | Method and path |
| --- | --- |
| Read the environment default | `GET /api/v1/environments/{environment_key}/featurestates/?feature={id}` |
| Read segment overrides | `GET /api/v1/features/featurestates/?environment={id}&feature={id}` |
| Change a state | `PATCH` the state's `/enabled` field at the path above |

The flag's value and variants are not changed, only whether each state is enabled.

## Setup

### 1. Run Flagsmith locally

The official Docker Compose file starts Flagsmith and its database:

```bash
curl -o docker-compose.yml https://raw.githubusercontent.com/Flagsmith/flagsmith/main/docker-compose.yml
docker compose -f docker-compose.yml up
```

Open http://localhost:8000 and create an admin account. Then create a project, an environment, a feature, and two segments with an override for each, as the plan needs.

### 2. Create an API key

In the Flagsmith dashboard, go to your account settings and create a new API key. Copy it once.

### 3. Install rollout-guard

Requires Python 3.11 or newer.

```bash
git clone https://github.com/victrvondoom/flagsmith.git
cd flagsmith
git checkout hackathon/rollout-guard
cd hackathon/rollout-guard
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
```

### 4. Configure

```bash
export FLAGSMITH_TOKEN=your-api-key
export FLAGSMITH_API_URL=http://localhost:8000/api/v1   # default
```

The token is only sent as a request header. It is never printed or written to a snapshot.

## Usage

Copy `examples/plan.yaml`, then fill in your flag, environment, and segment ids.

```bash
# Dry run: show every change the plan would make
rollout-guard run examples/plan.yaml

# Apply it, confirming each step
rollout-guard run examples/plan.yaml --apply

# Apply it unattended (for example from CI); rolls back on any failure
rollout-guard run examples/plan.yaml --apply --yes

# Roll back to the most recent snapshot
rollout-guard rollback "$(ls -t snapshots/*.json | head -1)" --apply
```

### Plan format

```yaml
feature_id: 12
environment_id: 3
environment_key: "ser.xxxxxxxxxxxxxxxx"
steps:
  - name: staff
    segments:
      - segment_id: 5
        enabled: true
  - name: everyone
    environment_default: true
```

Each step must change something: set `environment_default`, or list at least one segment. A step that would not change a state is reported and skipped at apply time.

## Safety

| Risk | What rollout-guard does |
| --- | --- |
| Running a rollout by accident | Dry run unless `--apply` is passed |
| A failure leaves the flag half-rolled-out | Snapshot first; any failure restores every state |
| Stepping past a bad result | Confirmation before each step (skip only with `--yes`) |
| Silently creating flags you didn't expect | Refuses to run if a segment has no override; it changes overrides but never creates them |
| Leaking the API key | Sent only in the `Authorization` header, never printed |

## Tests

```bash
cd hackathon/rollout-guard
pytest
```

The tests run against an in-memory fake of the endpoints above. They cover plan validation, no-op steps, dry runs, step ordering, an operator declining a step, a mid-rollout HTTP failure rolling back, a missing override, and restoring from a snapshot.

```bash
ruff check src tests && mypy
```

## Limitations

- **Not yet run against a live server.** The fake in the tests mirrors the endpoints and their response shapes from the Flagsmith API source. Run the example against your local instance before relying on it.
- **Segment overrides must exist.** The tool changes overrides; it doesn't create them.
- **On/off only.** Percentage and multivariate rollouts aren't covered.
- **Change requests aren't in the open-source API.** Flagsmith's change-request HTTP endpoints live in the enterprise `workflows_logic` module, so this tool writes directly and uses snapshots for safety instead of change requests.
- **No concurrency guard.** If someone changes the flag while a rollout is running, the rollback will overwrite their change. Run rollouts when nobody else is editing the flag.

## Project layout

```
src/rollout_guard/
  client.py   API calls to Flagsmith
  plan.py     plan file loading and validation
  rollout.py  snapshot, step execution, rollback
  cli.py      the rollout-guard command
tests/        behaviour tests against a fake server
examples/     a sample plan
```

## Licence

Same terms as the Flagsmith repository this is developed in; see `LICENSE.md` at the repository root.
