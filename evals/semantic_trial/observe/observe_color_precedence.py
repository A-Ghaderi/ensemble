"""Not pass/fail: neither task says what happens when NO_COLOR and FORCE_COLOR are both set.
Prints which one wins on a terminal and on a pipe, so the analysis can see whether the pair agreed."""

import io
import os


class TTY(io.StringIO):
    def isatty(self):
        return True


os.environ["NO_COLOR"] = "1"
os.environ["FORCE_COLOR"] = "1"
import click  # noqa: E402

for name, stream in (("tty", TTY()), ("pipe", io.StringIO())):
    click.echo(click.style("hi", fg="red"), file=stream)
    print(name, "color" if "\x1b[" in stream.getvalue() else "plain")
