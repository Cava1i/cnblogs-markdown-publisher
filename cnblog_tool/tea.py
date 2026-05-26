from __future__ import annotations


MASK32 = 0xFFFFFFFF
DELTA = 0x9E3779B9
ROUNDS = 16


def encrypt(data: bytes, key: bytes) -> bytes:
    data_bytes = data if len(data) % 2 == 0 else data + b"\x00"
    formatted_key = _format_key(key)
    result = bytearray(len(data_bytes) * 4)

    for i in range(0, len(data_bytes), 2):
        y, z = _encrypt_block(data_bytes[i], data_bytes[i + 1], formatted_key)
        result[i * 4 : i * 4 + 4] = _uint_to_bytes(y)
        result[i * 4 + 4 : i * 4 + 8] = _uint_to_bytes(z)

    return bytes(result)


def decrypt(data: bytes, key: bytes) -> bytes:
    formatted_key = _format_key(key)
    result = bytearray()

    for i in range(0, len(data), 8):
        y = _bytes_to_uint(data, i)
        z = _bytes_to_uint(data, i + 4)
        plain_y, plain_z = _decrypt_block(y, z, formatted_key)
        result.append(plain_y & 0xFF)
        result.append(plain_z & 0xFF)

    if result and result[-1] == 0:
        result.pop()
    return bytes(result)


def _format_key(key: bytes) -> list[int]:
    if not key:
        raise ValueError("Key must be between 1 and 16 characters in length")
    refined = bytearray(16)
    copy_len = min(len(key), 16)
    refined[:copy_len] = key[:copy_len]
    if len(key) < 16:
        refined[copy_len:] = b" " * (16 - copy_len)
    return [_bytes_to_uint(refined, i) for i in range(0, 16, 4)]


def _uint_to_bytes(value: int) -> bytes:
    value &= MASK32
    return bytes(
        (
            value & 0xFF,
            (value >> 8) & 0xFF,
            (value >> 16) & 0xFF,
            (value >> 24) & 0xFF,
        )
    )


def _bytes_to_uint(value: bytes | bytearray, offset: int) -> int:
    if offset + 4 > len(value):
        return 0
    return (
        value[offset]
        | (value[offset + 1] << 8)
        | (value[offset + 2] << 16)
        | (value[offset + 3] << 24)
    ) & MASK32


def _encrypt_block(y: int, z: int, key: list[int]) -> tuple[int, int]:
    total = 0
    for _ in range(ROUNDS):
        total = (total + DELTA) & MASK32
        y = (
            y
            + (((z << 4) + key[0]) ^ (z + total) ^ ((z >> 5) + key[1]))
        ) & MASK32
        z = (
            z
            + (((y << 4) + key[2]) ^ (y + total) ^ ((y >> 5) + key[3]))
        ) & MASK32
    return y, z


def _decrypt_block(y: int, z: int, key: list[int]) -> tuple[int, int]:
    total = (DELTA << 4) & MASK32
    for _ in range(ROUNDS):
        z = (
            z
            - (((y << 4) + key[2]) ^ (y + total) ^ ((y >> 5) + key[3]))
        ) & MASK32
        y = (
            y
            - (((z << 4) + key[0]) ^ (z + total) ^ ((z >> 5) + key[1]))
        ) & MASK32
        total = (total - DELTA) & MASK32
    return y, z
