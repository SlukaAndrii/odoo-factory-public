
# Tests never read the host's private term list; they use their own synthetic one.
import os as _os
import tempfile as _tempfile

_list = _os.path.join(_tempfile.mkdtemp(prefix="factory-denylist-"), "denylist.txt")
with open(_list, "w") as _fh:
    _fh.write("# synthetic terms for tests only\n\\bacme-?corp\\b\nsecret_design_doc\n")
_os.environ["FACTORY_DENYLIST"] = _list
