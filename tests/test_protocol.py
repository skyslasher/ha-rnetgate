"""Tests of the RNET encoding against known-good frames."""

from custom_components.rnetgate import protocol as p


def test_spec_example_volume_up() -> None:
    """Example from the RNET RS-232 spec (zone 1 volume up), checksum 0x7B."""
    frame = p.build_event(1, 1, 0x7F)
    assert frame.hex(" ").upper() == "F0 00 00 7F 00 00 70 05 02 02 00 00 7F 00 00 00 00 00 01 7B F7"


def test_request_all_zone_info() -> None:
    """Request as sent to the real MCA-C5 (answered)."""
    assert p.build_request(1, 1, p.P_ALL).hex(" ").upper() == (
        "F0 00 00 7F 00 00 70 01 04 02 00 00 07 00 00 7C F7"
    )


def test_power_uses_zone_as_source() -> None:
    """The MCA-C5 switches the zone given in the source address."""
    frame = p.power(1, 3, True)
    assert frame[4:7] == bytes([0, 2, 0x70])
    assert frame.hex(" ").upper() == (
        "F0 00 00 7F 00 02 70 05 02 02 00 00 F1 23 00 01 00 02 00 01 16 F7"
    )


def test_parse_real_answer_after_truncated_frame() -> None:
    """Captured on the MCA-C5: a cut-off frame directly before an answer."""
    raw = bytes.fromhex(
        "F000107500 00"
        "F0 000070 00007F 00 00 04 02000007 0000 0100 0C00"
        "0000000A0A010A0044440000 40 F7".replace(" ", "")
    )
    parser = p.FrameParser()
    frames = parser.feed(raw[:10]) + parser.feed(raw[10:])
    assert parser.broken == 1
    assert len(frames) == 1
    frame = frames[0]
    assert frame.valid
    assert frame.zone_response() == (1, 1, p.P_ALL)
    assert list(frame.data[:7]) == [0, 0, 0, 10, 10, 1, 10]


def test_escape_roundtrip() -> None:
    """Bytes >= 0x80 are escaped and restored."""
    data = bytes([0x00, 0x7F, 0x80, 0xDC, 0xFF])
    assert p.deinvert(p.invert(data)) == data
    assert 0xF0 not in p.invert(bytes([0xF0, 0xF7]))


def test_event_decoding() -> None:
    """Event 0x166 as captured from the MCA-C5."""
    body = p.enc_path([1, 0]) + p.enc_path([]) + p.lohi(0x166) + p.lohi(0) + p.lohi(731) + b"\x01"
    frame = p.Frame(p.build((0x7D, 0, 0x7F), (0, 0, 0x7F), p.MT_EVENT, body))
    assert frame.valid
    assert frame.event_id == 0x166
    assert frame.event_data == 731
