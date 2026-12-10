"""Seal/open an allowlisted CoreFetch checkpoint as one run-bound AES-256-GCM artifact.

Uses cryptography.hazmat.primitives.ciphers.aead.AESGCM (declare cryptography
as a direct dependency in the environment that runs this CLI). The GitHub
runner is Linux; dir-fd operations and O_NOFOLLOW deliberately fail closed on
platforms that cannot enforce the same file access rules.
"""

import argparse
import base64
import binascii
from contextlib import contextmanager
import json
import os
from pathlib import PurePath
import re
import secrets
import stat
import struct
import sys

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


MAGIC = b"CoreFetchCheckpoint\x01\0"
AAD_PREFIX = b"CoreFetch checkpoint artifact\0"
NONCE_BYTES = 12
TAG_BYTES = 16
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_PLAINTEXT_BYTES = 128 * 1024 * 1024
REQUIRED = frozenset({"state.json", "base-rev", "plan.json"})
ALLOWLIST = REQUIRED | frozenset({
    "catalog.json", "open-source.json", "no-source-found.json",
    "source-unverified.json", "review.json", "fdroid-review.json",
    "izzy-review.json", "report.json", "runs.json", "index.html", "summary.md",
})
_U16 = struct.Struct(">H")
_RECORD = struct.Struct(">HQ")
_REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}\Z")
_RUN_NUMBER = re.compile(r"[1-9][0-9]{0,19}\Z")
_SHA = re.compile(rb"[0-9a-fA-F]{40}(?:\r?\n)?\Z")


class EnvelopeError(ValueError):
    """Safe failure description; never includes untrusted data or secret bytes."""


def identity(environ):
    """Return AES key and unambiguous AAD for the exact GitHub attempt."""
    encoded = environ.get("COREFETCH_CHECKPOINT_KEY", "")
    if not isinstance(encoded, str) or len(encoded) != 44:
        raise EnvelopeError("checkpoint key must be exactly 32 bytes in standard base64")
    try:
        key = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise EnvelopeError("checkpoint key must be exactly 32 bytes in standard base64") from None
    if len(key) != 32 or base64.b64encode(key).decode("ascii") != encoded:
        raise EnvelopeError("checkpoint key must be exactly 32 bytes in standard base64")

    repository = environ.get("GITHUB_REPOSITORY", "")
    run_id = environ.get("GITHUB_RUN_ID", "")
    attempt = environ.get("GITHUB_RUN_ATTEMPT", "")
    if (
        not _REPOSITORY.fullmatch(repository)
        or repository.rsplit("/", 1)[1] in (".", "..")
        or not _RUN_NUMBER.fullmatch(run_id)
        or not _RUN_NUMBER.fullmatch(attempt)
    ):
        raise EnvelopeError("valid GitHub repository, run ID, and run attempt are required")
    identity_bytes = json.dumps([repository, run_id, attempt], separators=(",", ":")).encode("ascii")
    return key, AAD_PREFIX + MAGIC + identity_bytes


@contextmanager
def open_directory(path):
    """Walk each directory component without following symlinks."""
    parts = PurePath(path).parts
    if ".." in parts:
        raise EnvelopeError("path traversal is not allowed")
    absolute = bool(parts and parts[0] == "/")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    root = os.open("/" if absolute else ".", flags)
    try:
        for component in parts[1:] if absolute else parts:
            if component == ".":
                continue
            child = os.open(component, flags, dir_fd=root)
            os.close(root)
            root = child
        yield root
    finally:
        os.close(root)


def parent_of(path):
    pure = PurePath(path)
    if not pure.name or pure.name == ".." or ".." in pure.parts:
        raise EnvelopeError("invalid checkpoint path")
    return pure.parent, pure.name


def read_regular(fd, name, limit):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=fd), "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise EnvelopeError("checkpoint inputs must be regular, single-link files")
        if info.st_size > limit:
            raise EnvelopeError("checkpoint exceeds a configured size limit")
        data = handle.read(limit + 1)
        if len(data) > limit:
            raise EnvelopeError("checkpoint exceeds a configured size limit")
        return data


def validate_names(names):
    names = set(names)
    if not REQUIRED.issubset(names):
        raise EnvelopeError("checkpoint is missing required files")
    if not names.issubset(ALLOWLIST):
        raise EnvelopeError("checkpoint contains an unapproved file")


def validate_contents(files):
    if not _SHA.fullmatch(files["base-rev"]):
        raise EnvelopeError("base-rev must contain a 40-digit hexadecimal revision")
    for name in ("state.json", "plan.json"):
        try:
            entry = json.loads(files[name])
        except (ValueError, UnicodeError, RecursionError):
            raise EnvelopeError("invalid required checkpoint JSON") from None
        if not isinstance(entry, (dict, list)):
            raise EnvelopeError("invalid required checkpoint JSON")


