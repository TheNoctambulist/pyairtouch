import asyncio
from dataclasses import replace
from unittest.mock import AsyncMock, Mock

import pytest
from pyairtouch import ZoneControlMethod, ZonePowerState
from pyairtouch.at5.api import At5Zone
from pyairtouch.at5.comms import hdr, registry
from pyairtouch.at5.comms.xC0_ctrl_status import ControlStatusMessage
from pyairtouch.at5.comms.xC020_zone_ctrl import ZoneControlMessage
from pyairtouch.at5.comms.xC021_zone_status import (
    SensorBatteryStatus,
    ZoneStatusData,
    ZoneStatusMessage,
)
from pyairtouch.at5.comms.xC021_zone_status import (
    ZoneControlMethod as WireMethod,
)
from pyairtouch.at5.comms.xC021_zone_status import (
    ZonePowerState as WirePower,
)
from pyairtouch.comms.socket import RETRY_IDEMPOTENT, AirTouchSocket

OFFICE_STATUS = ZoneStatusData(
    zone_number=4,
    power_state=WirePower.ON,
    spill_active=False,
    control_method=WireMethod.DAMPER,
    has_sensor=True,
    battery_status=SensorBatteryStatus.NORMAL,
    temperature=23.8,
    damper_percentage=50,
    set_point=23.0,
)


@pytest.mark.parametrize(
    ("before", "requested", "packet_id", "command_hex", "status_hex"),
    [
        (
            WireMethod.TEMPERATURE,
            ZoneControlMethod.DAMPER,
            0x3B,
            "55 55 55 AB 00 00 00 18 00 18 55 55 55 AA "
            "80 B0 3B C0 00 0C 20 00 00 00 00 04 00 01 "
            "04 10 FF 00 EE 17",
            "55 55 55 AB 00 00 00 4C 00 4C 55 55 55 AA "
            "B0 80 3B C0 00 40 21 00 00 00 00 08 00 07 "
            "00 64 78 80 02 DF 00 00 41 64 96 64 07 FF "
            "02 00 02 64 96 00 07 FF 00 00 03 64 96 32 "
            "07 FF 02 00 44 32 82 B2 02 E2 00 00 05 64 "
            "96 00 07 FF 00 00 06 64 8C 80 02 E8 00 00 FD ED",
        ),
        (
            WireMethod.DAMPER,
            ZoneControlMethod.TEMPERATURE,
            0x3C,
            "55 55 55 AB 00 00 00 18 00 18 55 55 55 AA "
            "80 B0 3C C0 00 0C 20 00 00 00 00 04 00 01 "
            "04 18 FF 00 1E D4",
            "55 55 55 AB 00 00 00 4C 00 4C 55 55 55 AA "
            "B0 80 3C C0 00 40 21 00 00 00 00 08 00 07 "
            "00 64 78 80 02 DF 00 00 41 64 96 64 07 FF "
            "02 00 02 64 96 00 07 FF 00 00 03 64 96 32 "
            "07 FF 02 00 44 B2 82 B2 02 E2 00 00 05 64 "
            "96 00 07 FF 00 00 06 64 8C 80 02 E8 00 00 76 30",
        ),
    ],
)
def test_switch_control_method(
    before: WireMethod,
    requested: ZoneControlMethod,
    packet_id: int,
    command_hex: str,
    status_hex: str,
) -> None:
    async def run() -> None:
        link = Mock(spec=AirTouchSocket)
        zone = At5Zone(4, "Office", link)
        await zone.update_zone_status(replace(OFFICE_STATUS, control_method=before))
        subscriber = AsyncMock()
        zone.subscribe(subscriber)
        current = zone.control_method

        await zone.set_control_method(current)
        link.send.assert_not_awaited()

        await zone.set_control_method(requested)
        link.send.assert_awaited_once()
        command, retry_policy = link.send.call_args.args
        assert retry_policy == RETRY_IDEMPOTENT
        assert isinstance(command, ControlStatusMessage)
        assert isinstance(command.sub_message, ZoneControlMessage)
        assert encode_command(command, packet_id) == bytes.fromhex(command_hex)
        assert zone.control_method == current
        assert zone.power_state == ZonePowerState.ON
        assert zone.target_temperature == OFFICE_STATUS.set_point
        assert zone.current_damper_percentage == OFFICE_STATUS.damper_percentage
        subscriber.assert_not_awaited()

        status = decode_status(bytes.fromhex(status_hex), packet_id)
        assert status == replace(
            OFFICE_STATUS, control_method=WireMethod[requested.name]
        )
        await zone.update_zone_status(status)
        assert zone.control_method == requested
        subscriber.assert_awaited_once_with(zone.zone_id)

    asyncio.run(run())


