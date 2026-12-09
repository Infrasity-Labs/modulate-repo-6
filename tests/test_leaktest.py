import argparse
import json

from redaction_gateway.leaktest import run


def args(tmp_path, **kw):
    base = dict(
        fixtures=None, clips=None, velma="mock", scenario="redact", speed=40.0, concurrency=3,
        check_audio=False, report=str(tmp_path / "report.json"),
    )  # fmt: skip
    return argparse.Namespace(**{**base, **kw})


async def test_clean_gateway_passes_on_every_fixture_clip(tmp_path, manifest, capsys):
    assert await run(args(tmp_path)) == 0
    report = json.loads((tmp_path / "report.json").read_text())
    assert len(report["clips"]) == len(manifest) and report["leaks"] == []
    assert all(c["tags"] >= 1 for c in report["clips"])
    assert "PASS: 0 leak(s)" in capsys.readouterr().out


async def test_a_value_left_in_the_transcript_fails_the_build(tmp_path, capsys):
    assert await run(args(tmp_path, scenario="leak", clips=["PLN-01", "ARC-01"])) == 1
    report = json.loads((tmp_path / "report.json").read_text())
    surfaces = {leak["surface"] for leak in report["leaks"]}
    # the same raw value is caught on the wire and in every sink it was handed to
    assert {"wire (what the caller received)", "files (transcripts, LLM summaries)", "webhook bodies", "LLM requests"} <= surfaces
    assert "FAIL" in capsys.readouterr().out


async def test_a_blocked_call_is_not_reported_as_clean(tmp_path):
    assert await run(args(tmp_path, scenario="credits", clips=["PLN-01"])) == 1
