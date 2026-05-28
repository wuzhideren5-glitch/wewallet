# Hermes Customer Manager Profile

This is an isolated Hermes Home for the small-business loan customer manager version.

It does not modify the original Hermes Home:

- Original: `/Users/aoland/.hermes`
- Customer manager: `/Users/aoland/Documents/Webank wallet/.hermes-customer-manager`

## What Changed

- `SOUL.md` changes the assistant identity to a loan customer manager with risk-aware fact collection.
- `skills/loan-customer-manager/SKILL.md` adds lending-specific behavior, field-change audit, verification mapping, and risk state handling.
- `templates/customer-risk-profile.md` defines the Markdown risk-control test case-file format. It is allowed to include direct internal risk wording because this version is for self-testing, not production customer display.
- `memories/` starts empty to avoid carrying over unrelated memories from the original Hermes profile.

## Run

From `/Users/aoland/Documents/Webank wallet`:

```bash
./run-customer-manager.sh
```

## Test

Use the guided test script:

```text
/Users/aoland/Documents/Webank wallet/.hermes-customer-manager/test-cases/customer-manager-test-flow.md
```

Suggested case-file output directory:

```text
/Users/aoland/Documents/Webank wallet/.hermes-customer-manager/case-files/
```

The script sets:

```bash
HERMES_HOME="/Users/aoland/Documents/Webank wallet/.hermes-customer-manager"
```

and launches the existing Hermes agent code from:

```bash
/Users/aoland/.hermes/hermes-agent/hermes
```

## Notes

`config.yaml` was copied from the original Hermes profile so the same model provider can be used locally. It is ignored by git because it contains credentials.
