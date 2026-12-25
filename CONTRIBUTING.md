# Contributing to Capture Core

Start with one small change that can be tested on synthetic inputs. Run `sh check.sh` before submitting a pull request.

## Good first issues

| Task | Done when |
| --- | --- |
| Write a clipping review rule | A synthetic example flags blown highlights, skips missing measurements and includes a test for a boundary value. |
| Help an editor author | Add a documented example of selecting the local v1 schema in an editor without adding fields to the preset. |
| Improve errors in Rust | Add Display and Error to InvalidPreset. Test a duplicate and a range failure without any extra crate. |

## Send a change

1. Explain the user-visible behavior in an issue. For a new control or change to a unit, include the old and proposed JSON.
2. Use a short-lived branch and add a small reproducible test. Python contributors can run `python3 -B -m unittest discover -s tests`. Rust contributors can run `cargo test --locked --offline`. CI runs `sh check.sh` for both with the Rust version pinned in the workflow, and tests the declared minimum Rust and Python versions.
3. Use original, synthetic examples. Leave out photographs, EXIF records, catalog paths, training votes and model artifacts.
4. In the pull request, include the command you ran, the result and any compatibility or dependency impact. A maintainer reviews the behavior, tests and schema diff.

## Maintenance rules

Keep the Rust library free of third-party crates and unsafe code. Put format parsers and platform integrations in adapters. If proposing an exception, explain the required behavior, alternatives, dependency tree and measured cost first.

The v1 names, units and bounds are a compatibility promise. Propose a new version before changing their meaning. Never silently reinterpret a saved edit. Keep the previous version readable and include accepted and rejected fixtures. The Rust API is experimental until 1.0.

Give actionable feedback and critique the change itself. Maintainers can close abusive or off-topic threads. Report sensitive issues privately to a maintainer. Never include personal photos or access details in an issue.
