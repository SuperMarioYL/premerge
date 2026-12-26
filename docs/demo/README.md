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
asciinema convert -f raw docs/demo/premerge-demo.cast -
```

On asciinema 3.x, `asciinema cat` concatenates two or more recordings, so it
cannot dump a single file; `convert -f raw` is the equivalent.

The recording uses a 110x32 window, a 6-second idle cap and replays for about
26 seconds. The session it was captured from ran about 31 seconds: the last
~4.5 seconds are `demo/demo.sh`'s closing pause, which emits no output and
therefore no event. The fixture pins its commit identity and dates, so the
hard collision ids `c5efeaab2` (test_fix) and `c72f37262` (migration_add) are
stable across machines.

## Reproduce the run (no asciinema needed)

The URL below is the published repository:

```bash
git clone https://github.com/SuperMarioYL/premerge
cd premerge
python -m venv .venv
. .venv/bin/activate
pip install .
PATH="$PWD/.venv/bin:$PATH" bash demo/demo.sh
```

`demo/demo.sh` builds the fixture into `/tmp/premerge-demo/repo` (override with
`PREMERGE_DEMO_DIR`), then runs `premerge --version`, `init`, `scan` over all
six fixture branches, `gate`, `board --decide c5efeaab2=merge --decide
c72f37262=merge`, `gate` and `report`.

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

The committed cast contains only `[time, "o", text]` events, the subset of
asciicast v2 that every player accepts. asciinema 3.x may append a trailing
`[time, "x", exit_status]` event when you re-record; the reference player and
`asciinema convert` accept it, but strict v2 tools do not. If you refresh the
cast, drop that final `x` event and keep the file to `o` events only.
