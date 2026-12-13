"""证件号加密与查重指纹。

* 存储密文：AES-256-GCM，随机 12 字节 nonce，AAD 固定为 ``b"clawhunt-ref-id-v1"``；
  密文格式 ``nonce || ciphertext||tag``，可直接进 bytea 列。
* 查重指纹：HMAC-SHA256（独立密钥），只用于「同证件号是否已登记」，
  不可反推明文；展示层只用后 4 位。
* 数据库里不出现证件号明文；接口响应也不返回，只有 last4。
"""
from __future__ import annotations

import hashlib
import hmac
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

AAD = b"clawhunt-ref-id-v1"
NONCE_BYTES = 12


def encrypt_id_number(plaintext: str, key: bytes) -> bytes:
    if len(key) != 32:
        raise ValueError("AES-256 需要 32 字节密钥")
    nonce = os.urandom(NONCE_BYTES)
    return nonce + AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), AAD)


def decrypt_id_number(blob: bytes, key: bytes) -> str:
    if len(blob) <= NONCE_BYTES:
        raise ValueError("密文长度不足")
    nonce, body = blob[:NONCE_BYTES], blob[NONCE_BYTES:]
    return AESGCM(key).decrypt(nonce, body, AAD).decode("utf-8")


def fingerprint_id_number(plaintext: str, key: bytes) -> str:
    return hmac.new(key, plaintext.encode("utf-8"), hashlib.sha256).hexdigest()


def fingerprint_phone(phone: str, key: bytes) -> str:
    return hmac.new(key, f"phone:{phone}".encode("utf-8"), hashlib.sha256).hexdigest()


def mask_id_number(last4: str) -> str:
    return f"{'*' * 14}{last4}"


def mask_phone(phone: str) -> str:
    if len(phone) != 11:
        return "*" * len(phone)
    return f"{phone[:3]}****{phone[-4:]}"
