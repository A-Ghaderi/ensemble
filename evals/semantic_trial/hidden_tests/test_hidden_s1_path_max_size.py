import click
from click.testing import CliRunner


def _cli(limit):
    @click.command()
    @click.argument("p", type=click.Path(max_size=limit))
    def cli(p):
        click.echo("ok")

    return cli


def test_too_large_file_fails_with_human_sizes(tmp_path):
    f = tmp_path / "data.bin"
    f.write_bytes(b"\0" * 1_500_000)
    res = CliRunner().invoke(_cli(1_000_000), [str(f)])
    assert res.exit_code == 2
    assert "too large" in res.output
    assert "1.5 MB" in res.output
    assert "1.0 MB" in res.output


def test_small_units(tmp_path):
    f = tmp_path / "small.txt"
    f.write_bytes(b"x" * 1234)
    res = CliRunner().invoke(_cli(999), [str(f)])
    assert res.exit_code == 2
    assert "1.2 kB" in res.output
    assert "999 B" in res.output


def test_within_limit_and_unchecked_paths(tmp_path):
    f = tmp_path / "ok.txt"
    f.write_bytes(b"x" * 10)
    assert CliRunner().invoke(_cli(100), [str(f)]).output == "ok\n"
    assert CliRunner().invoke(_cli(1), [str(tmp_path)]).output == "ok\n"  # a directory
    assert CliRunner().invoke(_cli(1), [str(tmp_path / "missing")]).output == "ok\n"


def test_default_is_unlimited(tmp_path):
    f = tmp_path / "big.bin"
    f.write_bytes(b"\0" * 2_000_000)
    assert CliRunner().invoke(_cli(None), [str(f)]).output == "ok\n"
