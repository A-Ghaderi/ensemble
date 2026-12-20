# `ensemble claim --ttl` should take times like `2h`

`ensemble claim PATTERN --ttl N` takes a number of minutes only, so people write `--ttl 120` and get it
wrong. `ensemble mute --for` already understands `30m`, `4h`, `2d` (and a bare number as minutes).

Make `--ttl` accept the same forms. Don't write a second parser: use the one `mute --for` uses, so the
two commands can't drift apart. A bare number must still mean minutes, so existing scripts keep
working. A bad value should fail in the CLI with a clear message, before anything is sent.

Done when `ensemble claim src/x.py --ttl 2h` asks the server for a 120-minute claim, `--ttl 45` still
means 45 minutes, and there are tests. The claim command is in `src/ensemble/cli/commands/coordinate.py`.
