"""App passes (rrotord/passes.py): signed by this node's key, kept on /data, for one app and PASS_SECONDS; anything
else, a pass of another node or app, an expired one or one whose body is not a pass, opens nothing."""

from __future__ import annotations

from rrotord import passes
from rrotord.passes import Passes


def test_a_pass_opens_its_app_alone_while_it_lasts_and_the_key_outlives_the_daemon(tmp_path):
    at = [1000.0]
    made = Passes(tmp_path, clock=lambda: at[0])
    token = made.mint("board", {"type": "sign-in", "sub": "u1", "role": "", "email": "x@y"}, 2)
    assert made.read(token, "board") == {"actor": {"type": "sign-in", "sub": "u1"}, "version": 2}
    assert made.read(token, "other") is None and made.read("nodot", "board") is None
    again = Passes(tmp_path, clock=lambda: at[0])  # the daemon started again: the same key, from /data
    assert again.read(token, "board") is not None and (tmp_path / passes.KEY_FILE).stat().st_mode & 0o777 == 0o600
    assert Passes(tmp_path / "elsewhere").read(token, "board") is None  # another node's
    at[0] += passes.PASS_SECONDS + 1
    assert made.read(token, "board") is None


def test_a_signed_body_that_is_not_a_pass_opens_nothing(tmp_path):
    made = Passes(tmp_path)
    for raw in (b"not json", b"[1]"):
        body = passes._b64(raw)
        assert made.read(f"{body}.{made._sign(body)}", "board") is None


def test_the_shim_goes_after_the_head_or_first():
    with_head = passes.marked(b"<html><head lang=en><title>x</title>", "/apps/a/", "/apps/a/@t/")
    assert with_head.startswith(b'<html><head lang=en><meta name="referrer"')
    assert passes.marked(b"<p>hi</p>", "/apps/a/", "/apps/a/@t/").endswith(b"</script><p>hi</p>")
