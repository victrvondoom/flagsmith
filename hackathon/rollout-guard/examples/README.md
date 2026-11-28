# Examples

`plan.yaml` rolls a flag out to staff, then beta users, then everyone.

Try it without writing anything:

```bash
export FLAGSMITH_TOKEN=...   # an API key from your Flagsmith instance
rollout-guard run examples/plan.yaml
```

Then apply it, confirming each step:

```bash
rollout-guard run examples/plan.yaml --apply
```
