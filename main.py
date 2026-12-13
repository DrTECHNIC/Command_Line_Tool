import csv
import os
import subprocess
from pathlib import Path
from typing import NamedTuple, Tuple

from PIL import Image


class CommitData(NamedTuple):
    parents: Tuple[str, ...]
    files: Tuple[str, ...]
    folders: Tuple[str, ...]


def parse(config_file="config.csv"):
    paths = {}
    with open(config_file, 'r') as file:
        reader = csv.reader(file, delimiter=';')
        for line in reader:
            if len(line) >= 2:
                key, value = line[0].strip(), line[1].strip()
                if key == "visualizer_path":
                    paths[key] = os.path.abspath(value)
                else:
                    paths[key] = value
    return paths["visualizer_path"], paths["repository_path"]


def git_clone(repository_url, repository_path):
    if not os.path.exists(repository_path):
        subprocess.run(["git", "clone", repository_url, repository_path], check=True)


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
    source = Path(plantuml_path).resolve()
    source.write_text(plantuml_text, encoding="utf-8")
    subprocess.run(["java", "-jar", visualizer_path, "-charset", "UTF-8", str(source)],
                   check=True)
    with Image.open(source.with_suffix(".png")) as image:
        image.show()


if __name__ == "__main__":
    visualizer_path, repository_url = parse()
    name_of_repository = repository_url.strip().split('/')[-1]
    git_clone(repository_url, name_of_repository)
    visualize(build_plantuml(get_commit_data(name_of_repository)), visualizer_path)
