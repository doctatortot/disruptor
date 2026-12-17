"""
ZFS Utilities

Python wrappers for ZFS commands.
"""

import re
import subprocess
from typing import Optional
from pathlib import Path

from app.config import settings


class ZFSError(Exception):
    """ZFS operation failed"""

    pass


class ZFSValidationError(ValueError):
    """Invalid ZFS name"""

    pass


# Strict patterns for ZFS names to prevent command injection
# Only allow lowercase alphanumeric, hyphens, underscores, and forward slashes for paths
DATASET_NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_/-]*$")
SNAPSHOT_NAME_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]*$")

# Our own ZFS user properties only; values restricted to a safe charset.
USER_PROP_KEY_PATTERN = re.compile(r"^com\.disruptor:[a-z_]+$")
USER_PROP_VALUE_PATTERN = re.compile(r"^[A-Za-z0-9_.:+-]{1,128}$")

# What `zfs create` prints when run by a non-root (delegated) user on Linux.
MOUNT_NEEDS_ROOT = "may only be mounted by root"


def _validate_user_property(key: str) -> str:
    if not USER_PROP_KEY_PATTERN.match(key):
        raise ZFSValidationError(f"Not a com.disruptor: user property: {key!r}")
    return key


# Maximum lengths for safety
MAX_DATASET_NAME_LENGTH = 255
MAX_SNAPSHOT_NAME_LENGTH = 64


def validate_dataset_name(name: str) -> str:
    """
    Validate and sanitize a ZFS dataset name.

    Args:
        name: Dataset name to validate

    Returns:
        Validated dataset name

    Raises:
        ZFSValidationError: If name contains invalid characters
    """
    if not name:
        raise ZFSValidationError("Dataset name cannot be empty")

    if len(name) > MAX_DATASET_NAME_LENGTH:
        raise ZFSValidationError(
            f"Dataset name too long (max {MAX_DATASET_NAME_LENGTH} characters)"
        )

    # Check for path traversal attempts
    if ".." in name or name.startswith("/") or name.endswith("/"):
        raise ZFSValidationError("Invalid dataset name: path traversal not allowed")

    if not DATASET_NAME_PATTERN.match(name):
        raise ZFSValidationError(
            f"Invalid dataset name: '{name}'. "
            "Use only lowercase letters, numbers, hyphens, underscores, and forward slashes."
        )

    return name


def validate_snapshot_name(name: str) -> str:
    """
    Validate and sanitize a ZFS snapshot name.

    Args:
        name: Snapshot name to validate

    Returns:
        Validated snapshot name

    Raises:
        ZFSValidationError: If name contains invalid characters
    """
    if not name:
        raise ZFSValidationError("Snapshot name cannot be empty")

    if len(name) > MAX_SNAPSHOT_NAME_LENGTH:
        raise ZFSValidationError(
            f"Snapshot name too long (max {MAX_SNAPSHOT_NAME_LENGTH} characters)"
        )

    if not SNAPSHOT_NAME_PATTERN.match(name):
        raise ZFSValidationError(
            f"Invalid snapshot name: '{name}'. "
            "Use only alphanumeric characters, hyphens, and underscores."
        )

    return name


