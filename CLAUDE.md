# Working on CD Archive Station

This repository is public. Keep names, addresses, keys and server details out of code, tests and pull requests.

## Checks

- One file: `python3 -m unittest discover -s tests -p test_NAME.py`. Run the files for what you changed while you work.
- Everything: `python3 -m unittest discover -s tests`. It can take more than 20 minutes, because some tests wait for real timeouts. CI runs it on every pull request.
- `test_dlconns.py`, `test_download_retry.py` and `test_linux_package_modes.py` are written for pytest. The command above skips them without saying so: run `python3 -m pytest` on those three.

## Rules with a reason

- A merge to `main` that changes `VERSION` publishes a release, and installed copies offer it as an update. Change `VERSION` only when the owner wants a release.
- Source discs are only ever read, and a saved image is never overwritten. It may be the last good copy.
- Never call a copy complete or clean when parts were not read. People throw the disc away on that word.
- Try changes to the screens in the real app. A button that does nothing passes every unit test.
