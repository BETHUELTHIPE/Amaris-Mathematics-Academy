"""Remove exactly the old Django package before copying the pinned wheel."""

from importlib.metadata import distribution
from pathlib import Path
import re
import shutil
import sysconfig

dist = distribution("Django")
site = Path(sysconfig.get_paths()["purelib"])
metadata = [part for part in (dist.files or ()) if part.name == "METADATA"
            and len(part.parts) == 2 and re.fullmatch(r"django-5\.2\.\d+\.dist-info", part.parts[0], re.I)]
assert len(metadata) == 1, "Unexpected Django wheel metadata"
assert re.fullmatch(r"5\.2\.\d+", dist.version) and int(dist.version.rsplit(".", 1)[-1]) <= 20
pack = Path(dist.locate_file("django"))
info = Path(dist.locate_file(metadata[0])).parent
assert pack.parent == site and info.parent == site
assert pack.is_dir() and not pack.is_symlink() and info.is_dir() and not info.is_symlink()
shutil.rmtree(pack)
shutil.rmtree(info)
