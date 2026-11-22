# Demo recording

`premerge-demo.cast` is a real asciicast v2 recording of the CLI against
[`demo/fixture`](../../demo/fixture). It was captured with asciinema 3.2.0 on
Python 3.12.13; the commands are echoed by `demo/demo.sh` before each real
invocation, and every output line is unedited stdout from the installed
`premerge` binary.

Play it locally:

```bash
asciinema play docs/demo/premerge-demo.cast
# or print the plain transcript
asciinema cat docs/demo/premerge-demo.cast
```

The recording uses a 110x32 window, a 6-second idle cap and lasts about 28
seconds. The fixture pins its commit identity and dates, so the collision id
`c5efeaab2` is stable across machines.

## Reproduce the run (no asciinema needed)

```bash
git clone https://github.com/SuperMarioYL/premerge
cd premerge
python -m venv .venv
. .venv/bin/activate
pip install .
PATH="$PWD/.venv/bin:$PATH" bash demo/demo.sh
```

`demo/demo.sh` builds the fixture into `/tmp/premerge-demo/repo` (override with
`PREMERGE_DEMO_DIR`), then runs `premerge --version`, `init`, `scan`, `gate`,
`board --decide ...`, `gate` and `report`.

## Re-record the cast

From the repository root, with the virtualenv that has `premerge` installed:

```bash
PATH="$PWD/.venv/bin:$PATH" asciinema rec --overwrite \
  --output-format asciicast-v2 --window-size 110x32 --idle-time-limit 6 \
  --title "Premerge: two agents, one test" \
  -c "bash demo/demo.sh" docs/demo/premerge-demo.cast
```

The recorder ran headless (`TTY not available`), so there is no typed input in
the cast; the `$ command` lines come from the script's `run` helper. Re-running
the command above reproduces the same output. Timestamps and the header
`timestamp` field vary by run.
