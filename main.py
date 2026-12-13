import argparse
import csv
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NamedTuple, Tuple
from urllib.parse import urlsplit

from PIL import Image


class CommitData(NamedTuple):
    parents: Tuple[str, ...]
    files: Tuple[str, ...]
    folders: Tuple[str, ...]


def _is_repository_url(value):
    if "://" not in value:
        return False
    url = urlsplit(value)
    if url.scheme == "file" and url.path:
        return True
    if url.scheme in ("http", "https", "ssh", "git") and url.hostname:
        return True
    raise ValueError(f"Некорректный URL репозитория: {value}")


def parse(config_file="config.csv"):
    """Читает CSV; относительные пути разрешаются от каталога конфигурации."""
    config = Path(config_file).resolve()
    paths = {}
    required = {"visualizer_path", "repository_path"}
    with config.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source, delimiter=";", strict=True)
        for line in reader:
            if not line or all(not field.strip() for field in line):
                continue
            if len(line) != 2:
                raise ValueError(f"Строка {reader.line_num}: ожидаются два поля CSV.")
            key, value = (field.strip() for field in line)
            if key not in required or key in paths or not value or "\0" in value:
                raise ValueError(f"Строка {reader.line_num}: некорректный или повторный параметр {key!r}.")
            paths[key] = value
    if paths.keys() != required:
        raise ValueError("Обязательные параметры: visualizer_path и repository_path.")
    visualizer = (config.parent / paths["visualizer_path"]).resolve()
    if not visualizer.is_file():
        raise FileNotFoundError(f"Файл визуализатора не найден: {visualizer}")
    repository = paths["repository_path"]
    if not _is_repository_url(repository):
        local_path = (config.parent / repository).resolve()
        if not local_path.is_dir():
            raise FileNotFoundError(f"Каталог репозитория не найден: {local_path}")
        repository = str(local_path)
    return str(visualizer), repository


def git_clone(repository_url, repository_path):
    """Клонирует историю без извлечения файлов в новый каталог."""
    if Path(repository_path).exists() or Path(repository_path).is_symlink():
        raise FileExistsError(f"Каталог назначения уже существует: {repository_path}")
    subprocess.run(["git", "clone", "--no-checkout", "--", os.fspath(repository_url),
                    os.fspath(repository_path)], check=True, capture_output=True)


def get_commit_data(repository_path):
    """Читает родительские связи и снимки деревьев всех доступных коммитов."""
    git = ["git", "-C", os.fspath(repository_path)]
    history = subprocess.run(
        git + ["rev-list", "--all", "--parents", "--topo-order"],
        check=True, capture_output=True,
    )
    commits = {}
    for line in history.stdout.decode("ascii").splitlines():
        commit, *parents = line.split()
        tree = subprocess.run(
            git + ["ls-tree", "-r", "-t", "--full-tree", "-z", commit],
            check=True, capture_output=True,
        )
        files = []
        folders = []
        for entry in tree.stdout.split(b"\0"):
            if not entry:
                continue
            metadata, raw_path = entry.split(b"\t", 1)
            _, object_type, _ = metadata.split()
            path = raw_path.decode("utf-8", errors="surrogateescape")
            if object_type in (b"tree", b"commit"):
                # Gitlink (подмодуль) представляет каталог без его внутреннего дерева.
                folders.append(path)
            else:
                files.append(path)
        commits[commit] = CommitData(tuple(parents), tuple(sorted(files)),
                                     tuple(sorted(folders)))
    return commits


def _plantuml_label(path):
    """Экранирует символы разметки, не меняя исходный путь в модели."""
    label = []
    for char in path:
        if char.isalnum() or char in " .-/":
            label.append(char)
        elif 0xDC80 <= ord(char) <= 0xDCFF:
            label.append(f"<U+005C>x{ord(char) - 0xDC00:02X}")
        elif not char.isprintable():
            label.append(f"<U+005C>u{ord(char):04X}")
        else:
            label.append(f"<U+{ord(char):04X}>")
    return "".join(label)


def build_plantuml(commit_data):
    """Строит ориентированный граф: от коммита к каждому его родителю."""
    lines = ["@startuml"]
    if not commit_data:
        lines.append('note "Нет коммитов" as empty_repository')
    for commit, snapshot in commit_data.items():
        node_id = f"commit_{commit}"
        lines.append(f'package "{commit}" as {node_id} {{')
        for index, folder in enumerate(sorted(snapshot.folders)):
            lines.append(f'  folder "{_plantuml_label(folder)}" as {node_id}_d{index}')
        for index, file in enumerate(sorted(snapshot.files)):
            lines.append(f'  file "{_plantuml_label(file)}" as {node_id}_f{index}')
        if not snapshot.files and not snapshot.folders:
            lines.append(f'  rectangle "Нет файлов и папок" as {node_id}_empty')
        lines.append("}")
    for commit, snapshot in commit_data.items():
        for parent in snapshot.parents:
            lines.append(f"commit_{commit} --> commit_{parent}")
    lines.append("@enduml")
    return "\n".join(lines) + "\n"


def visualize(plantuml_text, visualizer_path, plantuml_path="dependencies.puml"):
    """Генерирует PNG и открывает его; не использует устаревший результат."""
    source = Path(plantuml_path).resolve()
    image_path = source.with_suffix(".png")
    # Временный каталог сохраняет предыдущий результат при ошибке Java.
    with TemporaryDirectory(dir=source.parent) as directory:
        temporary_source = Path(directory) / source.name
        temporary_image = temporary_source.with_suffix(".png")
        temporary_source.write_text(plantuml_text, encoding="utf-8")
        subprocess.run(["java", "-jar", os.fspath(visualizer_path), "-charset", "UTF-8",
                        "-tpng", str(temporary_source)], check=True, capture_output=True)
        with Image.open(temporary_image) as image:
            image.load()
        temporary_source.replace(source)
        temporary_image.replace(image_path)
    with Image.open(image_path) as image:
        image.show()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Визуализация зависимостей коммитов Git")
    parser.add_argument("config", nargs="?", default="config.csv", help="Путь к конфигурации CSV")
    args = parser.parse_args(argv)
    try:
        config = Path(args.config).resolve()
        visualizer_path, repository = parse(config)
        if _is_repository_url(repository):
            with TemporaryDirectory() as directory:
                clone = Path(directory) / "repository"
                git_clone(repository, clone)
                commits = get_commit_data(clone)
        else:
            commits = get_commit_data(repository)
        visualize(build_plantuml(commits), visualizer_path, config.parent / "dependencies.puml")
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or b"").decode("utf-8", errors="replace").strip()
        print(f"Ошибка выполнения {exc.cmd[0]} (код {exc.returncode}): {detail}", file=sys.stderr)
        return 1
    except (OSError, ValueError, csv.Error) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
