import asyncio
from dataclasses import replace
from unittest.mock import AsyncMock, Mock

import pytest
from pyairtouch import ZoneControlMethod, ZonePowerState
from pyairtouch.at4.api import At4Zone
from pyairtouch.at4.comms import registry
from pyairtouch.at4.comms.x2A_group_ctrl import GroupControlEncoder, GroupControlMessage
from pyairtouch.at4.comms.x2B_group_status import (
    GroupControlMethod,
    GroupPowerState,
    GroupStatusData,
    SensorBatteryStatus,
)
from pyairtouch.comms.socket import RETRY_IDEMPOTENT, AirTouchSocket

GROUP_STATUS = GroupStatusData(
    group_number=4,
    power_state=GroupPowerState.ON,
    control_method=GroupControlMethod.DAMPER,
    spill_active=False,
    supports_turbo=False,
    has_sensor=True,
    battery_status=SensorBatteryStatus.NORMAL,
    temperature=23.8,
    damper_percentage=50,
    set_point=23,
)


@pytest.mark.parametrize(
    ("before", "after", "requested", "payload"),
    [
        (
            GroupControlMethod.DAMPER,
            GroupControlMethod.TEMPERATURE,
            ZoneControlMethod.TEMPERATURE,
            b"\x04\xb8\x17\x00",
        ),
        (
            GroupControlMethod.TEMPERATURE,
            GroupControlMethod.DAMPER,
            ZoneControlMethod.DAMPER,
            b"\x04\x90\x32\x00",
        ),
    ],
)
def test_switch_control_method(
    before: GroupControlMethod,
    after: GroupControlMethod,
    requested: ZoneControlMethod,
    payload: bytes,
) -> None:
    async def run() -> None:
        link = Mock(spec=AirTouchSocket)
        zone = At4Zone(4, "Office", link)
        await zone.update_group_status(replace(GROUP_STATUS, control_method=before))
        subscriber = AsyncMock()
        zone.subscribe(subscriber)
        current = zone.control_method

        await zone.set_control_method(current)
        link.send.assert_not_awaited()

        await zone.set_control_method(requested)
        link.send.assert_awaited_once()
        sent = link.send.call_args.kwargs
        assert sent["retry_policy"] == RETRY_IDEMPOTENT
        assert encode_command(sent["message"]) == payload
        assert zone.control_method == current
        assert zone.power_state == ZonePowerState.ON
        assert zone.target_temperature == GROUP_STATUS.set_point
        assert zone.current_damper_percentage == GROUP_STATUS.damper_percentage
        subscriber.assert_not_awaited()

        await zone.update_group_status(replace(GROUP_STATUS, control_method=after))
        assert zone.control_method == requested
        subscriber.assert_awaited_once_with(zone.zone_id)

    asyncio.run(run())


def encode_command(command: GroupControlMessage) -> bytes:
    encoder = GroupControlEncoder()
    header = registry.HeaderFactory().create_from_message(
        command, encoder.size(command)
    )
    return encoder.encode(header, command)


def test_temperature_method_requires_reported_target() -> None:
    async def run() -> None:
        link = Mock(spec=AirTouchSocket)
        zone = At4Zone(4, "Office", link)
        await zone.update_group_status(replace(GROUP_STATUS, set_point=None))

        with pytest.raises(ValueError, match="requires a target temperature"):
            await zone.set_control_method(ZoneControlMethod.TEMPERATURE)
        link.send.assert_not_awaited()

    asyncio.run(run())


def test_existing_group_commands() -> None:
    async def run() -> None:
        link = Mock(spec=AirTouchSocket)
        zone = At4Zone(4, "Office", link)
        await zone.update_group_status(GROUP_STATUS)

        await zone.set_power(ZonePowerState.OFF)
        await zone.set_damper_percentage(40)
        await zone.set_target_temperature(23.6)

        for sent, payload in zip(
            link.send.await_args_list,
            (b"\x04\x02\x00\x00", b"\x04\x90\x28\x00", b"\x04\xb8\x18\x00"),
            strict=True,
        ):
            assert sent.kwargs["retry_policy"] == RETRY_IDEMPOTENT
            assert encode_command(sent.kwargs["message"]) == payload

    asyncio.run(run())
