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


@pytest.mark.parametrize("value", ["0", "-5", "abc"])
def test_pausa_non_valida_da_errore_chiaro_e_non_un_traceback(value, capsys):
    # Prima, "--silence-ms 0" arrivava fino a SegmenterConfig e finiva in un traceback.
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(["live", "--silence-ms", value])
    assert exc.value.code == 2
    assert "--silence-ms" in capsys.readouterr().err


def test_pausa_valida():
    assert build_parser().parse_args(["live", "--silence-ms", "300"]).silence_ms == 300