def encode_command(
    command: ControlStatusMessage[ZoneControlMessage], packet_id: int
) -> bytes:
    message_registry = registry.INSTANCE
    encoder = message_registry.get_encoder(command.message_id)
    header = hdr.At5Header(
        to_address=hdr.ADDRESS_AIRTOUCH,
        from_address=hdr.ADDRESS_CLIENT,
        packet_id=packet_id,
        message_id=command.message_id,
        message_length=encoder.size(command),
    )
    encoded_header = message_registry.header_encoder.encode(header)
    payload = encoder.encode(header, command)
    checksum = message_registry.checksum_calculator.calculate(
        encoded_header.checksum_data + payload
    )
    decoded = message_registry.get_decoder(header.message_id).decode(payload, header)
    decoded.assert_complete()
    assert decoded.message == command
    return encoded_header.header_bytes + payload + checksum


def decode_status(frame: bytes, packet_id: int) -> ZoneStatusData:
    message_registry = registry.INSTANCE
    result = message_registry.header_decoder.decode(frame)
    header = result.header
    assert header.to_address == hdr.ADDRESS_CLIENT
    assert header.from_address == hdr.ADDRESS_AIRTOUCH
    assert header.packet_id == packet_id
    payload = result.remaining[: header.message_length]
    checksum = result.remaining[header.message_length :]
    assert message_registry.checksum_calculator.validate(
        result.checksum_data + payload, checksum
    )
    decoded = message_registry.get_decoder(header.message_id).decode(payload, header)
    decoded.assert_complete()
    assert isinstance(decoded.message, ControlStatusMessage)
    assert isinstance(decoded.message.sub_message, ZoneStatusMessage)
    return next(
        zone
        for zone in decoded.message.sub_message.zones
        if zone.zone_number == OFFICE_STATUS.zone_number
    )


def test_temperature_method_with_sensor_and_missing_target() -> None:
    async def run() -> None:
        link = Mock(spec=AirTouchSocket)
        zone = At5Zone(4, "Office", link)
        await zone.update_zone_status(replace(OFFICE_STATUS, set_point=None))
        await zone.set_control_method(ZoneControlMethod.TEMPERATURE)
        link.send.assert_awaited_once()
        assert zone.target_temperature is None

    asyncio.run(run())


def test_sensorless_temperature_status_does_not_bypass_validation() -> None:
    async def run() -> None:
        link = Mock(spec=AirTouchSocket)
        zone = At5Zone(4, "Office", link)
        await zone.update_zone_status(
            replace(
                OFFICE_STATUS,
                control_method=WireMethod.TEMPERATURE,
                has_sensor=False,
                set_point=None,
                temperature=None,
            )
        )
        with pytest.raises(ValueError, match="requires a temperature sensor"):
            await zone.set_control_method(ZoneControlMethod.TEMPERATURE)
        link.send.assert_not_awaited()

    asyncio.run(run())


def test_existing_zone_commands() -> None:
    async def run() -> None:
        link = Mock(spec=AirTouchSocket)
        zone = At5Zone(4, "Office", link)
        await zone.update_zone_status(OFFICE_STATUS)

        await zone.set_power(ZonePowerState.OFF)
        await zone.set_damper_percentage(40)
        await zone.set_target_temperature(23.54)

        for sent, payload in zip(
            link.send.await_args_list,
            (b"\x04\x02\xff\x00", b"\x04\x80\x28\x00", b"\x04\xa0\x87\x00"),
            strict=True,
        ):
            command, retry_policy = sent.args
            assert retry_policy == RETRY_IDEMPOTENT
            assert encode_command(command, 0)[-6:-2] == payload

    asyncio.run(run())
