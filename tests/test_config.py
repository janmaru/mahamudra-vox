from __future__ import annotations

from vox import config


def test_i_livelli_di_qualita_puntano_a_modelli_esistenti():
    for provisional, final in config.LIVE_QUALITY.values():
        assert provisional in config.MODELS and final in config.MODELS
    assert all(model in config.MODELS for model in config.FILE_QUALITY.values())
    assert config.DEFAULT_QUALITY in config.LIVE_QUALITY
    assert config.DEFAULT_QUALITY in config.FILE_QUALITY


def test_qualita_predefinita_coincide_con_i_modelli_predefiniti():
    assert config.LIVE_QUALITY[config.DEFAULT_QUALITY] == (config.DEFAULT_PROVISIONAL_MODEL, config.DEFAULT_FINAL_MODEL)
    assert config.FILE_QUALITY[config.DEFAULT_QUALITY] == config.DEFAULT_FILE_MODEL


def test_cartella_di_output_da_variabile_d_ambiente(monkeypatch, tmp_path):
    monkeypatch.setenv("VOX_OUTPUT", str(tmp_path))
    assert config.output_dir() == tmp_path


def test_cartella_di_output_di_default_si_chiama_vox(monkeypatch):
    monkeypatch.delenv("VOX_OUTPUT", raising=False)
    assert config.output_dir().name == "Vox"
