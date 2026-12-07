"""Package the index and publish it over SFTP.

Flow: tar the Tantivy dir -> upload it as ``jane-index.tar`` (fixed name; the receiving bucket
is versioned and keeps previous uploads) -> optionally call the deploy webhook.

SFTP is used instead of cloud IAM credentials. Settings come from environment variables:
JANE_SFTP_HOST, JANE_SFTP_PORT (22), JANE_SFTP_USER, JANE_SFTP_PASSWORD and/or
JANE_SFTP_KEY_FILE, JANE_SFTP_REMOTE_DIR (.), JANE_DEPLOY_WEBHOOK_URL (optional).
"""

from __future__ import annotations

import os
import posixpath
import tarfile

ARTIFACT_NAME = "jane-index.tar"


def make_tarball(index_dir: str, out_path: str) -> str:
    """Create a tar of the Tantivy index directory contents at out_path."""
    with tarfile.open(out_path, "w") as tar:
        tar.add(index_dir, arcname=".")
    return out_path


def extract_tarball(archive_path: str, dest_dir: str) -> str:
    """Extract a tar archive into dest_dir (mirrors what the server deploy does; used in tests)."""
    os.makedirs(dest_dir, exist_ok=True)
    with tarfile.open(archive_path, "r") as tar:
        tar.extractall(dest_dir, filter="data")
    return dest_dir


def sftp_upload(local_path: str, remote_name: str = ARTIFACT_NAME) -> str:
    """Upload local_path via SFTP, using a temp name + rename so a partial file is never seen."""
    import paramiko

    host = os.environ.get("JANE_SFTP_HOST", "")
    user = os.environ.get("JANE_SFTP_USER", "")
    if not host or not user:
        raise RuntimeError("JANE_SFTP_HOST and JANE_SFTP_USER must be set to upload.")
    port = int(os.environ.get("JANE_SFTP_PORT", "22"))
    remote_dir = os.environ.get("JANE_SFTP_REMOTE_DIR", ".")
    remote = posixpath.join(remote_dir, remote_name)

    transport = paramiko.Transport((host, port))
    try:
        transport.connect(
            username=user,
            password=os.environ.get("JANE_SFTP_PASSWORD") or None,
            pkey=_load_key(os.environ.get("JANE_SFTP_KEY_FILE", "")),
        )
        sftp = paramiko.SFTPClient.from_transport(transport)
        try:
            sftp.put(local_path, remote + ".part")
            try:
                sftp.posix_rename(remote + ".part", remote)
            except OSError:
                sftp.remove(remote) if _exists(sftp, remote) else None
                sftp.rename(remote + ".part", remote)
        finally:
            sftp.close()
    finally:
        transport.close()
    return remote


def _exists(sftp, path: str) -> bool:
    try:
        sftp.stat(path)
        return True
    except OSError:
        return False


def _load_key(path: str):
    if not path:
        return None
    import paramiko

    return paramiko.PKey.from_path(path)


def trigger_deploy() -> str | None:
    """POST to the deploy webhook (if configured) and return its response body."""
    url = os.environ.get("JANE_DEPLOY_WEBHOOK_URL", "")
    if not url:
        return None
    import httpx

    response = httpx.post(url, timeout=600)
    response.raise_for_status()
    return response.text


def package_and_upload(index_dir: str, tmp_dir: str | None = None) -> str:
    """Tar the index, upload it as jane-index.tar, and return the remote path."""
    tmp_dir = tmp_dir or os.path.dirname(os.path.abspath(index_dir)) or "."
    local = os.path.join(tmp_dir, ARTIFACT_NAME)
    make_tarball(index_dir, local)
    return sftp_upload(local)
