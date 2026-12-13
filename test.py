"""Проверки графа зависимостей на независимых локальных репозиториях."""

import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from main import CommitData, build_plantuml, get_commit_data, git_clone, parse, visualize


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
    config.write_text("visualizer_path;PlantUML.jar\nrepository_path;https://example.invalid/repo\n",
                      encoding="ascii")
    assert parse(config) == (str(tmp_path / "PlantUML.jar"), "https://example.invalid/repo")


def test_git_clone(repository, tmp_path):
    (repository / "file.txt").write_text("sample", encoding="utf-8")
    head = commit(repository, "initial")
    target = tmp_path / "clone"
    git_clone(str(repository), str(target))
    assert git(target, "rev-parse", "HEAD") == head
    git_clone(str(repository), str(target))
    assert (target / "file.txt").read_text(encoding="utf-8") == "sample"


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

    def render(command, *, check):
        assert command == ["java", "-jar", jar, "-charset", "UTF-8", str(source)]
        assert check
        assert source.read_text(encoding="utf-8") == diagram
        with Image.new("RGB", (2, 2)) as image:
            image.save(source.with_suffix(".png"))

    monkeypatch.setattr("main.subprocess.run", render)
    with patch.object(Image.Image, "show") as show:
        visualize(diagram, jar, source)
        show.assert_called_once_with()
    assert source.with_suffix(".png").is_file()
