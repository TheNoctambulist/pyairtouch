import asyncio
from typing import cast
from unittest.mock import Mock

import pytest
from pyairtouch import Zone, ZoneControlMethod
from pyairtouch.at4.api import At4Zone
from pyairtouch.at5.api import At5Zone
from pyairtouch.comms.socket import AirTouchSocket


@pytest.mark.parametrize("zone_type", [At4Zone, At5Zone])
def test_control_method_validation(zone_type: type[At4Zone] | type[At5Zone]) -> None:
    async def run() -> None:
        link = Mock(spec=AirTouchSocket)
        zone: Zone = zone_type(4, "Office", link)
        assert not zone.has_temp_sensor

        with pytest.raises(ValueError, match="requires a temperature sensor"):
            await zone.set_control_method(ZoneControlMethod.TEMPERATURE)
        with pytest.raises(TypeError, match="method must be a ZoneControlMethod"):
            await zone.set_control_method(cast("ZoneControlMethod", "temperature"))
        link.send.assert_not_awaited()

    asyncio.run(run())
