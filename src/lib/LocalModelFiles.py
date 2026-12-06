import shutil
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

from .Logger import show_chat_message


def download_model_files(model_dir: Path, base_url: str, filenames: tuple[str, ...], message: str) -> None:
    missing = [name for name in filenames if not (model_dir / name).is_file()]
    if missing:
        show_chat_message("info", message)
    for name in missing:
        destination = model_dir / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary_path: Path | None = None
        try:
            with urlopen(base_url + name, timeout=60) as response:
                with NamedTemporaryFile(dir=destination.parent, suffix=".part", delete=False) as temporary_file:
                    temporary_path = Path(temporary_file.name)
                    shutil.copyfileobj(response, temporary_file)
                    length = response.headers.get("Content-Length")
                    if length is not None and temporary_file.tell() != int(length):
                        raise OSError(f"Incomplete model download: {name}")
            temporary_path.replace(destination)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
