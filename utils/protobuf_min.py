"""最小 protobuf wire-format 编解码（只覆盖认证接口用到的类型）。

为什么不用 protoc 生成的 *pb2：
  被测接口是 application/x-protobuf（见 backend_web/proto/auth.proto），
  但认证相关消息只用到 string / int64 / 嵌套 message / repeated string，
  用最小实现可避免在测试机安装 protobuf 编译器与生成物。

支持的 wire type：0 varint、1 64bit（跳过）、2 length-delimited、5 32bit（跳过）。
"""

WIRE_VARINT = 0
WIRE_64BIT = 1
WIRE_LEN = 2
WIRE_32BIT = 5


def encode_varint(value: int) -> bytes:
    if value < 0:
        raise ValueError(f"varint 不支持负数: {value}")
    out = bytearray()
    while True:
        chunk = value & 0x7F
        value >>= 7
        if value:
            out.append(chunk | 0x80)
        else:
            out.append(chunk)
            return bytes(out)


def _read_varint(raw: bytes, pos: int):
    result = 0
    shift = 0
    while True:
        if pos >= len(raw):
            raise ValueError("varint 读取越界")
        byte = raw[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7
        if shift > 63:
            raise ValueError("varint 过长")


def encode_message(fields: dict) -> bytes:
    """按字段号编码 string 字段，例如 {1: "user", 2: "pwd"}。"""
    buf = bytearray()
    for field_no in sorted(fields):
        data = str(fields[field_no]).encode("utf-8")
        buf += encode_varint((field_no << 3) | WIRE_LEN)
        buf += encode_varint(len(data))
        buf += data
    return bytes(buf)


def decode_message(raw: bytes) -> dict:
    """解码为 {字段号: [值, ...]}；length-delimited 返回 bytes，varint 返回 int。"""
    fields = {}
    pos = 0
    while pos < len(raw):
        key, pos = _read_varint(raw, pos)
        field_no, wire_type = key >> 3, key & 0x7
        if field_no == 0:
            raise ValueError("字段号为 0，数据不是合法 protobuf")
        if wire_type == WIRE_VARINT:
            value, pos = _read_varint(raw, pos)
        elif wire_type == WIRE_LEN:
            length, pos = _read_varint(raw, pos)
            value = raw[pos:pos + length]
            if len(value) != length:
                raise ValueError(f"字段 {field_no} 长度越界")
            pos += length
        elif wire_type == WIRE_64BIT:
            value = raw[pos:pos + 8]
            pos += 8
        elif wire_type == WIRE_32BIT:
            value = raw[pos:pos + 4]
            pos += 4
        else:
            raise ValueError(f"不支持的 wire type: {wire_type}")
        fields.setdefault(field_no, []).append(value)
    return fields


def _first_str(fields: dict, field_no: int, default: str = "") -> str:
    values = fields.get(field_no)
    if not values:
        return default
    return values[0].decode("utf-8", errors="replace")


def _first_int(fields: dict, field_no: int, default: int = 0) -> int:
    values = fields.get(field_no)
    if not values:
        return default
    return int(values[0])


def parse_message_response(raw: bytes) -> str:
    """MessageResponse { string message = 1 }"""
    return _first_str(decode_message(raw), 1)


def parse_token_pair(raw: bytes) -> dict:
    """TokenPair { access_token=1, access_token_expires_at=2, refresh_token=3, refresh_token_expires_at=4 }"""
    fields = decode_message(raw)
    return {
        "access_token": _first_str(fields, 1),
        "access_token_expires_at": _first_int(fields, 2),
        "refresh_token": _first_str(fields, 3),
        "refresh_token_expires_at": _first_int(fields, 4),
    }


def parse_user_info(raw: bytes) -> dict:
    """UserInfo { id=1, username=2, email=3, repeated TestProject projects=4, repeated string roles=5 }"""
    fields = decode_message(raw)
    return {
        "id": _first_int(fields, 1),
        "username": _first_str(fields, 2),
        "email": _first_str(fields, 3),
        "project_count": len(fields.get(4, [])),
        "roles": [v.decode("utf-8", errors="replace") for v in fields.get(5, [])],
    }


def parse_auth_response(raw: bytes) -> dict:
    """AuthResponse { TokenPair tokens = 1; UserInfo user = 2 }"""
    fields = decode_message(raw)
    tokens = parse_token_pair(fields[1][0]) if fields.get(1) else parse_token_pair(b"")
    user = parse_user_info(fields[2][0]) if fields.get(2) else parse_user_info(b"")
    return {"tokens": tokens, "user": user}