def pack(stage_dir):
    with open_directory(stage_dir) as descriptor:
        names = sorted(os.listdir(descriptor))
        validate_names(names)
        parts = [_U16.pack(len(names))]
        size = _U16.size
        files = {}
        for name in names:
            name_bytes = name.encode("ascii")
            available = MAX_PLAINTEXT_BYTES - size - _RECORD.size - len(name_bytes)
            if available < 0:
                raise EnvelopeError("checkpoint exceeds a configured size limit")
            data = read_regular(descriptor, name, min(MAX_FILE_BYTES, available))
            files[name] = data
            size += _RECORD.size + len(name_bytes) + len(data)
            parts.extend((_RECORD.pack(len(name_bytes), len(data)), name_bytes, data))
        validate_contents(files)
        return b"".join(parts)


def unpack(payload):
    if len(payload) < _U16.size or len(payload) > MAX_PLAINTEXT_BYTES:
        raise EnvelopeError("invalid authenticated checkpoint manifest")
    count = _U16.unpack_from(payload)[0]
    if count < len(REQUIRED) or count > len(ALLOWLIST):
        raise EnvelopeError("invalid authenticated checkpoint manifest")
    cursor = _U16.size
    files = {}
    for _ in range(count):
        if len(payload) - cursor < _RECORD.size:
            raise EnvelopeError("invalid authenticated checkpoint manifest")
        name_size, data_size = _RECORD.unpack_from(payload, cursor)
        cursor += _RECORD.size
        if (not 0 < name_size <= 32 or data_size > MAX_FILE_BYTES
                or name_size + data_size > len(payload) - cursor):
            raise EnvelopeError("invalid authenticated checkpoint manifest")
        try:
            name = payload[cursor:cursor + name_size].decode("ascii")
        except UnicodeError:
            raise EnvelopeError("invalid authenticated checkpoint manifest") from None
        cursor += name_size
        if name not in ALLOWLIST or name in files:
            raise EnvelopeError("invalid authenticated checkpoint manifest")
        files[name] = payload[cursor:cursor + data_size]
        cursor += data_size
    if cursor != len(payload):
        raise EnvelopeError("invalid authenticated checkpoint manifest")
    validate_names(files)
    validate_contents(files)
    return files


def write_new(fd, name, data):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    with os.fdopen(os.open(name, flags, 0o600, dir_fd=fd), "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def seal(stage_dir, encrypted_path, environ=os.environ):
    key, aad = identity(environ)
    plaintext = pack(stage_dir)
    nonce = os.urandom(NONCE_BYTES)
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, aad)
    parent, filename = parent_of(encrypted_path)
    with open_directory(parent) as fd:
        tmp = ".cf-seal-" + secrets.token_hex(16)
        created = False
        try:
            # The final name never overwrites an existing artifact or symlink.
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            raw = os.open(tmp, flags, 0o600, dir_fd=fd)
            created = True
            with os.fdopen(raw, "wb") as handle:
                handle.write(MAGIC)
                handle.write(nonce)
                handle.write(ciphertext)
                handle.flush()
                os.fsync(handle.fileno())
            os.link(tmp, filename, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
        finally:
            if created:
                os.unlink(tmp, dir_fd=fd)


def open_envelope(encrypted_path, output_dir, environ=os.environ):
    key, aad = identity(environ)
    parent, filename = parent_of(encrypted_path)
    limit = len(MAGIC) + NONCE_BYTES + MAX_PLAINTEXT_BYTES + TAG_BYTES
    with open_directory(parent) as descriptor:
        sealed = read_regular(descriptor, filename, limit)
    start = len(MAGIC) + NONCE_BYTES
    if not sealed.startswith(MAGIC) or len(sealed) < start + TAG_BYTES:
        raise EnvelopeError("invalid checkpoint envelope")
    try:
        payload = AESGCM(key).decrypt(sealed[len(MAGIC):start], sealed[start:], aad)
    except InvalidTag:
        raise EnvelopeError("checkpoint authentication failed") from None
    # Completely authenticate and validate before creating any output paths.
    files = unpack(payload)
    out_parent, out_name = parent_of(output_dir)
    with open_directory(out_parent) as parent_fd:
        tmp = ".cf-open-" + secrets.token_hex(16)
        os.mkdir(tmp, mode=0o700, dir_fd=parent_fd)
        tmp_fd = os.open(tmp, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
        committed = False
        try:
            for name, data in files.items():
                write_new(tmp_fd, name, data)
            # POSIX atomically replaces a pre-existing empty directory only;
            # a nonempty directory, symlink or file is rejected.
            os.rename(tmp, out_name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
            committed = True
        finally:
            if not committed:
                for name in os.listdir(tmp_fd):
                    os.unlink(name, dir_fd=tmp_fd)
                os.rmdir(tmp, dir_fd=parent_fd)
            os.close(tmp_fd)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("seal", "open"))
    parser.add_argument("source")
    parser.add_argument("destination")
    args = parser.parse_args(argv)
    try:
        (seal if args.command == "seal" else open_envelope)(args.source, args.destination)
    except EnvelopeError as error:
        print("checkpoint envelope: " + str(error), file=sys.stderr)
        return 1
    except (OSError, ValueError):
        print("checkpoint envelope: file operation failed or path is not allowed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
