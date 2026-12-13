"""Интеграционные проверки с поставляемым PlantUML.jar."""

from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from main import CommitData, build_plantuml, visualize


@pytest.mark.parametrize("commits", [
    {},
    {
        "a" * 40: CommitData((), ("README.md",), ()),
        "b" * 40: CommitData(("a" * 40,), ("README.md", "папка/file#1.txt"), ("папка",)),
    },
], ids=["empty-repository", "commit-dependencies"])
def test_render_with_bundled_plantuml(tmp_path, commits):
    jar = Path(__file__).with_name("PlantUML.jar")
    assert jar.is_file(), "PlantUML.jar отсутствует в репозитории"
    source = tmp_path / "dependencies.puml"
    diagram = build_plantuml(commits)

    # Отключаем только запуск внешнего просмотрщика, а не генерацию изображения.
    with patch.object(Image.Image, "show") as show:
        visualize(diagram, jar, source)
        show.assert_called_once_with()

    assert source.read_text(encoding="utf-8") == diagram
    with Image.open(source.with_suffix(".png")) as image:
        assert image.format == "PNG"
        assert image.width > 0 and image.height > 0
        image.verify()
