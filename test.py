"""Проверки графа зависимостей на независимых локальных репозиториях."""

import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from main import CommitData, build_plantuml, get_commit_data, git_clone, main, parse, visualize


def git(repository, *args):
    return subprocess.check_output(["git", "-C", str(repository), *args],
                                   text=True).strip()


@pytest.fixture
def repository(tmp_path):
    path = tmp_path / "repository"
    path.mkdir()
    git(path, "init", "-b", "main")
    git(path, "config", "user.name", "Test")
    git(path, "config", "user.email", "test@example.invalid")
    git(path, "config", "commit.gpgsign", "false")
    return path


def commit(repository, message):
    git(repository, "add", "--all")
    git(repository, "commit", "--allow-empty", "-m", message)
    return git(repository, "rev-parse", "HEAD")


def test_parse(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    config = tmp_path / "config.csv"
    (tmp_path / "PlantUML.jar").touch()
    config.write_text("visualizer_path;PlantUML.jar\nrepository_path;https://example.invalid/repo\n",
                      encoding="ascii")
    assert parse(config) == (str(tmp_path / "PlantUML.jar"), "https://example.invalid/repo")


def test_git_clone(repository, tmp_path):
    (repository / "file.txt").write_text("sample", encoding="utf-8")
    head = commit(repository, "initial")
    target = tmp_path / "clone"
    git_clone(str(repository), str(target))
    assert git(target, "rev-parse", "HEAD") == head
    assert not (target / "file.txt").exists()
    with pytest.raises(FileExistsError):
        git_clone(str(repository), str(target))


def test_linear_history_and_empty_commit(repository):
    (repository / "a.txt").write_text("a", encoding="utf-8")
    first = commit(repository, "first")
    (repository / "nested").mkdir()
    (repository / "nested" / "b.txt").write_text("b", encoding="utf-8")
    second = commit(repository, "second")
    third = commit(repository, "empty")
    (repository / "a.txt").unlink()
    fourth = commit(repository, "delete")
    before = Path.cwd()
    commits = get_commit_data(repository)
    assert Path.cwd() == before
    assert set(commits) == {first, second, third, fourth}
    assert commits[first] == CommitData((), ("a.txt",), ())
    assert commits[second] == CommitData((first,), ("a.txt", "nested/b.txt"), ("nested",))
    assert commits[third] == CommitData((second,), commits[second].files, ("nested",))
    assert commits[fourth] == CommitData((third,), ("nested/b.txt",), ("nested",))
    diagram = build_plantuml(commits)
    assert {line for line in diagram.splitlines() if " --> " in line} == {
        f"commit_{fourth} --> commit_{third}", f"commit_{third} --> commit_{second}",
        f"commit_{second} --> commit_{first}",
    }


def test_branches_and_merge(repository):
    (repository / "root.txt").write_text("root", encoding="utf-8")
    root = commit(repository, "root")
    git(repository, "checkout", "-b", "feature")
    (repository / "feature.txt").write_text("feature", encoding="utf-8")
    feature = commit(repository, "feature")
    git(repository, "checkout", "main")
    (repository / "main.txt").write_text("main", encoding="utf-8")
    main = commit(repository, "main")
    assert set(get_commit_data(repository)) == {root, feature, main}
    git(repository, "merge", "--no-ff", "feature", "-m", "merge")
    merge = git(repository, "rev-parse", "HEAD")
    commits = get_commit_data(repository)
    assert commits[merge].parents == (main, feature)
    assert commits[merge].files == ("feature.txt", "main.txt", "root.txt")
    assert commits[feature].parents == commits[main].parents == (root,)
    diagram = build_plantuml(commits)
    assert {line for line in diagram.splitlines() if " --> " in line} == {
        f"commit_{merge} --> commit_{main}", f"commit_{merge} --> commit_{feature}",
        f"commit_{main} --> commit_{root}", f"commit_{feature} --> commit_{root}",
    }


def test_paths_and_aliases(repository):
    (repository / "папка").mkdir()
    names = ("file#1.txt", "a_b.txt", "a.b.txt", "папка/my file.txt", "[name].txt")
    for name in names:
        (repository / name).write_text("test", encoding="utf-8")
    head = commit(repository, "paths")
    commits = get_commit_data(repository)
    assert commits[head].files == tuple(sorted(names))
    assert commits[head].folders == ("папка",)
    diagram = build_plantuml(commits)
    assert f'folder "папка" as commit_{head}_d0' in diagram
    assert 'file "file<U+0023>1.txt"' in diagram
    assert 'file "папка/my file.txt"' in diagram
    aliases = [line.rsplit(" as ", 1)[1] for line in diagram.splitlines() if line.startswith("  file ")]
    assert len(aliases) == len(set(aliases)) == len(names)
    assert diagram == build_plantuml(commits)


def test_special_labels():
    diagram = build_plantuml({"a": CommitData((), ('x"\n!include test', "a\\b", "<tag>"), ())})
    assert 'x<U+0022><U+005C>u000A<U+0021>include test' in diagram
    assert 'a<U+005C>b' in diagram
    assert '<U+003C>tag<U+003E>' in diagram
    assert not any(line.startswith("!include") for line in diagram.splitlines())


def test_empty_repository(repository):
    assert get_commit_data(repository) == {}
    assert 'note "Нет коммитов"' in build_plantuml({})


def test_empty_tree(repository):
    head = commit(repository, "empty root")
    commits = get_commit_data(repository)
    assert commits[head] == CommitData((), (), ())
    assert 'rectangle "Нет файлов и папок"' in build_plantuml(commits)


def test_not_a_repository(tmp_path):
    with pytest.raises(subprocess.CalledProcessError):
        get_commit_data(tmp_path)


def test_visualize(tmp_path, monkeypatch):
    source = tmp_path / "graph.puml"
    diagram = build_plantuml({"a": CommitData((), ("файл.txt",), ())})
    jar = str(tmp_path / "PlantUML.jar")

    def render(command, *, check, capture_output):
        temporary_source = Path(command[-1])
        assert command[:-1] == ["java", "-jar", jar, "-charset", "UTF-8", "-tpng"]
        assert check and capture_output
        assert temporary_source.parent != source.parent
        assert temporary_source.read_text(encoding="utf-8") == diagram
        with Image.new("RGB", (2, 2)) as image:
            image.save(temporary_source.with_suffix(".png"))

    monkeypatch.setattr("main.subprocess.run", render)
    with patch.object(Image.Image, "show") as show:
        visualize(diagram, jar, source)
        show.assert_called_once_with()
    assert source.read_text(encoding="utf-8") == diagram
    assert source.with_suffix(".png").is_file()


@pytest.fixture
def local_config(repository, tmp_path):
    folder = tmp_path / "config folder"
    folder.mkdir()
    (folder / "PlantUML.jar").touch()
    config = folder / "config.csv"
    config.write_text("visualizer_path;PlantUML.jar\nrepository_path;../repository\n",
                      encoding="utf-8-sig")
    return config


def test_relative_config(local_config, repository, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert parse(local_config) == (str(local_config.parent / "PlantUML.jar"), str(repository))


@pytest.mark.parametrize("content", [
    "", "visualizer_path;PlantUML.jar\n", "visualizer_path;PlantUML.jar\nrepository_path;\n",
    "visualizer_path;PlantUML.jar;extra\nrepository_path;../repository\n",
    "visualizer_path;PlantUML.jar\nvisualizer_path;other.jar\nrepository_path;../repository\n",
    "visualizer_path;PlantUML.jar\nrepository_path;../repository\nunknown;value\n",
    "visualizer_path;PlantUML.jar\nrepository_path;unsupported://host/repo\n",
])
def test_invalid_config(local_config, content):
    local_config.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError):
        parse(local_config)


def test_missing_visualizer(local_config):
    (local_config.parent / "PlantUML.jar").unlink()
    with pytest.raises(FileNotFoundError):
        parse(local_config)


def test_missing_repository(local_config):
    local_config.write_text("visualizer_path;PlantUML.jar\nrepository_path;missing\n", encoding="utf-8")
    with pytest.raises(FileNotFoundError):
        parse(local_config)


def test_main_local(local_config, repository):
    head = commit(repository, "root")
    with patch("main.visualize") as render, patch("main.git_clone") as clone:
        assert main([str(local_config)]) == 0
        clone.assert_not_called()
        diagram, jar, output = render.call_args.args
        assert f'package "{head}"' in diagram
        assert jar == str(local_config.parent / "PlantUML.jar")
        assert output == local_config.parent / "dependencies.puml"


def test_main_url(local_config, repository):
    first = commit(repository, "root")
    local_config.write_text(f"visualizer_path;PlantUML.jar\nrepository_path;{repository.as_uri()}\n",
                            encoding="utf-8")
    with patch("main.visualize") as render:
        assert main([str(local_config)]) == 0
        assert f'package "{first}"' in render.call_args.args[0]
        second = commit(repository, "next")
        assert main([str(local_config)]) == 0
        assert f'package "{second}"' in render.call_args.args[0]
    assert not (local_config.parent / "repository").exists()


def test_main_bad_config(tmp_path, capsys):
    assert main([str(tmp_path / "missing.csv")]) == 1
    assert "Ошибка:" in capsys.readouterr().err


def test_main_git_error(local_config, tmp_path, capsys):
    folder = tmp_path / "not a repository"
    folder.mkdir()
    local_config.write_text("visualizer_path;PlantUML.jar\nrepository_path;../not a repository\n",
                            encoding="utf-8")
    with patch("main.visualize") as render:
        assert main([str(local_config)]) == 1
        render.assert_not_called()
    assert "Ошибка выполнения git" in capsys.readouterr().err


@pytest.mark.parametrize("failure", ["java", "missing_png", "invalid_png"])
def test_visualize_failure_keeps_previous(tmp_path, monkeypatch, failure):
    source = tmp_path / "graph.puml"
    source.write_text("old", encoding="utf-8")
    image_path = source.with_suffix(".png")
    image_path.write_bytes(b"old image")

    def render(command, **kwargs):
        if failure == "java":
            raise subprocess.CalledProcessError(1, command, stderr=b"render failed")
        if failure == "invalid_png":
            Path(command[-1]).with_suffix(".png").write_bytes(b"invalid PNG")

    monkeypatch.setattr("main.subprocess.run", render)
    with patch.object(Image.Image, "show") as show:
        with pytest.raises((OSError, subprocess.CalledProcessError)):
            visualize("new", "PlantUML.jar", source)
        show.assert_not_called()
    assert source.read_text(encoding="utf-8") == "old"
    assert image_path.read_bytes() == b"old image"
    assert set(tmp_path.iterdir()) == {source, image_path}


def test_main_default_config(local_config, monkeypatch):
    monkeypatch.chdir(local_config.parent)
    with patch("main.visualize") as render:
        assert main([]) == 0
        render.assert_called_once()


def test_main_java_error(local_config, capsys):
    error = subprocess.CalledProcessError(1, ["java", "-jar"], stderr=b"render failed")
    with patch("main.visualize", side_effect=error):
        assert main([str(local_config)]) == 1
    assert "Ошибка выполнения java (код 1): render failed" in capsys.readouterr().err


def test_main_missing_java(local_config, capsys):
    with patch("main.visualize", side_effect=FileNotFoundError("java")):
        assert main([str(local_config)]) == 1
    assert "java" in capsys.readouterr().err


def test_invalid_csv(local_config, capsys):
    local_config.write_text('visualizer_path;"unclosed', encoding="utf-8")
    assert main([str(local_config)]) == 1
    assert "Ошибка:" in capsys.readouterr().err


def test_config_with_blank_lines(local_config, repository):
    local_config.write_text("\n  \n;\nvisualizer_path;PlantUML.jar\n\n"
                            "repository_path;../repository\n", encoding="utf-8")
    assert parse(local_config) == (str(local_config.parent / "PlantUML.jar"), str(repository))


def test_non_utf8_path_label():
    path = b"file-\xff.txt".decode("utf-8", errors="surrogateescape")
    diagram = build_plantuml({"a": CommitData((), (path,), ())})
    assert 'file "file-<U+005C>xFF.txt"' in diagram
    assert diagram.encode("utf-8")


def test_main_entry_point(tmp_path, monkeypatch, capsys):
    import runpy
    import sys

    entry_point = Path(__file__).with_name("main.py")
    monkeypatch.setattr(sys, "argv", [str(entry_point), str(tmp_path / "missing.csv")])
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(entry_point), run_name="__main__")
    assert exc.value.code == 1
    assert "Ошибка:" in capsys.readouterr().err
