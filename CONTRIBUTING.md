# Contributing

Use Python 3.10 or newer. Install the development extras with `python -m pip install ".[dev]"`.
Run `python tools/run_offline_tests.py`, `python tools/check_shadowing.py`, and
`python -m build` before submitting changes. Add a regression test for each defect.
Use `python tools/sync_skills.py --check` to detect drift in installed skills;
sync explicitly when appropriate.

ANSA target: 24 series (24.1.2 tested for the current workflows). Other releases
are unverified. Real ANSA / OptiStruct tests require appropriate licences and
permission to use the model. Document actual verification scope and use synthetic
or authorized, de-identified data only.

Version metadata is derived from the date in CHANGELOG.md. Update the changelog
for user-visible changes. Submit a pull request with the test evidence and any
remaining limitations.

For a release, tag the normalized package version with a leading `v` after
reviewing CI results. The tag workflow builds and checks the distribution before
creating a draft GitHub Release. Review the draft before publishing.