class ZFSManager:
    """ZFS command wrapper for dataset management"""

    def __init__(self, media_pool: str = None):
        self.media_pool = media_pool or settings.zfs_media_pool

    def _run_command(self, cmd: list[str]) -> subprocess.CompletedProcess:
        """
        Run ZFS command and handle errors.

        Args:
            cmd: Command as list of strings

        Returns:
            CompletedProcess result

        Raises:
            ZFSError: If command fails
        """
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, check=True)
            return result
        except subprocess.CalledProcessError as e:
            raise ZFSError(f"ZFS command failed: {e.stderr}") from e
        except FileNotFoundError as e:
            raise ZFSError(f"ZFS binary not found: {cmd[0]}") from e

    def create_dataset(
        self,
        dataset_name: str,
        quota: Optional[int] = None,
        compression: str = "lz4",
        recordsize: str = "1M",
        atime: bool = False,
        properties: Optional[dict] = None,
    ) -> None:
        """
        Create ZFS dataset with optimized settings.

        Args:
            dataset_name: Dataset path (e.g., "tenants/my-radio")
            quota: Quota in GB (optional)
            compression: Compression algorithm (lz4, gzip, zstd, off)
            recordsize: Record size (1M for large media files)
            atime: Enable access time tracking
            properties: Additional ZFS properties

        Raises:
            ZFSError: If dataset creation fails
            ZFSValidationError: If dataset name is invalid
        """
        # Validate dataset name to prevent command injection
        dataset_name = validate_dataset_name(dataset_name)
        full_path = f"{self.media_pool}/{dataset_name}"

        cmd = ["zfs", "create"]

        # Set properties
        cmd.extend(["-o", f"compression={compression}"])
        cmd.extend(["-o", f"recordsize={recordsize}"])
        cmd.extend(["-o", f"atime={'on' if atime else 'off'}"])

        if quota:
            cmd.extend(["-o", f"quota={quota}G"])

        # Add custom properties
        if properties:
            for key, value in properties.items():
                cmd.extend(["-o", f"{key}={value}"])

        cmd.append(full_path)

        try:
            self._run_command(cmd)
        except ZFSError as e:
            # As the unprivileged service user (delegated `zfs allow`), Linux
            # creates the dataset but refuses to mount it. That's expected:
            # ensure_mounted() has root mount it via a dedicated unit.
            if MOUNT_NEEDS_ROOT not in str(e):
                raise
        self.ensure_mounted(dataset_name)

    def dataset_exists(self, dataset_name: str) -> bool:
        full_path = f"{self.media_pool}/{validate_dataset_name(dataset_name)}"
        try:
            self._run_command(["zfs", "list", "-H", "-o", "name", full_path])
        except ZFSError as e:
            if "does not exist" in str(e):
                return False
            raise
        return True

    def is_mounted(self, dataset_name: str) -> bool:
        full_path = f"{self.media_pool}/{validate_dataset_name(dataset_name)}"
        result = self._run_command(
            ["zfs", "get", "-H", "-o", "value", "mounted", full_path]
        )
        return (result.stdout or "").strip() == "yes"

    def ensure_mounted(self, dataset_name: str) -> None:
        """
        Mount the dataset if it isn't already. Only root may mount on Linux,
        so this starts disruptor-zfs-mount@<slug>.service (polkit lets the
        service user start exactly that unit, which only runs `zfs mount`).
        """
        dataset_name = validate_dataset_name(dataset_name)
        if self.is_mounted(dataset_name):
            return
        slug = dataset_name.rsplit("/", 1)[-1]
        unit = settings.zfs_mount_unit_template.format(slug=slug)
        self._run_command(["systemctl", "start", unit])
        if not self.is_mounted(dataset_name):
            raise ZFSError(
                f"{self.media_pool}/{dataset_name} was created but could not be "
                f"mounted (check {unit})"
            )

    def get_user_property(self, dataset_name: str, key: str) -> Optional[str]:
        full_path = f"{self.media_pool}/{validate_dataset_name(dataset_name)}"
        key = _validate_user_property(key)
        result = self._run_command(["zfs", "get", "-H", "-o", "value", key, full_path])
        value = (result.stdout or "").strip()
        return None if value in ("", "-") else value

    def set_user_property(self, dataset_name: str, key: str, value: str) -> None:
        full_path = f"{self.media_pool}/{validate_dataset_name(dataset_name)}"
        key = _validate_user_property(key)
        if not USER_PROP_VALUE_PATTERN.match(value):
            raise ZFSValidationError(f"Invalid property value: {value!r}")
        self._run_command(["zfs", "set", f"{key}={value}", full_path])

    def destroy_dataset(self, dataset_name: str, recursive: bool = False) -> None:
        """
        Destroy ZFS dataset.

        Args:
            dataset_name: Dataset path
            recursive: Recursively destroy child datasets

        Raises:
            ZFSError: If destroy fails
            ZFSValidationError: If dataset name is invalid
        """
        dataset_name = validate_dataset_name(dataset_name)
        full_path = f"{self.media_pool}/{dataset_name}"
        cmd = ["zfs", "destroy"]

        if recursive:
            cmd.append("-r")

        cmd.append(full_path)

        self._run_command(cmd)

    def create_snapshot(
        self, dataset_name: str, snapshot_name: str, recursive: bool = False
    ) -> str:
        """
        Create ZFS snapshot.

        Args:
            dataset_name: Dataset path
            snapshot_name: Snapshot name (e.g., "2026-01-10-daily")
            recursive: Recursively snapshot child datasets

        Returns:
            Full snapshot path

        Raises:
            ZFSError: If snapshot fails
            ZFSValidationError: If names are invalid
        """
        dataset_name = validate_dataset_name(dataset_name)
        snapshot_name = validate_snapshot_name(snapshot_name)
        full_path = f"{self.media_pool}/{dataset_name}"
        snapshot_path = f"{full_path}@{snapshot_name}"

        cmd = ["zfs", "snapshot"]

        if recursive:
            cmd.append("-r")

        cmd.append(snapshot_path)

        self._run_command(cmd)

        return snapshot_path

    def destroy_snapshot(self, dataset_name: str, snapshot_name: str) -> None:
        """
        Destroy ZFS snapshot.

        Args:
            dataset_name: Dataset path
            snapshot_name: Snapshot name

        Raises:
            ZFSError: If destroy fails
            ZFSValidationError: If names are invalid
        """
        dataset_name = validate_dataset_name(dataset_name)
        snapshot_name = validate_snapshot_name(snapshot_name)
        snapshot_path = f"{self.media_pool}/{dataset_name}@{snapshot_name}"
        self._run_command(["zfs", "destroy", snapshot_path])

    def list_snapshots(self, dataset_name: str) -> list[str]:
        """
        List snapshots for a dataset.

        Args:
            dataset_name: Dataset path

        Returns:
            List of snapshot names

        Raises:
            ZFSError: If listing fails
            ZFSValidationError: If dataset name is invalid
        """
        dataset_name = validate_dataset_name(dataset_name)
        full_path = f"{self.media_pool}/{dataset_name}"

        cmd = ["zfs", "list", "-t", "snapshot", "-H", "-o", "name", "-r", full_path]

        result = self._run_command(cmd)

        # Parse output: lines like "pool/dataset@snapshot"
        snapshots = []
        for line in result.stdout.strip().split("\n"):
            if line and "@" in line:
                snapshot_name = line.split("@")[1]
                snapshots.append(snapshot_name)

        return snapshots

    def set_quota(self, dataset_name: str, quota_gb: int) -> None:
        """
        Set storage quota for dataset.

        Args:
            dataset_name: Dataset path
            quota_gb: Quota in GB

        Raises:
            ZFSError: If setting quota fails
            ZFSValidationError: If dataset name is invalid
        """
        dataset_name = validate_dataset_name(dataset_name)
        full_path = f"{self.media_pool}/{dataset_name}"
        self._run_command(["zfs", "set", f"quota={quota_gb}G", full_path])

    def get_properties(self, dataset_name: str) -> dict:
        """
        Get ZFS properties for dataset.

        Args:
            dataset_name: Dataset path

        Returns:
            Dictionary of properties

        Raises:
            ZFSError: If get fails
            ZFSValidationError: If dataset name is invalid
        """
        dataset_name = validate_dataset_name(dataset_name)
        full_path = f"{self.media_pool}/{dataset_name}"

        cmd = [
            "zfs",
            "get",
            "-H",
            "-p",  # Parseable output
            "used,available,quota,compressratio,referenced",
            full_path,
        ]

        result = self._run_command(cmd)

        properties = {}
        for line in result.stdout.strip().split("\n"):
            if line:
                parts = line.split("\t")
                if len(parts) >= 3:
                    prop_name = parts[1]
                    prop_value = parts[2]
                    properties[prop_name] = prop_value

        return properties

    def send_snapshot(
        self,
        dataset_name: str,
        snapshot_name: str,
        output_file: Path,
        incremental_from: Optional[str] = None,
    ) -> None:
        """
        Send ZFS snapshot to file (for export/migration).

        Args:
            dataset_name: Dataset path
            snapshot_name: Snapshot to send
            output_file: Output file path
            incremental_from: Previous snapshot for incremental send

        Raises:
            ZFSError: If send fails
            ZFSValidationError: If names are invalid
        """
        dataset_name = validate_dataset_name(dataset_name)
        snapshot_name = validate_snapshot_name(snapshot_name)
        if incremental_from:
            incremental_from = validate_snapshot_name(incremental_from)

        snapshot_path = f"{self.media_pool}/{dataset_name}@{snapshot_name}"

        cmd = ["zfs", "send"]

        if incremental_from:
            cmd.extend(["-i", f"{self.media_pool}/{dataset_name}@{incremental_from}"])

        cmd.append(snapshot_path)

        # Redirect to file
        with open(output_file, "wb") as f:
            try:
                subprocess.run(
                    cmd, stdout=f, stderr=subprocess.PIPE, check=True, text=False
                )
            except subprocess.CalledProcessError as e:
                raise ZFSError(f"ZFS send failed: {e.stderr.decode()}") from e

    def receive_snapshot(
        self, input_file: Path, target_dataset: str, force: bool = False
    ) -> None:
        """
        Receive ZFS snapshot from file.

        Args:
            input_file: Input file path
            target_dataset: Target dataset path
            force: Force receive (rollback if necessary)

        Raises:
            ZFSError: If receive fails
            ZFSValidationError: If dataset name is invalid
        """
        target_dataset = validate_dataset_name(target_dataset)
        full_path = f"{self.media_pool}/{target_dataset}"

        cmd = ["zfs", "receive"]

        if force:
            cmd.append("-F")

        cmd.append(full_path)

        # Read from file
        with open(input_file, "rb") as f:
            try:
                subprocess.run(
                    cmd, stdin=f, stderr=subprocess.PIPE, check=True, text=False
                )
            except subprocess.CalledProcessError as e:
                raise ZFSError(f"ZFS receive failed: {e.stderr.decode()}") from e
