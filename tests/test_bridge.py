# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Michael J. Kidd

"""Tests for the MQTT bridge and Home Assistant discovery"""
# pylint: disable=missing-function-docstring
import contextlib
import io
import json
import unittest
from unittest import mock

import SQMLE as sqm
from SQMLE import bridge as sqm_bridge, hass

INFO = sqm.UnitInfo(4, 3, 80, 1234)
CAL = sqm.Calibration(19.95, 150.250, 24.5, 8.71, 25.5)
READING = sqm.Reading(21.84, 0, 2674696, 5.804, 25.1, 21.8, "period")


class Recorder:
    """Collects what the bridge publishes"""
    def __init__(self):
        self.last = {}
        self.retain = {}
        self.available = []
        self.keys = []

    def __call__(self, key, payload, retain=None):
        self.last[key] = json.loads(json.dumps(payload, allow_nan=False))
        self.retain[key] = retain
        self.keys.append(key)

    def set_available(self, available):
        """Record the availability"""
        self.available.append(available)


class BridgeTest(unittest.TestCase):
    """Bridge on a fake device"""

    def cycle(self, *replies):
        rec = Recorder()
        device = mock.Mock(info=INFO, calibration=CAL)
        device.read.side_effect = replies
        bridge = sqm_bridge.Bridge(device, rec)
        with contextlib.redirect_stdout(io.StringIO()):
            for _ in replies:
                bridge.cycle()
        return rec

    def test_readings(self):
        rec = self.cycle(READING)
        value = { key: entry.get('value') for key, entry in rec.last.items() }
        self.assertEqual(value['mpsas'], 21.84)
        self.assertEqual(value['mpsas_raw'], 21.8)
        self.assertEqual(value['nelm'], 6.55)
        self.assertEqual(value['luminance'], 0.0001983)
        self.assertEqual(value['nsu'], 0.8017)
        self.assertEqual((value['temperature'], value['temperature_f']), (25.1, 77.2))
        self.assertEqual((value['frequency'], value['period']), (0, 5.804))
        self.assertEqual(value['freshness'], "period")
        self.assertEqual(value['version'], 80)
        self.assertEqual(rec.last['version']['serial'], 1234)
        self.assertEqual(rec.last['calibration']['dark_period'], 150.250)
        self.assertFalse(rec.last['mpsas']['saturated'])
        self.assertEqual(rec.available, [True])
        self.assertTrue(rec.retain['version'] and rec.retain['calibration'])
        self.assertEqual(set(rec.last['status']),
                         set(rec.last) - { 'status', 'version', 'calibration' })
        self.assertTrue(all('epoch' in entry for entry in rec.last['status'].values()))

    def test_unit_details_once(self):
        self.assertEqual(self.cycle(READING, READING).keys.count('version'), 1)

    def test_old_firmware_and_daylight(self):
        rec = self.cycle(sqm.Reading(0.0, 500000, 0, 0.0, -10))
        self.assertTrue(rec.last['mpsas']['saturated'])
        self.assertEqual(rec.last['temperature_f']['value'], 14)
        self.assertNotIn('mpsas_raw', rec.last)
        self.assertNotIn('freshness', rec.last)

    def test_failures(self):
        failure = sqm.SQMException("x")
        rec = self.cycle(*[failure] * 4)
        self.assertEqual((rec.last, rec.available), ({}, [False]))
        self.assertEqual(self.cycle(*[failure] * 3, READING).available, [False, True])


class DiscoveryTest(unittest.TestCase):
    """Home Assistant discovery configs"""

    def test_configs(self):
        sent = {}
        publish = mock.Mock(side_effect=lambda topic, cfg, retain: sent.update({ topic: cfg }))
        disc = hass.Discovery(publish, "sqm-le")
        readings = list(sqm_bridge.decode(READING))
        disc.update(readings, INFO)
        self.assertEqual(len(sent), len(hass.ENTITIES))     # each entity has a reading
        self.assertEqual(len({ c['name'] for c in sent.values() }), len(sent))
        cfg = sent["homeassistant/sensor/sqm-le/mpsas/config"]
        self.assertEqual(cfg['state_topic'], "sqm-le/mpsas")
        self.assertEqual(cfg['device']['serial_number'], "1234")
        disc.update(readings, INFO)         # unchanged: not sent again
        self.assertEqual(publish.call_count, len(sent))

    def test_only_delivered(self):
        publish = mock.Mock()
        hass.Discovery(publish, "sqm-le/dome").update(["mpsas"], None)
        self.assertEqual(publish.call_count, 1)
        self.assertEqual(publish.call_args[0][1]['device']['name'], "SQM-LE dome")


class OptionsTest(unittest.TestCase):
    """Command line"""

    def test_address(self):
        parse = sqm_bridge.build_parser().parse_args
        self.assertEqual(parse(["-a", "sqm"]).address, ("sqm", 10001))
        self.assertEqual(parse(["-a", "10.0.0.5:10002"]).address, ("10.0.0.5", 10002))
        self.assertEqual(parse(["--discover"]).discover, "255.255.255.255")
        self.assertEqual(parse(["-a", "sqm"]).topic, "sqm-le")

    def test_invalid(self):
        for argv in ([], ["-a", ":1"], ["-a", "x:y"], ["-a", "x:70000"], ["-a", "x", "-i", "0"],
                     ["-a", "x", "-i", "nan"], ["-a", "x", "--discover"]):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                sqm_bridge.main(argv)


if __name__ == "__main__":
    unittest.main()
