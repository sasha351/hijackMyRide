"""Offline tests: no emulator needed. Run with:  python -m unittest -v"""

import unittest

import vehicle_adapter as va

# Real lines copied from emulator output (hijackMyRide_API34).
HVAC_17 = ("HalPropValue{Property ID: HVAC_TEMPERATURE_SET(0x15600503), Area ID: ROW_1_LEFT(0x1), "
           "ElapsedRealtimeNanos: 4619920728, Status: AVAILABLE(0x0), Value: 17.0 CELSIUS}")
GEAR = ("HalPropValue{Property ID: CURRENT_GEAR(0x11400401), Area ID: GLOBAL(0x0), "
        "ElapsedRealtimeNanos: 4617294928, Status: AVAILABLE(0x0), Value: GEAR_PARK(0x4)}")
LOCK = ("HalPropValue{Property ID: DOOR_LOCK(0x16200b02), Area ID: ROW_1_LEFT(0x1), "
        "ElapsedRealtimeNanos: 4617294928, Status: AVAILABLE(0x0), Value: TRUE}")
SET_OK = "Property HVAC_TEMPERATURE_SET(0x15600503) area ID ROW_1_LEFT(0x1) is set to 22 successfully"
SET_BAD = ("Exception occurred while executing 'set-property-value':\n"
           "java.lang.IllegalArgumentException: out of range")


class FakeCar:
    """Pretends to be adb. Keeps one writable HVAC value."""

    def __init__(self):
        self.temp = 17.0
        self.calls = []

    def __call__(self, args, timeout):
        self.calls.append(args)
        if args[1:2] == ["devices"]:
            return "List of devices attached\nemulator-5554\tdevice\n"
        tail = args[4:]  # after: adb -s SERIAL shell
        if tail[:3] == ["cmd", "car_service", "get-property-value"]:
            name = tail[3]
            if name == "HVAC_TEMPERATURE_SET":
                return HVAC_17.replace("17.0", f"{self.temp}")
            if name == "CURRENT_GEAR":
                return GEAR
            if name == "DOOR_LOCK":
                return LOCK
            return "Can not get property value\n"
        if tail[:3] == ["cmd", "car_service", "set-property-value"]:
            val = float(tail[5])
            if not 16 <= val <= 28:
                return SET_BAD
            self.temp = val
            return SET_OK
        raise AssertionError(f"unexpected adb call: {args}")


class ParserTests(unittest.TestCase):
    def test_number_with_unit(self):
        pv = va.parse_hal_line(HVAC_17)
        self.assertEqual((pv.name, pv.area, pv.area_id), ("HVAC_TEMPERATURE_SET", "ROW_1_LEFT", 1))
        self.assertEqual((pv.value, pv.unit, pv.status), (17.0, "CELSIUS", "AVAILABLE"))

    def test_enum_and_bool(self):
        self.assertEqual(va.parse_hal_line(GEAR).value, "GEAR_PARK")
        self.assertIs(va.parse_hal_line(LOCK).value, True)

    def test_garbage_returns_none(self):
        self.assertIsNone(va.parse_hal_line("Can not get property value for property: X"))

    def test_parse_all_skips_errors(self):
        text = "**All property values**\nCan not get property value for property: Y\n" + HVAC_17 + "\n" + GEAR
        self.assertEqual(set(va.parse_all(text)), {"HVAC_TEMPERATURE_SET@1", "CURRENT_GEAR@0"})

    def test_volume_parse(self):
        dump = ("          CarVolumeGroup(0)\n            Name(config 0 group 0)\n            Zone Id(0)\n"
                "            Gain indexes (min / max / default / current): 0 38 32 32\n")
        self.assertEqual(va.parse_volume_gain(dump),
                         {"min": 0, "max": 38, "default": 32, "current": 32})
        self.assertIsNone(va.parse_volume_gain(dump, zone=1))


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.car = FakeCar()
        va._runner = self.car

    def tearDown(self):
        va._runner = va._real_runner

    def test_get_set_roundtrip(self):
        va.set_property("HVAC_TEMPERATURE_SET", 1, 22.0)
        self.assertEqual(va.get_property("HVAC_TEMPERATURE_SET", 1).value, 22.0)

    def test_rejected_value_raises(self):
        with self.assertRaises(va.AdapterError):
            va.set_property("HVAC_TEMPERATURE_SET", 1, 99.0)

    def test_malformed_input_never_reaches_adb(self):
        for bad_name in ["hvac", "A; rm -rf /", "HVAC_TEMPERATURE_SET 1 22", "", "A"]:
            with self.assertRaises(va.AdapterError):
                va.get_property(bad_name, 1)
        with self.assertRaises(va.AdapterError):
            va.set_property("HVAC_TEMPERATURE_SET", 1, "22; reboot")
        with self.assertRaises(va.AdapterError):
            va.get_property("DOOR_LOCK", -1)
        self.assertEqual(self.car.calls, [])

    def test_arguments_are_a_list(self):
        va.get_property("DOOR_LOCK", 1)
        self.assertIsInstance(self.car.calls[0], list)

    def test_snapshot_and_diff(self):
        wl = [("HVAC_TEMPERATURE_SET", 1), ("CURRENT_GEAR", None), ("NOPE_PROP", None)]
        before = va.snapshot(wl)
        self.assertEqual(before["HVAC_TEMPERATURE_SET@1"], 17.0)
        self.assertEqual(before["CURRENT_GEAR@0"], "GEAR_PARK")
        self.assertTrue(before["NOPE_PROP@0"].startswith("<error"))
        va.set_property("HVAC_TEMPERATURE_SET", 1, 22.0)
        changes = va.diff(before, va.snapshot(wl))
        self.assertEqual(changes, {"HVAC_TEMPERATURE_SET@1": {"before": 17.0, "after": 22.0}})

    def test_selftest_passes_and_restores(self):
        self.assertEqual(va.selftest(), 0)
        self.assertEqual(self.car.temp, 17.0)

    def test_list_devices(self):
        self.assertEqual(va.list_devices(), ["emulator-5554"])


if __name__ == "__main__":
    unittest.main()
