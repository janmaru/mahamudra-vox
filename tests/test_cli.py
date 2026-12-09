from __future__ import annotations

import pytest

from vox.cli import build_parser


def test_live_default():
    args = build_parser().parse_args(["live"])
    assert (args.language, args.provisional_model, args.final_model, args.silence_ms) == ("it", "base", "small", 700)


def test_file_argomenti(tmp_path):
    args = build_parser().parse_args(["file", str(tmp_path), "-l", "en", "-m", "medium", "--overwrite"])
    assert (args.language, args.model, args.overwrite) == ("en", "medium", True)


@pytest.mark.parametrize("argv", [["live", "-l", "fr"], ["file", "x", "-m", "enorme"], []])
def test_argomenti_non_validi(argv):
    with pytest.raises(SystemExit):
        build_parser().parse_args(argv)
