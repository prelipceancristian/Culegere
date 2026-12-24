from culegere import cli


def test_cli_list_empty_bank(tmp_path, capsys):
    bank_dir = tmp_path / "bank"
    assert cli.main(["list", "--bank", str(bank_dir)]) == 0
    out = capsys.readouterr().out
    assert "Nicio sursă importată." in out


def test_cli_import_missing_file(tmp_path, capsys):
    bank_dir = tmp_path / "bank"
    code = cli.main(["import", str(tmp_path / "missing.pdf"), "--bank", str(bank_dir)])
    assert code == 1
    assert "Eroare:" in capsys.readouterr().out


def test_cli_import_empty_directory(tmp_path, capsys):
    folder = tmp_path / "empty"
    folder.mkdir()
    (folder / "notes.txt").write_text("not a pdf", encoding="utf-8")
    code = cli.main(["import", str(folder), "--bank", str(tmp_path / "bank")])
    assert code == 1
    assert "Niciun PDF găsit." in capsys.readouterr().out
