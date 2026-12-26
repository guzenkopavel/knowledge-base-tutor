import os
import stat

from scripts.learning_lab.owned_tree import remove_owned_tree


def test_owned_tree_removes_readonly_directories_without_following_links(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    target = outside / "shared"
    target.write_text("shared")
    target.chmod(0o444)
    outside.chmod(0o555)
    owned = tmp_path / "owned"
    runtime = owned / "runtime"
    runtime.mkdir(parents=True)
    (runtime / "file").write_text("temporary")
    (runtime / "file").chmod(0o444)
    (runtime / "external-file").symlink_to(target)
    (runtime / "external-dir").symlink_to(outside, target_is_directory=True)
    runtime.chmod(0o555)
    owned.chmod(0o555)
    try:
        remove_owned_tree(owned)
        assert not owned.exists()
        assert target.read_text() == "shared"
        assert stat.S_IMODE(target.stat().st_mode) == 0o444
        assert stat.S_IMODE(outside.stat().st_mode) == 0o555
        assert target.stat().st_uid == os.getuid()
    finally:
        outside.chmod(0o755)
