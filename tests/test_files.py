from __future__ import annotations

from pathlib import Path

import pytest

from vox.files import collect_audio_files, output_names, transcribe_files
from vox.transcriber import Cancelled, Transcription


class FakeFileSTT:
    def __init__(self, texts: dict[str, str] | None = None, fail: set[str] | None = None) -> None:
        self.texts = texts or {}
        self.fail = fail or set()
        self.seen: list[tuple[str, str, str | None]] = []

    def transcribe_file(self, path, *, model, language, should_cancel=None, on_progress=None):
        self.seen.append((path.name, model, language))
        if path.name in self.fail:
            raise RuntimeError("file illeggibile")
        if on_progress:
            on_progress(0.5)
        return Transcription(self.texts.get(path.name, f"testo di {path.name}"), "it", 0.99, 0.1)


def make(tmp_path: Path, *names: str) -> Path:
    folder = tmp_path / "audio"
    folder.mkdir()
    for name in names:
        (folder / name).write_bytes(b"x")
    return folder


def test_file_singolo_con_qualunque_estensione(tmp_path):
    src = tmp_path / "nota.webm"
    src.write_bytes(b"x")
    out = tmp_path / "out"
    result = transcribe_files(src, out, stt=FakeFileSTT(), model="small", language="it")
    assert (out / "nota.txt").read_text(encoding="utf-8") == "testo di nota.webm\n"
    assert result.summary() == "Trascritti 1/1 file."


def test_cartella_solo_estensioni_audio_in_ordine(tmp_path):
    folder = make(tmp_path, "b.MP3", "a.wav", "note.txt", "c.jpg")
    assert [p.name for p in collect_audio_files(folder)] == ["a.wav", "b.MP3"]


def test_parametri_passati_al_trascrittore(tmp_path):
    folder = make(tmp_path, "a.wav")
    stt = FakeFileSTT()
    transcribe_files(folder, tmp_path / "o", stt=stt, model="medium", language=None)
    assert stt.seen == [("a.wav", "medium", None)]


def test_file_gia_trascritti_saltati_salvo_overwrite(tmp_path):
    folder = make(tmp_path, "a.wav")
    out = tmp_path / "out"
    transcribe_files(folder, out, stt=FakeFileSTT({"a.wav": "uno"}), model="small", language="it")
    second = transcribe_files(folder, out, stt=FakeFileSTT({"a.wav": "due"}), model="small", language="it")
    assert second.written == [] and len(second.skipped) == 1
    assert (out / "a.txt").read_text(encoding="utf-8") == "uno\n"
    transcribe_files(folder, out, stt=FakeFileSTT({"a.wav": "due"}), model="small", language="it", overwrite=True)
    assert (out / "a.txt").read_text(encoding="utf-8") == "due\n"


def test_stesso_nome_con_estensioni_diverse_non_si_sovrascrive(tmp_path):
    folder = make(tmp_path, "a.mp3", "a.wav")
    names = output_names(collect_audio_files(folder))
    assert sorted(names.values()) == ["a.mp3.txt", "a.wav.txt"]
    result = transcribe_files(folder, tmp_path / "o", stt=FakeFileSTT(), model="small", language="it")
    assert len(result.written) == 2


def test_un_errore_non_ferma_gli_altri_file(tmp_path):
    folder = make(tmp_path, "a.wav", "b.wav", "c.wav")
    messages: list[tuple[str, str]] = []
    result = transcribe_files(
        folder, tmp_path / "o", stt=FakeFileSTT(fail={"b.wav"}), model="small", language="it",
        log=lambda m, level="info": messages.append((level, m)),
    )
    assert [p.name for p in result.written] == ["a.txt", "c.txt"]
    assert result.errors == 1
    assert any(level == "error" and "b.wav" in m for level, m in messages)
    assert "errori 1" in result.summary()


def test_errore_di_scrittura_non_ferma_il_lotto(tmp_path):
    folder = make(tmp_path, "a.wav", "b.wav")
    out = tmp_path / "out"
    (out / "a.txt").mkdir(parents=True)     # un file non si può scrivere dove c'è già una cartella
    messages: list[tuple[str, str]] = []
    result = transcribe_files(
        folder, out, stt=FakeFileSTT(), model="small", language="it", overwrite=True,
        log=lambda m, level="info": messages.append((level, m)),
    )
    assert [p.name for p in result.written] == ["b.txt"]
    assert result.errors == 1
    assert any(level == "error" and "scrittura non riuscita" in m for level, m in messages)


def test_cartella_di_output_non_creabile_da_errore_chiaro(tmp_path):
    folder = make(tmp_path, "a.wav")
    blocker = tmp_path / "file.txt"
    blocker.write_text("x")
    with pytest.raises(ValueError, match="cartella di output"):
        transcribe_files(folder, blocker / "sotto", stt=FakeFileSTT(), model="small", language="it")


def test_testo_vuoto_non_crea_il_file(tmp_path):
    folder = make(tmp_path, "muto.wav")
    out = tmp_path / "o"
    result = transcribe_files(folder, out, stt=FakeFileSTT({"muto.wav": ""}), model="small", language="it")
    assert result.errors == 1 and not (out / "muto.txt").exists()


def test_annullamento_lascia_i_file_gia_fatti(tmp_path):
    folder = make(tmp_path, "a.wav", "b.wav")
    out = tmp_path / "o"

    def cancel() -> bool:
        return (out / "a.txt").exists()

    with pytest.raises(Cancelled):
        transcribe_files(folder, out, stt=FakeFileSTT(), model="small", language="it", should_cancel=cancel)
    assert (out / "a.txt").exists() and not (out / "b.txt").exists()


def test_progresso_cresce_fino_a_uno(tmp_path):
    folder = make(tmp_path, "a.wav", "b.wav")
    values: list[float] = []
    transcribe_files(folder, tmp_path / "o", stt=FakeFileSTT(), model="small", language="it",
                     progress=lambda f, text: values.append(f))
    assert values == sorted(values) and values[-1] == 1.0


def test_percorso_inesistente_e_cartella_vuota(tmp_path):
    with pytest.raises(FileNotFoundError):
        transcribe_files(tmp_path / "manca", tmp_path / "o", stt=FakeFileSTT(), model="small", language="it")
    (tmp_path / "vuota").mkdir()
    with pytest.raises(ValueError):
        transcribe_files(tmp_path / "vuota", tmp_path / "o", stt=FakeFileSTT(), model="small", language="it")
