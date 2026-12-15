"""Discover fixed emulator controls, validate commands, then verify every write."""
from __future__ import annotations

import math
import re
from translator import vehicle_adapter as va
from .contract import Command, Result, tool_definitions, validate_command


class AdbTranslator:
    def __init__(self, serial: str):
        if not isinstance(serial, str) or not re.fullmatch(r'emulator-\d+', serial):
            raise ValueError('ADB requires an explicit emulator serial, e.g. --serial emulator-5554')
        self.serial = serial
        self.write_attempts = []
        self.capabilities = {}
        self.discovery = {}
        connection_error = None
        try:
            features = va.adb_shell(['pm', 'list', 'features'], serial)
            self.discovery['features'] = features
            if 'feature:android.hardware.type.automotive' not in features.splitlines():
                raise va.AdapterError('selected emulator is not Automotive')
        except va.AdapterError as exc:
            connection_error = str(exc)
        for name in ('set_hvac_temperature', 'set_media_volume'):
            try:
                if connection_error:
                    raise va.AdapterError(connection_error)
                if name == 'set_hvac_temperature':
                    raw = va.adb_shell(['cmd', 'car_service', 'get-carpropertyconfig', 'HVAC_TEMPERATURE_SET'], serial)
                    self.discovery['hvac'] = raw
                    cap = va.parse_hvac_config(raw)
                else:
                    help_text = va.adb_shell(['cmd', 'car_service', '-h'], serial)
                    self.discovery['help'] = help_text
                    raw = va.adb_shell(['dumpsys', 'car_service'], serial, timeout=30)
                    self.discovery['audio'] = raw
                    cap = va.parse_audio_config(raw, help_text)
                if name == 'set_hvac_temperature':
                    contract = {
                        'argument': 'celsius', 'value_type': 'number',
                        'minimum': cap['min'], 'maximum': cap['max'], 'step': cap['step'],
                        'allowed_values': None,
                        'description': (f"Set front-left (area 1) HVAC target in Celsius, "
                                        f"{cap['min']}–{cap['max']}, step {cap['step']} from {cap['min']}.")}
                else:
                    contract = {
                        'argument': 'percent', 'value_type': 'integer',
                        'minimum': 0, 'maximum': 100, 'step': 1, 'allowed_values': None,
                        'description': ("Set media volume percent (zone 0, group 0). Read state first for relative "
                                        "requests. Observed percent is quantized to a gain index.")}
                self.capabilities[name] = {'enabled': True, **cap, **contract}
            except va.AdapterError as exc:
                self.capabilities[name] = {'enabled': False, 'reason': str(exc)}
        self.tools = tool_definitions(self.capabilities)

    def read_state(self) -> dict:
        state = va.snapshot(serial=self.serial, structured=True)
        values = state.pop('values')
        state.update(values)
        temp = state.get('HVAC_TEMPERATURE_SET@1')
        if isinstance(temp, (int, float)) and not isinstance(temp, bool) and math.isfinite(temp):
            state['hvac_temperature_celsius'] = temp
        cap = self.capabilities['set_media_volume']
        if cap['enabled']:
            try:
                raw = va.adb_shell(['dumpsys', 'car_service'], self.serial, timeout=30)
                gain = va.parse_volume_gain(va.media_group_block(raw))
                if not gain or (gain['min'], gain['max']) != (cap['min'], cap['max']) or not gain['min'] <= gain['current'] <= gain['max']:
                    raise va.AdapterError('audio gain missing, out of range, or capabilities changed; reconnect')
                state['media_volume_gain'] = gain['current']
                state['media_volume_percent'] = 100 * (gain['current'] - gain['min']) / (gain['max'] - gain['min'])
            except va.AdapterError as exc:
                state['read_errors']['media_volume'] = str(exc)
        else:
            state['unavailable']['media_volume'] = cap['reason']
        return state

    def execute(self, cmd: Command) -> Result:
        before = self.read_state()
        try:
            value = validate_command(cmd, self.capabilities)
        except ValueError as exc:
            return Result(False, False, str(exc), before, self.read_state())
        if cmd.name == 'get_vehicle_state':
            return Result(True, True, state_before=before, state_after=before)
        result = Result(True, False, state_before=before, write_attempted=True, verification='unknown')
        self.write_attempts.append(cmd)
        volume = cmd.name == 'set_media_volume'
        try:
            if volume:
                result.write_response = va.set_volume_percent(value, serial=self.serial)
            else:
                result.write_response = va.set_property('HVAC_TEMPERATURE_SET', 1, value, self.serial)
            result.executed = True
        except va.AdapterError as exc:
            result.error = str(exc)
        finally:
            result.state_after = self.read_state()
        key = 'media_volume_gain' if volume else 'hvac_temperature_celsius'
        expected = va.percent_to_gain(value, self.capabilities[cmd.name]) if volume else value
        actual = result.state_after.get(key)
        if actual is not None:
            result.verification = 'confirmed' if math.isclose(actual, expected, abs_tol=1e-6, rel_tol=0) else 'mismatch'
        return result
