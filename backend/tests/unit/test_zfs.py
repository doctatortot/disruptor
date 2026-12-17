"""ZFSManager error handling (no real ZFS required)."""

import pytest

from app.utils.zfs import ZFSError, ZFSManager


@pytest.mark.zfs  # opt out of the fake so the real _run_command is exercised
def test_missing_zfs_binary_raises_zfs_error():
    with pytest.raises(ZFSError, match="not found"):
        ZFSManager(media_pool="nopool")._run_command(
            ["zfs-binary-that-does-not-exist", "list"]
        )


def test_fake_zfs_records_commands(fake_zfs):
    ZFSManager(media_pool="testpool").create_dataset("tenants/abc", quota=10)
    assert fake_zfs, "create_dataset should issue a zfs command"
    assert fake_zfs[0][:2] == ["zfs", "create"]
