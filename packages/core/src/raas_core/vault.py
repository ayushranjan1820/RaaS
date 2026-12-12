"""
Connector credential vault: AES-256-GCM envelope encryption.

Each secret gets its own random data key (DEK). The DEK encrypts the secret and is then wrapped
by a key-encryption key (KEK):

- `local`: a 32-byte KEK from `RAAS_VAULT_LOCAL_KEK` (local and test only).
- `azure_keyvault`: an RSA key in Azure Key Vault (`RAAS_VAULT_KEY_URL`), wrapped with
  RSA-OAEP-256. The API's identity holds only `wrapKey`; only the MCP gateway's identity holds
  `unwrapKey`, so the API can store a credential it can never read back. Credentials the
  platform itself uses (Slack bot tokens, purpose "notify") are sealed under a second key
  (`RAAS_VAULT_NOTIFY_KEY_URL`) that the API and worker may unwrap.

The ciphertext is bound to its owner: the AES-GCM associated data is
`tenant_id:connector_type:connector_id:credential_version`. A sealed blob copied to another row,
another tenant or an older version fails to decrypt instead of leaking.
"""

from __future__ import annotations

import base64
import json
import os
import uuid
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from raas_core.settings import Settings, get_settings

FORMAT_VERSION = 1


class VaultError(Exception):
    """A credential could not be sealed or opened (wrong key, tampered blob, wrong owner)."""


class KeyWrapper(Protocol):
    key_id: str

    async def wrap(self, dek: bytes) -> bytes: ...

    async def unwrap(self, wrapped: bytes, key_id: str) -> bytes: ...


class LocalKeyWrapper:
    """Wraps DEKs with a local AES-256-GCM KEK. Not for shared environments."""

    def __init__(self, kek: bytes, key_id: str = "local:1") -> None:
        if len(kek) != 32:
            raise VaultError("The local KEK must be 32 bytes (base64 in RAAS_VAULT_LOCAL_KEK)")
        self._aead = AESGCM(kek)
        self.key_id = key_id

    async def wrap(self, dek: bytes) -> bytes:
        nonce = os.urandom(12)
        return nonce + self._aead.encrypt(nonce, dek, self.key_id.encode())

    async def unwrap(self, wrapped: bytes, key_id: str) -> bytes:
        if key_id != self.key_id:
            raise VaultError(f"Credential was sealed with {key_id!r}, not {self.key_id!r}")
        try:
            return self._aead.decrypt(wrapped[:12], wrapped[12:], key_id.encode())
        except InvalidTag as exc:
            raise VaultError("Credential key could not be unwrapped") from exc


class KeyVaultWrapper:
    """Wraps DEKs with an RSA key in Azure Key Vault (RSA-OAEP-256), via workload identity."""

    def __init__(self, key_url: str) -> None:
        self.key_id = key_url

    def _client(self, key_id: str) -> Any:
        from azure.identity.aio import DefaultAzureCredential
        from azure.keyvault.keys.crypto.aio import CryptographyClient

        return CryptographyClient(key_id, DefaultAzureCredential())

    async def wrap(self, dek: bytes) -> bytes:
        from azure.keyvault.keys.crypto import KeyWrapAlgorithm

        async with self._client(self.key_id) as client:
            result = await client.wrap_key(KeyWrapAlgorithm.rsa_oaep_256, dek)
        # Record the exact key version so rotation never orphans old credentials.
        self.key_id = result.key_id or self.key_id
        return bytes(result.encrypted_key)

    async def unwrap(self, wrapped: bytes, key_id: str) -> bytes:
        from azure.keyvault.keys.crypto import KeyWrapAlgorithm

        async with self._client(key_id) as client:
            result = await client.unwrap_key(KeyWrapAlgorithm.rsa_oaep_256, wrapped)
        return bytes(result.key)


@dataclass(frozen=True, slots=True)
class Owner:
    """What a sealed credential is bound to (the AES-GCM associated data)."""

    tenant_id: uuid.UUID
    connector_type: str
    connector_id: uuid.UUID
    version: int

    def aad(self) -> bytes:
        return f"{self.tenant_id}:{self.connector_type}:{self.connector_id}:{self.version}".encode()


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _unb64(data: str) -> bytes:
    return base64.b64decode(data, validate=True)


class Vault:
    def __init__(self, wrapper: KeyWrapper) -> None:
        self._wrapper = wrapper

    async def seal(self, secret: dict[str, Any], owner: Owner) -> dict[str, Any]:
        dek = AESGCM.generate_key(bit_length=256)
        nonce = os.urandom(12)
        plaintext = json.dumps(secret, separators=(",", ":"), sort_keys=True).encode()
        ciphertext = AESGCM(dek).encrypt(nonce, plaintext, owner.aad())
        wrapped = await self._wrapper.wrap(dek)
        return {
            "v": FORMAT_VERSION,
            "kek": self._wrapper.key_id,
            "dek": _b64(wrapped),
            "nonce": _b64(nonce),
            "ct": _b64(ciphertext),
        }

    async def open(self, sealed: dict[str, Any], owner: Owner) -> dict[str, Any]:
        if sealed.get("v") != FORMAT_VERSION:
            raise VaultError("Unknown credential format")
        try:
            dek = await self._wrapper.unwrap(_unb64(sealed["dek"]), sealed["kek"])
            plaintext = AESGCM(dek).decrypt(
                _unb64(sealed["nonce"]), _unb64(sealed["ct"]), owner.aad()
            )
        except (InvalidTag, KeyError, ValueError) as exc:
            raise VaultError("Credential could not be decrypted for this connector") from exc
        result: dict[str, Any] = json.loads(plaintext)
        return result


Purpose = Literal["gateway", "notify"]

# Which KEK seals each connector type's credential: the gateway's (only the MCP gateway may
# unwrap) or the notifier's (the API and worker unwrap it to post review cards).
PURPOSE_OF: dict[str, Purpose] = {"slack": "notify"}


def purpose_of(connector_type: str) -> Purpose:
    return PURPOSE_OF.get(connector_type, "gateway")


def create_vault(settings: Settings | None = None, purpose: Purpose = "gateway") -> Vault:
    settings = settings or get_settings()
    if settings.vault_backend == "azure_keyvault":
        url = settings.vault_notify_key_url if purpose == "notify" else settings.vault_key_url
        if not url:
            name = "RAAS_VAULT_NOTIFY_KEY_URL" if purpose == "notify" else "RAAS_VAULT_KEY_URL"
            raise VaultError(f"{name} is required for the azure_keyvault backend")
        return Vault(KeyVaultWrapper(url))
    if settings.vault_local_kek is None:
        raise VaultError("RAAS_VAULT_LOCAL_KEK is not set (32 random bytes, base64)")
    try:
        kek = _unb64(settings.vault_local_kek.get_secret_value())
    except ValueError as exc:
        raise VaultError("RAAS_VAULT_LOCAL_KEK must be base64") from exc
    return Vault(LocalKeyWrapper(kek))
